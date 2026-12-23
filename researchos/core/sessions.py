"""Short SQLite transactions. No transaction spans model or plugin code."""

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

from researchos.contracts import Answer, Event, Plan, Reply

from .events import Stop

DDL = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, selected TEXT
);
CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id),
    state TEXT NOT NULL, plan TEXT, signature TEXT, answer TEXT
);
CREATE INDEX IF NOT EXISTS history ON plans(session, id);
CREATE TABLE IF NOT EXISTS events (
    plan INTEGER NOT NULL REFERENCES plans(id), step INTEGER NOT NULL,
    event TEXT NOT NULL, PRIMARY KEY(plan, step)
);
CREATE TABLE IF NOT EXISTS checkpoints (
    plan INTEGER NOT NULL REFERENCES plans(id), position INTEGER NOT NULL,
    signature TEXT NOT NULL, result TEXT, PRIMARY KEY(plan, position)
);
"""


def fingerprint(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@contextmanager
def ownership(database: Path, session_id: str):
    """A local, nonblocking session lock released by the OS even after a crash."""
    path = database.with_name(f"{database.name}.{fingerprint(session_id)}.lock")
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Stop("Session busy. Inspect the trace or try again later.") from None
        yield


def initialize(database: Path):
    database.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(database)
    try:
        db.executescript(DDL)
    finally:
        db.close()


class Session:
    def __init__(self, db: sqlite3.Connection, session_id: str):
        self.started = perf_counter()
        self.db = db
        self.id = session_id
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")

    def load(self):
        row = self.db.execute(
            "SELECT * FROM plans WHERE session=? ORDER BY id DESC LIMIT 1", (self.id,)
        ).fetchone()
        if not row:
            raise Stop("Create a plan first.", "needs_input")
        self.revision = row["id"]
        self.state = row["state"]
        self.plan = Plan.model_validate_json(row["plan"]) if row["plan"] else None
        self.signature = row["signature"]
        self.answer = Answer.model_validate_json(row["answer"]) if row["answer"] else None
        self.events = [Event.model_validate_json(r[0]) for r in self.db.execute(
            "SELECT event FROM events WHERE plan=? ORDER BY step", (self.revision,)
        )]

    def begin(self) -> str | None:
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO sessions(id) VALUES (?)", (self.id,))
            self.db.execute("INSERT INTO plans(session,state) VALUES (?, 'planning')", (self.id,))
        self.load()
        return self.db.execute("SELECT selected FROM sessions WHERE id=?", (self.id,)).fetchone()[0]

    def _record(self, event: Event):
        self.db.execute("INSERT OR REPLACE INTO events VALUES (?,?,?)",
                        (self.revision, event.step, event.model_dump_json()))
        if event.step > len(self.events):
            self.events.append(event)
        else:
            self.events[event.step - 1] = event

    def transition(self, state: str, message: str, answer: Answer | None = None):
        self.state, self.answer = state, answer
        with self.db:
            self.db.execute("UPDATE plans SET state=?,plan=?,signature=?,answer=? WHERE id=?", (
                state, self.plan.model_dump_json() if self.plan else None, self.signature,
                answer.model_dump_json() if answer else None, self.revision,
            ))
            if state == "done" and self.plan.mode == "read":
                self.db.execute("UPDATE sessions SET selected=? WHERE id=?",
                                (self.plan.paper_ids[0], self.id))
            self._record(Event(step=len(self.events)+1, kind=state, outcome=message,
                               elapsed_ms=round((perf_counter() - self.started) * 1000, 3)))

    def blocked(self, tool: str, message: str):
        with self.db:
            self._record(Event(step=len(self.events)+1, kind="blocked", tool=tool, outcome=message))

    def reply(self) -> Reply:
        status, answer = self.state, self.answer
        if status == "running":
            status = "planned"
            answer = Answer(markdown="Execution incomplete. Use /run to continue when idle.")
        elif status == "planning":
            status = "needs_input"
            answer = Answer(markdown="Planning incomplete. Submit the question again.")
        return Reply(session_id=self.id, status=status, plan=self.plan, answer=answer, events=self.events)

    def checkpoints(self):
        return self.db.execute(
            "SELECT signature,result FROM checkpoints WHERE plan=? AND position>0 ORDER BY position",
            (self.revision,)
        ).fetchall()

    def start(self, position: int, signature: str, kind: str, tool: str | None) -> Event:
        event = Event(step=len(self.events)+1, kind=kind, tool=tool, outcome="started")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO checkpoints VALUES (?,?,?,NULL)",
                            (self.revision, position, signature))
            self._record(event)
        return event

    def finish(self, event: Event, position: int, result: str | None):
        with self.db:
            if result is not None:
                self.db.execute("UPDATE checkpoints SET result=? WHERE plan=? AND position=?",
                                (result, self.revision, position))
            self._record(event)
