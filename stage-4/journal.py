"""Durable event journal. A replacement is validated on a detached Fleet."""
import base64
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
from threading import Lock
import zlib

from fleet import Fleet
from schema import Problem, encode, parse, require, reset, validate, fields, number


ADVISORY_ACTIONS = ("exploited", "amendments", "withdrawal")
WRITERS = {"tokens": "ops", "plans": "ops", "changes": "ops",
           "releases": "feed", "advisories": "feed", **dict.fromkeys(ADVISORY_ACTIONS, "feed"),
           "acceptances": ("team", "ops"),
           "scans": "scanner", "yanks": "feed", "freezes": ("team", "ops")}


def allowed(actor, action):
    roles = WRITERS[action]
    return actor.split("/")[0] in roles if isinstance(roles, tuple) else actor == roles


def header(initial, legacy=0, previous=0, third=0):
    return encode({"initial": initial, "legacy": legacy, "previous": previous, "third": third}) + b"\n"


def migrate(raw, source):
    if not raw:
        return raw
    first, _, events = raw.partition(b"\n")
    meta = parse(first)
    count = events.count(b"\n")
    if source == "exposure-1":
        return header(meta, count) + events
    if source == "exposure-3":
        fields(meta, "initial legacy previous")
        return header(**meta, third=count) + events
    fields(meta, "initial legacy")
    return header(meta["initial"], meta["legacy"], count) + events


class Gate:
    """Concurrent readers. Queue writes exclusively at the journal commit boundary."""
    def __init__(self):
        self.queue = Lock()
        self.exclusive = Lock()
        self.counter = Lock()
        self.readers = 0

    @contextmanager
    def access(self, write):
        # A waiting writer stops new readers from overtaking it. Only the
        # first reader acquires the resource and the last reader releases it.
        with self.queue:
            if write:
                self.exclusive.acquire()
            else:
                with self.counter:
                    if not self.readers:
                        self.exclusive.acquire()
                    self.readers += 1
        try:
            yield
        finally:
            if write:
                self.exclusive.release()
            else:
                with self.counter:
                    self.readers -= 1
                    if not self.readers:
                        self.exclusive.release()


class Archive:
    """Incremental compression keeps exports proportional to compressed history."""
    def __init__(self, data=b""):
        self.compressor = zlib.compressobj(2)
        self.chunks = bytearray(self.compressor.compress(data))
        self.digest = hashlib.sha256(data)

    def append(self, line):
        self.chunks.extend(self.compressor.compress(line))
        self.digest.update(line)

    def export(self):
        packed = bytes(self.chunks) + self.compressor.copy().flush()
        return encode(dict(format="exposure-4", history=base64.b64encode(packed).decode(),
                           sha256=self.digest.hexdigest()))


def replay(raw):
    if not raw:
        return Fleet()
    require(raw.endswith(b"\n"))
    lines = iter(raw.splitlines())
    meta = parse(next(lines))
    fields(meta, "initial legacy previous third")
    initial, legacy = meta["initial"], meta["legacy"]
    number(legacy, 0, raw.count(b"\n") - 1)
    previous = meta["previous"]
    number(previous, 0, raw.count(b"\n") - 1)
    require(not previous or previous >= legacy)
    third = meta["third"]
    number(third, 0, raw.count(b"\n") - 1)
    require(not third or third >= max(previous, legacy))
    reset(initial, restoring=True)
    fleet = Fleet(initial)
    for index, line in enumerate(lines):
        record = parse(line)
        require(type(record) is list and len(record) in (5, 6))
        actor, key, action, target, body = record[:5]
        require(isinstance(key, str) and 1 <= len(key) <= 200)
        require(actor in fleet.tokens and allowed(actor, action))
        if action in ("changes", "scans"):
            require(target in fleet.deployments)
        elif action in ADVISORY_ACTIONS:
            require(target in fleet.advisories)
        else:
            require(target is None)
        validate(action, body, restoring=True, advisory=fleet.advisories.get(target))
        if index < legacy:
            require(action not in ("freezes", "yanks") and "ecosystem" not in body)
            require(all("ecosystem" not in item for item in body.get("packages", ())))
        if index < max(legacy, previous):
            require("requires" not in body)
        generation = 1 if index < legacy else 2 if index < previous else 3 if index < third else 4
        if generation < 4:
            require(action not in ("amendments", "withdrawal", "acceptances") and "since" not in body)
        if len(record) == 6:
            require(generation >= 3 and action == "plans")
            decoder = zlib.decompressobj()
            reply = decoder.decompress(base64.b64decode(record[5], validate=True), 4 * 1024 * 1024)
            require(decoder.eof and not decoder.unused_data)
            fleet.restore_plan(key, body, reply)
        else:
            answer, fresh = fleet.write(actor, key, action, target, body, generation=generation)
            require(fresh and (generation < 3 or action != "plans" or answer[0] != 201))
        if index + 1 == previous:
            fleet.history.floor = fleet.day
        if index + 1 == third:
            fleet.history.knowledge_floor = fleet.day
    fleet.plan_cache.clear()
    fleet.last_full = None
    return fleet


def restore(doc):
    try:
        require(type(doc) is dict and set(doc) == {"format", "history", "sha256"})
        require(doc["format"] in ("exposure-1", "exposure-2", "exposure-3", "exposure-4") and type(doc["history"]) is str)
        packed = base64.b64decode(doc["history"], validate=True)
        decoder = zlib.decompressobj()
        raw = decoder.decompress(packed, 512 * 1024 * 1024)
        require(decoder.eof and not decoder.unused_data)
        require(hashlib.sha256(raw).hexdigest() == doc["sha256"])
        if doc["format"] != "exposure-4":
            raw = migrate(raw, doc["format"])
        return replay(raw), raw
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, zlib.error, Problem):
        raise Problem() from None


class Journal:
    def __init__(self, directory):
        self.gate = Gate()
        self.path = Path(directory) / "events"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a+b", buffering=0)
        self.stream.seek(0)
        data = self.stream.read()
        # Only an interrupted, unacknowledged append can lack its newline.
        end = data.rfind(b"\n") + 1
        if end != len(data):
            self.stream.truncate(end)
            data = data[:end]
        self.fleet = replay(data)
        self.archive = Archive(data)

    def replace(self, fleet, data):
        archive = Archive(data)
        with self.gate.access(True):
            tmp = self.path.with_suffix(".new")
            with tmp.open("wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            self.stream.close()
            self.stream = self.path.open("ab", buffering=0)
            self.archive, self.fleet = archive, fleet

    def submit(self, *entry):
        answer, fresh = self.fleet.write(*entry)
        if fresh:
            # Plans are decisions. Preserve the exact reply so recovery
            # need not repeat months of dependency search.
            if entry[2] == "plans" and answer[0] == 201:
                entry += (base64.b64encode(zlib.compress(answer[1], 1)).decode(),)
            line = encode(entry) + b"\n"
            try:
                if self.stream.write(line) != len(line):
                    raise OSError("incomplete write")
                os.fdatasync(self.stream.fileno())
                self.archive.append(line)
            except OSError:
                # Never expose tentative in-memory state after a disk failure.
                os._exit(1)
        return answer
