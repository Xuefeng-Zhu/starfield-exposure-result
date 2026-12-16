"""Durable request journal and portable, checksummed state transfer."""

import base64
import hashlib
import io
import json
import sqlite3
import zlib
from pathlib import Path

from fleet import Fleet
from validation import Refusal, fields, require, reset


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("ascii")


FORMAT = "exposure-4"


def checksum(label, payload):
    # Stage 1 hashed the payload alone. Bind the format to new exports so
    # changing the label cannot make a newer journal appear to be legacy.
    digest = hashlib.sha256()
    if label != "exposure-1":
        digest.update(label.encode("ascii") + b"\n")
    digest.update(payload)
    return digest.hexdigest()


class State:
    def __init__(self, initial=None):
        if initial is not None:
            reset(initial)
        self.fleet = Fleet(initial)
        self.retries = {}
        self.stream = zlib.compressobj(level=1)
        self.prefix = bytearray()
        self.cached = None
        if initial is not None:
            self.archive(encode(initial))

    def archive(self, entry):
        # Spread compression across writes so export stays fast even if all
        # deployments have reported scans every day.
        self.prefix.extend(self.stream.compress(entry + b"\n"))
        self.cached = None

    def snapshot(self):
        # Keep a legacy import's lower bound distinct from today's high-water day.
        history = self.fleet.history
        bounds = encode([history.floor, history.knowledge_floor])
        return bounds + b"\n" + self.prefix + self.stream.copy().flush()

    def export(self):
        if self.cached is None:
            payload = base64.b64encode(self.snapshot())
            self.cached = encode({"format": FORMAT, "journal": payload.decode("ascii"),
                                  "sha256": checksum(FORMAT, payload)})
        return self.cached

    def restore(self, event):
        # JSON escapes literal newlines. Keep each response pre-encoded to
        # preserve it exactly and avoid decoding every historical scan twice.
        header, request, response = event.split(b"\n")
        caller, key, path, digest, status = json.loads(header)
        identity = tuple(caller), key
        require(identity not in self.retries)
        if status in (200, 201):
            route = path.split("/")
            action = route[-1]
            name = route[2] if len(route) == 4 else None
            plan = json.loads(response)["plan"]["upgrades"] if action == "plans" else None
            self.fleet.apply(action, name, json.loads(request), tuple(caller), plan)
        self.retries[identity] = (path, digest, status, response)
        self.archive(event)

    @classmethod
    def unpack(cls, payload, label=FORMAT):
        floor = knowledge_floor = 0
        if label == FORMAT:
            marker, payload = payload.split(b"\n", 1)
            floor, knowledge_floor = json.loads(marker)
            require(type(floor) is int and type(knowledge_floor) is int)
        elif label == "exposure-3":
            marker, payload = payload.split(b"\n", 1)
            floor = int(marker)
        # The first line is reset. Each following command has three lines.
        data = io.BytesIO(zlib.decompress(payload))
        initial = data.readline()
        state = cls(json.loads(initial) if initial else None)
        for header in data:
            event = header + data.readline() + data.readline()
            require(event.endswith(b"\n"))
            state.restore(event[:-1])
        require(0 <= floor <= state.fleet.day and 0 <= knowledge_floor <= state.fleet.day)
        state.fleet.history.floor = state.fleet.day if label == "exposure-2" else floor
        state.fleet.history.knowledge_floor = state.fleet.day if label == "exposure-3" else knowledge_floor
        return state

    @classmethod
    def from_document(cls, document):
        fields(document, "format journal sha256")
        require(document["format"] in ("exposure-1", "exposure-2", "exposure-3", FORMAT)
                and type(document["journal"]) is str)
        try:
            payload = document["journal"].encode("ascii")
            require(checksum(document["format"], payload) == document["sha256"])
            return cls.unpack(base64.b64decode(payload, validate=True), document["format"])
        except (TypeError, ValueError, KeyError, IndexError, AttributeError, RecursionError,
                zlib.error, Refusal):
            raise Refusal() from None


class Journal:
    """The first row is a compressed reset or import. Later rows are single commands."""

    def __init__(self, directory):
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path / "fleet.sqlite", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (entry BLOB NOT NULL)")
        self.load()

    def load(self):
        entries = (row[0] for row in self.db.execute("SELECT entry FROM events ORDER BY rowid"))
        snapshot = next(entries, None)
        self.state = State.unpack(snapshot) if snapshot is not None else State()
        for entry in entries:
            self.state.restore(entry)

    def append(self, caller, key, path, digest, request, status, response):
        header = encode([caller, key, path, digest, status])
        entry = b"\n".join((header, request if status < 400 else b"", response))
        try:
            with self.db:
                self.db.execute("INSERT INTO events VALUES (?)", (entry,))
        except sqlite3.Error:
            self.load()
            raise
        self.state.retries[caller, key] = path, digest, status, response
        self.state.archive(entry)

    def replace(self, state):
        with self.db:
            self.db.execute("DELETE FROM events")
            self.db.execute("INSERT INTO events VALUES (?)", (state.snapshot(),))
        self.state = state
