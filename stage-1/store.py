"""Append-only durable event log.

Every state-changing (or idempotency-recording) request is appended as one
JSON line and fsynced before its HTTP response is sent, so a response that
was sent is always replayable after an abrupt kill.  Reset/import append a
full-state snapshot ("replace") event; on startup only the last snapshot
plus the requests after it need to be replayed.
"""
import json
import os


class EventLog:
    def __init__(self, path):
        self.path = path
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)

    def append(self, event):
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())

    def load(self):
        """Return parsed events; truncate a torn/corrupt tail if present."""
        if not os.path.exists(self.path):
            return []
        with open(self.path, "rb") as fh:
            data = fh.read()
        events = []
        pos = 0
        valid_end = 0
        corrupt = False
        while pos < len(data):
            nl = data.find(b"\n", pos)
            if nl == -1:
                chunk = data[pos:]
                next_pos = len(data)
            else:
                chunk = data[pos:nl]
                next_pos = nl + 1
            if chunk.strip() == b"":
                valid_end = next_pos
                pos = next_pos
                continue
            try:
                event = json.loads(chunk.decode("utf-8"))
                if not isinstance(event, dict) or "type" not in event:
                    raise ValueError("bad event")
            except Exception:
                corrupt = True
                break
            events.append(event)
            valid_end = next_pos
            pos = next_pos
        if corrupt or valid_end != len(data):
            with open(self.path, "r+b") as fh:
                fh.truncate(valid_end)
                fh.flush()
                os.fsync(fh.fileno())
        return events
