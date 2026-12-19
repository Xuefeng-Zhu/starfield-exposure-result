"""Append a completed operation and its response as one durable transaction."""
from base64 import b64encode, b64decode
from functools import lru_cache
from hashlib import sha256
import json
import os
import sqlite3
import zlib

from contract import Error, require, fields, reset
from fleet import Fleet


PREFIX = b"exposure-4:"
PREVIOUS = b"exposure-3:"


def encode(data):
    return json.dumps(data, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


class State:
    def __init__(self, initial=None):
        self.fleet = Fleet(initial)
        self.keys = {}
        self.stream = zlib.compressobj(1)
        self.compressed = bytearray()
        if initial is not None:
            self.pack(encode(initial))

    def pack(self, row):
        # Keep an export stream as we append. Copying its tail makes export
        # independent of the number of disk records in the current quarter.
        self.compressed.extend(self.stream.compress(row + b"\n"))

    def replay(self, rowid, payload):
        # An imported legacy journal ends with a boundary. Later writes never
        # move it. Replaying the same boundary reconstructs the same floor.
        if payload in (b'"migration"', b'"stage3"'):
            if payload == b'"migration"':
                self.fleet.floor = self.fleet.day
            self.fleet.known_floor = self.fleet.day
            self.pack(payload)
            return
        caller, key, path, action, obj, body, status, result = json.loads(payload)
        self.keys[tuple(caller), key] = rowid
        self.pack(payload)
        if status in (200, 201):
            self.fleet.execute(action, obj, body, (status, result))


class Journal:
    def __init__(self):
        self.db = sqlite3.connect("fleet.db", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        # WAL commits are visible on the persistent container disk before
        # replying. NORMAL batches device syncs at checkpoints. This covers a
        # killed process or container, not loss of power to the host.
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS history (n INTEGER PRIMARY KEY, data BLOB)")
        self.current = State()
        for n, data in self.rows():
            if n == 0:
                self.current = State(json.loads(data))
            else:
                self.current.replay(n, data)

    def rows(self):
        return self.db.execute("SELECT n,data FROM history ORDER BY n")

    def replace(self, state, records):
        with self.db:
            self.db.execute("DELETE FROM history")
            self.db.executemany("INSERT INTO history VALUES (?,?)", enumerate(records))
        self._response.cache_clear()  # Reset and import can reuse row numbers.
        self.current = state

    def lookup(self, caller, key):
        n = self.current.keys.get((caller, key))
        if n is not None:
            return self._response(n)

    @lru_cache(maxsize=8)
    def _response(self, n):
        # Shared slots allow a single response to contain thousands of upgrades.
        # Encode each recent reply once even if many callers retry at once.
        row = self.db.execute("SELECT data FROM history WHERE n=?", (n,)).fetchone()
        _, _, path, _, _, body, status, result = json.loads(row[0])
        return path, encode(body), status, encode(result)

    def append(self, caller, key, path, action, obj, body, status, result):
        data = encode([caller, key, path, action, obj, body, status, result])
        try:
            with self.db:
                n = self.db.execute("INSERT INTO history(data) VALUES (?)", (data,)).lastrowid
        except sqlite3.Error:
            # Never serve an in-memory mutation after a failed commit.
            os._exit(1)
        self.current.keys[caller, key] = n
        self.current.pack(data)

    def export(self):
        compressed = PREFIX + self.current.compressed + self.current.stream.copy().flush()
        return {"history": b64encode(compressed).decode(), "sha256": sha256(compressed).hexdigest()}

    def restore(self, document):
        fields(document, "history sha256")
        try:
            raw = b64decode(document["history"], validate=True)
            require(sha256(raw).hexdigest() == document["sha256"])
            require(b64encode(raw).decode() == document["history"])
            legacy = not raw.startswith(PREFIX)
            stage3 = raw.startswith(PREVIOUS)
            data = raw.removeprefix(PREVIOUS if stage3 else PREFIX)
            records = zlib.decompress(data).splitlines()
            if legacy and records:
                records.append(b'"stage3"' if stage3 else b'"migration"')
            initial = json.loads(records[0]) if records else None
            if records:
                reset(initial)
            fresh = State(initial)
            for n, row in enumerate(records[1:], 1):
                fresh.replay(n, row)
        except (KeyError, TypeError, IndexError, ValueError, zlib.error, Error, RecursionError):
            raise Error(422, "validation_failed")
        self.replace(fresh, records)
