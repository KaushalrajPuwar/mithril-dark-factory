"""SQLite persistence and the portable Stage 1 snapshot envelope."""

import hashlib
import json
import sqlite3
from pathlib import Path

from .contract import canonical, fields, require


LEGACY_FORMAT = "exposure-stage-1"
FORMAT = "exposure-stage-2"


class Journal:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS initial (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1), body TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                position INTEGER PRIMARY KEY, entry TEXT NOT NULL
            );
        """)

    def initial(self):
        row = self.connection.execute("SELECT body FROM initial WHERE singleton = 1").fetchone()
        return json.loads(row[0]) if row else None

    def entries(self):
        return self.connection.execute("SELECT entry FROM events ORDER BY position")

    def append(self, entry):
        with self.connection:
            self.connection.execute("INSERT INTO events(entry) VALUES (?)", (canonical(entry),))

    def replace(self, initial, events):
        with self.connection:
            self.connection.execute("DELETE FROM events")
            self.connection.execute(
                "INSERT OR REPLACE INTO initial(singleton, body) VALUES (1, ?)", (canonical(initial),)
            )
            self.connection.executemany("INSERT INTO events(entry) VALUES (?)", ((canonical(item),) for item in events))

    def export(self):
        entries = ",".join(entry for (entry,) in self.entries())
        initial = self.connection.execute("SELECT body FROM initial WHERE singleton = 1").fetchone()
        reset = initial[0] if initial else "null"
        # This exact key order matches canonical(), without materializing the history as Python objects.
        payload = f'{{"events":[{entries}],"format":"{FORMAT}","reset":{reset}}}'
        digest = hashlib.sha256(payload.encode("ascii")).hexdigest()
        return f'{{"checksum":"{digest}","payload":{payload}}}'.encode("ascii")

    def close(self):
        self.connection.close()


def unpack(document):
    fields(document, ("payload", "checksum"))
    payload = document["payload"]
    fields(payload, ("format", "reset", "events"))
    require(payload["format"] in (LEGACY_FORMAT, FORMAT) and type(payload["events"]) is list)
    signature = document["checksum"]
    require(type(signature) is str and len(signature) == 64)
    try:
        digest = hashlib.sha256(canonical(payload).encode("ascii")).hexdigest()
    except (ValueError, RecursionError):
        require(False)
    require(signature == digest)
    return payload["reset"], payload["events"], payload["format"]
