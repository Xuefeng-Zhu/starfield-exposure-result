from base64 import b64decode, b64encode
from contextlib import contextmanager
from gzip import GzipFile
from hashlib import sha256
from hmac import compare_digest
from io import BytesIO
import os
from pathlib import Path
import sqlite3
from zlib import compressobj

from validation import array, decode, encode, fields, integer, invalid


FORMAT = "exposure-4"
FORMATS = {"exposure-1": 1, "exposure-2": 2, "exposure-3": 3, FORMAT: 4}


class Journal:
    def __init__(self, directory):
        Path(directory).mkdir(parents=True, exist_ok=True)
        self.path = Path(directory) / "exposure.sqlite3"
        self.db = self._connect()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS seed (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                body BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS history_floor (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                day BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS prior_floor (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                day BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS requests (
                caller TEXT NOT NULL,
                key TEXT NOT NULL,
                path TEXT NOT NULL,
                body BLOB NOT NULL,
                status INTEGER NOT NULL,
                response BLOB NOT NULL,
                source_stage INTEGER NOT NULL DEFAULT 4,
                UNIQUE(caller, key)
            );
        """)
        columns = {column[1] for column in self.db.execute("PRAGMA table_info(requests)")}
        if "source_stage" not in columns:
            self.db.execute("ALTER TABLE requests ADD COLUMN source_stage INTEGER NOT NULL DEFAULT 1")
        self._export = None

    def _connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA synchronous = FULL")
        return db

    def close(self):
        self.db.close()

    def activate(self, prepared_path):
        """Publish a closed, fully committed replacement on the same filesystem."""
        self.close()
        try:
            os.replace(prepared_path, self.path)
            directory_fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            self.db = self._connect()
            self._export = None

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def encoded_seed(self):
        row = self.db.execute("SELECT body FROM seed WHERE singleton = 1").fetchone()
        return row[0] if row else b"null"

    def seed(self):
        return decode(self.encoded_seed())

    def encoded_history_floor(self):
        row = self.db.execute("SELECT day FROM history_floor WHERE singleton = 1").fetchone()
        return row[0] if row else b"0"

    def history_floor(self):
        return decode(self.encoded_history_floor())

    def encoded_prior_floor(self):
        row = self.db.execute("SELECT day FROM prior_floor WHERE singleton = 1").fetchone()
        return row[0] if row else b"0"

    def prior_floor(self):
        return decode(self.encoded_prior_floor())

    def set_history_floor(self, day, prior):
        self.db.execute("REPLACE INTO history_floor (singleton, day) VALUES (1, ?)", (encode(day),))
        self.db.execute("REPLACE INTO prior_floor (singleton, day) VALUES (1, ?)", (encode(prior),))
        self._export = None

    def requests(self, *, successful=False):
        where = "WHERE status IN (200, 201)" if successful else ""
        return self.db.execute(
            f"SELECT caller, key, path, body, status, response, source_stage FROM requests {where} ORDER BY rowid"
        )

    def retry(self, caller, key):
        return self.db.execute(
            "SELECT path, body, status, response FROM requests WHERE caller = ? AND key = ?",
            (caller, key),
        ).fetchone()

    def append(self, caller, key, path, body, status, response):
        self.db.execute(
            "INSERT INTO requests (caller, key, path, body, status, response, source_stage) "
            "VALUES (?, ?, ?, ?, ?, ?, 4)",
            (caller, key, path, body, status, response),
        )
        self._export = None

    def replace(self, seed, entries):
        with self.transaction():
            self.db.execute("DELETE FROM requests")
            self.db.execute("REPLACE INTO seed (singleton, body) VALUES (1, ?)", (encode(seed),))
            self.db.executemany(
                "INSERT INTO requests (caller, key, path, body, status, response, source_stage) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                entries,
            )
        self._export = None

    def export(self):
        if self._export is not None:
            return self._export
        # Keep the HTTP transfer compact at full scan volume. The checksum covers
        # the exact framed JSON records inside the compressed stream.
        compressor = compressobj(level=1, wbits=31)
        compressed = BytesIO()
        pending = bytearray()
        digest = sha256()

        def flush():
            digest.update(pending)
            compressed.write(compressor.compress(pending))
            pending.clear()

        pending.extend(b'{"history_floor":' + self.encoded_history_floor()
                       + b',"prior_floor":' + self.encoded_prior_floor()
                       + b',"seed":' + self.encoded_seed() + b"}\n")
        records = self.db.execute("""
            SELECT json_array(caller, key, path, status, length(body), length(response), source_stage),
                   body, response
            FROM requests ORDER BY rowid
        """)
        for header, body, response in records:
            pending.extend(header.encode())
            pending.extend(b"\n")
            pending.extend(body)
            pending.extend(response)
            if len(pending) >= 524288:
                flush()
        flush()
        compressed.write(compressor.flush())
        self._export = (
            b'{"data":"' + b64encode(compressed.getvalue())
            + b'","format":' + encode(FORMAT)
            + b',"sha256":"' + digest.hexdigest().encode() + b'"}'
        )
        return self._export


def read_transfer(value):
    fields(value, ("format", "sha256", "data"))
    fmt = value["format"]
    if not isinstance(fmt, str) or fmt not in FORMATS:
        invalid("This is not a supported Exposure export.")
    digest = value["sha256"]
    if not isinstance(digest, str) or len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        invalid("The export checksum is malformed.")
    if not isinstance(value["data"], str):
        invalid("The export data must be encoded text.")
    try:
        data = b64decode(value["data"], validate=True)
    except ValueError:
        invalid("The export data is not valid base64.")
    return GzipFile(fileobj=BytesIO(data)), digest, FORMATS[fmt]


def transfer_entries(stream, checksum, expected_digest, format_stage):
    while header := stream.readline():
        values = decode(header)
        size = 6 if format_stage == 1 else 7
        array(values, "request entry", size, size)
        caller, key, path, status, body_length, response_length = values[:6]
        source_stage = values[6] if format_stage >= 2 else 1
        integer(source_stage, "journal source stage", 1, format_stage)
        integer(body_length, "request body length", 2)
        integer(response_length, "response body length", 2)
        integer(status, "response status", 200, 599)
        body = stream.read(body_length)
        response = stream.read(response_length)
        if len(body) != body_length or len(response) != response_length:
            invalid("The export data ended inside a request record.")
        checksum.update(header)
        checksum.update(body)
        checksum.update(response)
        yield caller, key, path, body, status, response, source_stage
    if not compare_digest(expected_digest, checksum.hexdigest()):
        invalid("The export checksum does not match its contents.")
