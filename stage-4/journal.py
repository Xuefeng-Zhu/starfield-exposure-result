"""Commit an ordered sequence of requests, preserving plans across policy changes."""
import base64
import hashlib
import json
import os
import sqlite3
import zlib

from fleet import Fleet
import rules


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def restore(records):
    fleet = Fleet()
    if not records:
        return fleet
    base = json.loads(records[0])
    rules.reset(base)
    fleet = Fleet(base)
    for row in records[1:]:
        if row == b"stage-3-boundary":
            fleet.known_floor = fleet.day
            continue
        if row == b"stage-2-boundary":
            fleet.floor = fleet.day
            continue
        meta, body, reply = row.split(b"\t")
        caller, key, path, op, target, status = json.loads(meta)
        if status < 300:
            saved = json.loads(reply)["plan"]["upgrades"] if op == "plans" else None
            fleet.apply(op, target, json.loads(body), saved)
        fleet.keys[caller, key] = row
    return fleet


class Archive:
    """Incremental transfer encoding keeps exports independent of replay cost."""
    def __init__(self, records):
        self.stream = zlib.compressobj(level=1)
        self.parts = []
        self.cached = None
        for row in records:
            self.add(row)

    def add(self, row):
        chunk = self.stream.compress(row + b"\n")
        if chunk:
            self.parts.append(chunk)
        self.cached = None

    def document(self):
        if self.cached is None:
            data = b"".join(self.parts) + self.stream.copy().flush()
            self.cached = encode(dict(format="exposure-4", sha256=hashlib.sha256(b"exposure-4:" + data).hexdigest(),
                                      data=base64.b64encode(data).decode()))
        return self.cached


class Journal:
    def __init__(self):
        self.db = sqlite3.connect("exposure.db", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, row BLOB)")
        records = [r for r, in self.db.execute("SELECT row FROM events ORDER BY id")]
        self.fleet = restore(records)
        self.archive = Archive(records)

    def replace(self, records):
        fleet = restore(records)
        archive = Archive(records)
        with self.db:
            self.db.execute("DELETE FROM events")
            self.db.executemany("INSERT INTO events(row) VALUES (?)", ((r,) for r in records))
        self.fleet = fleet
        self.archive = archive

    def export(self):
        return self.archive.document()

    def load(self, doc):
        rules.fields(doc, "format data sha256")
        rules.check(doc["format"] in ("exposure-1", "exposure-2", "exposure-3", "exposure-4") and isinstance(doc["data"], str))
        try:
            packed = base64.b64decode(doc["data"], validate=True)
            prefix = b"" if doc["format"] == "exposure-1" else doc["format"].encode() + b":"
            rules.check(hashlib.sha256(prefix + packed).hexdigest() == doc["sha256"])
            records = zlib.decompress(packed).splitlines()
            if records and doc["format"] == "exposure-2":
                records.append(b"stage-2-boundary")
            if records and doc["format"] == "exposure-3":
                records.append(b"stage-3-boundary")
            self.replace(records)
        except (TypeError, ValueError, KeyError, AttributeError, IndexError, zlib.error, rules.Error):
            raise rules.Error()

    def write(self, caller, key, path, op, target, b, missing):
        identity = caller, key
        old = self.fleet.keys.get(identity)
        body = encode(b)
        if old is not None:
            rules.check(not missing, "not_found", 404)
            meta, original, reply = old.split(b"\t")
            _, _, saved_path, _, _, status = json.loads(meta)
            rules.check(path == saved_path and original == body, "idempotency_key_reuse", 409)
            return status, reply
        try:
            rules.check(not missing, "not_found", 404)
            status, value = self.fleet.apply(op, target, b)
        except rules.Error as exc:
            status, value = exc.response()
        reply = encode(value)
        meta = encode([caller, key, path, op, target, status])
        # JSON escapes tabs and line breaks. Retain exact response bytes for retries.
        row = b"\t".join((meta, body, reply))
        try:
            with self.db:
                self.db.execute("INSERT INTO events(row) VALUES (?)", (row,))
        except sqlite3.Error:
            # Never serve the projection of an uncommitted transaction.
            os._exit(1)
        self.archive.add(row)
        self.fleet.keys[identity] = row
        return status, reply
