"""Durable ordered request log, replay and portable snapshots."""
import base64
import binascii
import hashlib
import json
import os
import sqlite3
import threading
import zlib
from contextlib import contextmanager

from contract import Failure, decode, fields, require, reset, number
from fleet import Fleet
from planner import compact


def encode(data):
    return json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode()


class History:
    """Compress once per block, keeping export cheap as the journal grows."""
    def __init__(self):
        self.blocks = []
        self.tail = []
        self.size = 0

    def append(self, event):
        self.tail.append(event)
        self.size += len(event)
        if self.size >= 65536:
            self.blocks.append(zlib.compress(b"\n".join(self.tail), 1))
            self.tail.clear()
            self.size = 0

    def snapshot(self):
        blocks = self.blocks.copy()
        if self.tail:
            blocks.append(zlib.compress(b"\n".join(self.tail), 1))
        return blocks


def export(blocks):
    packed = b"".join(blocks)
    return {"format": "exposure-4", "sha256": hashlib.sha256(packed).hexdigest(),
            "events": base64.b64encode(packed).decode("ascii")}


def unpack(doc):
    fields(doc, ("format", "sha256", "events"))
    require(doc["format"] in ("exposure-1", "exposure-2", "exposure-3", "exposure-4") and type(doc["events"]) is str)
    try:
        packed = base64.b64decode(doc["events"], validate=True)
        require(hashlib.sha256(packed).hexdigest() == doc["sha256"])
        require(base64.b64encode(packed).decode("ascii") == doc["events"])
        while packed:
            decoder = zlib.decompressobj()
            block = decoder.decompress(packed)
            require(decoder.eof)
            yield from block.split(b"\n")
            packed = decoder.unused_data
    except (ValueError, binascii.Error, zlib.error):
        raise Failure() from None


def header(initial, legacy=0, previous=0, third=0):
    # Prefix lengths retain the original response contracts and migration floors.
    return encode({"initial": initial, "legacy": legacy, "previous": previous, "third": third})


def legacy_plan(path, body, plan):
    require(path not in ("/freezes", "/yanks"))
    require(type(body) is dict and "ecosystem" not in body)
    rows = body.get("packages", [])
    require(type(rows) is list and all(type(r) is dict and "ecosystem" not in r for r in rows))
    if plan is not None:
        require(type(plan) is list)
        for u in plan:
            fields(u, ("deployment_id", "package", "version"))
        return compact(dict(u, ecosystem="plain") for u in plan)


def old_record(value):
    if isinstance(value, dict):
        return {k: old_record(v) for k, v in value.items() if k not in ("ecosystem", "requires")}
    if isinstance(value, list):
        return [old_record(v) for v in value]
    return value


def replay(events):
    info = decode(next(events, b""))
    fields(info, ("initial", "legacy", "previous", "third"))
    third = info["third"]
    number(third)
    previous = info["previous"]
    number(previous)
    initial, legacy = info["initial"], info["legacy"]
    number(legacy)
    require(not previous or previous >= legacy)
    require(not third or third >= max(previous, legacy))
    if initial is not None:
        reset(initial)
    fleet = Fleet(initial)
    for entry in events:
        row = decode(entry)
        require(type(row) is list and len(row) == 5)
        who, key, path, body, plan = row
        require(type(who) is str and who in fleet.tokens and type(path) is str)
        migrated = bool(third or previous or legacy)
        if migrated:
            require(type(body) is dict and "since" not in body)
            require(path != "/acceptances" and not path.endswith(("/amendments", "/withdrawal")))
        if previous or legacy:
            require("requires" not in body)
        if legacy:
            plan = legacy_plan(path, body, plan)
        response, fresh = fleet.submit(who, key, path, body, plan, legacy=migrated)
        require(fresh and (plan is not None) == ("plan" in response[1]))
        if migrated and "advisory" in response[1]:
            # The live advisory includes the new fields, old replies do not.
            advisory = response[1]["advisory"].copy()
            del advisory["amended_day"], advisory["withdrawn_day"]
            response[1]["advisory"] = advisory
        if legacy:
            status, data = response
            fleet.replies[who, key] = path, body, (status, old_record(data))
            legacy -= 1
        elif previous and "release" in response[1]:
            # Preserve the pre-requirements release wire format.
            del response[1]["release"]["requires"]
        if previous:
            previous -= 1
            if previous == 0:
                fleet.floor = fleet.day
        if third:
            third -= 1
            if third == 0:
                fleet.source_day = fleet.day
    require(legacy == previous == third == 0)
    return fleet


def selected(response):
    # The chosen targets are durable facts. Never choose again on recovery.
    if "plan" in response[1]:
        return compact(response[1]["plan"]["upgrades"])


class Access:
    """Concurrent readers, exclusive publication of durable changes."""
    def __init__(self):
        self.changed = threading.Condition()
        self.readers = 0
        self.waiting = 0

    @contextmanager
    def read(self):
        with self.changed:
            self.changed.wait_for(lambda: not self.waiting)
            self.readers += 1
        try:
            yield
        finally:
            with self.changed:
                self.readers -= 1
                if not self.readers:
                    self.changed.notify_all()

    @contextmanager
    def write(self):
        with self.changed:
            self.waiting += 1
            try:
                self.changed.wait_for(lambda: not self.readers)
                yield
            finally:
                self.waiting -= 1
                self.changed.notify_all()


class Store:
    def __init__(self, filename):
        self.access = Access()
        self.db = sqlite3.connect(filename, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS log (seq INTEGER PRIMARY KEY, event BLOB)")
        if not self.db.execute("SELECT 1 FROM log LIMIT 1").fetchone():
            self.db.execute("INSERT INTO log(event) VALUES (?)", (header(None),))
        self.history = History()
        self.fleet = replay(self.events())

    def events(self):
        for (event,) in self.db.execute("SELECT event FROM log ORDER BY seq"):
            self.history.append(event)
            yield event

    def replace(self, events, fleet):
        history = History()
        for event in events:
            history.append(event)
        with self.access.write():
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute("DELETE FROM log")
                self.db.executemany("INSERT INTO log(event) VALUES (?)", ((e,) for e in events))
            self.history, self.fleet = history, fleet

    def restore(self, doc):
        try:
            events = list(unpack(doc))
            require(events)
            if doc["format"] == "exposure-1":
                events[0] = header(decode(events[0]), len(events) - 1)
            elif doc["format"] == "exposure-2":
                old = decode(events[0])
                fields(old, ("initial", "legacy"))
                events[0] = header(old["initial"], old["legacy"], len(events) - 1)
            elif doc["format"] == "exposure-3":
                old = decode(events[0])
                fields(old, ("initial", "legacy", "previous"))
                events[0] = header(old["initial"], old["legacy"], old["previous"], len(events) - 1)
            fleet = replay(iter(events))
        except Failure:
            raise Failure() from None
        self.replace(events, fleet)

    def write(self, auth, path, key, raw):
        # Decode outside the commit lock, but defer reporting syntax errors
        # until after authentication, permission and path checks.
        try:
            body = decode(raw)
        except Failure:
            body = None
        with self.access.write():
            who = self.fleet.authenticate(auth)
            response, fresh = self.fleet.submit(who, key, path, body)
            if fresh:
                try:
                    event = encode([who, key, path, body, selected(response)])
                    self.db.execute("INSERT INTO log(event) VALUES (?)", (event,))
                    self.history.append(event)
                except Exception:
                    # Never allow a partially durable projection to serve a read.
                    os._exit(1)
            return response
