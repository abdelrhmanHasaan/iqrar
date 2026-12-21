"""Append-only record storage: the source of truth for state and idempotency.

The ledger is what makes the library's promises survive a restart. Two things
live here:

* **The submission key.** A record's identity is derived from the input, not
  from the call. ``UNIQUE(submission_key)`` is what turns a retried submission
  into the same record instead of a second one.
* **The event log.** Every state change is appended with its actor and time, and
  a partial unique index allows at most one ``approved``, one ``rejected`` and
  one ``committed`` event per record. So even two processes racing to commit the
  same approval cannot both win.

Two implementations ship: :class:`MemoryLedger` for tests and single-process
scripts, and :class:`SqliteLedger` for anything that has to survive a restart.
Both enforce the same state machine, and the test suite runs the same invariant
tests against both.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Protocol, runtime_checkable

from .records import RecordState


class EventKind(str, Enum):
    """The kinds of event the ledger accepts."""

    CREATED = "created"
    AMENDED = "amended"
    APPROVED = "approved"
    REJECTED = "rejected"
    COMMITTED = "committed"


class LedgerError(Exception):
    """Base class for ledger failures."""


class TransitionRefused(LedgerError):
    """Raised when a state change is not allowed from the record's current state."""


@dataclass(frozen=True, slots=True)
class Event:
    """One appended state change."""

    seq: int
    record_id: str
    kind: EventKind
    at: datetime
    actor: str
    snapshot: Mapping[str, Any]
    detail: Mapping[str, Any]

    def to_json(self) -> dict[str, Any]:
        """Return the event as JSON, without the full record snapshot."""
        return {
            "seq": self.seq,
            "record_id": self.record_id,
            "kind": self.kind.value,
            "at": self.at.isoformat(),
            "actor": self.actor,
            "detail": dict(self.detail),
        }


_STATE_OF: dict[EventKind, RecordState] = {
    EventKind.CREATED: RecordState.PENDING,
    EventKind.AMENDED: RecordState.PENDING,
    EventKind.APPROVED: RecordState.APPROVED,
    EventKind.REJECTED: RecordState.REJECTED,
    EventKind.COMMITTED: RecordState.COMMITTED,
}

_ALLOWED: dict[RecordState, frozenset[EventKind]] = {
    RecordState.PENDING: frozenset({EventKind.AMENDED, EventKind.APPROVED, EventKind.REJECTED}),
    RecordState.APPROVED: frozenset({EventKind.COMMITTED}),
    RecordState.REJECTED: frozenset(),
    RecordState.COMMITTED: frozenset(),
}


def state_of(kind: EventKind) -> RecordState:
    """Return the record state that an event kind produces."""
    return _STATE_OF[kind]


def check_transition(state: RecordState, kind: EventKind) -> None:
    """Refuse a state change the record's current state does not allow.

    Raises:
        TransitionRefused: when ``kind`` cannot follow ``state``.
    """
    if kind not in _ALLOWED[state]:
        raise TransitionRefused(
            f"a record in state {state.value!r} cannot move to {kind.value!r}"
        )


@runtime_checkable
class Ledger(Protocol):
    """Storage for records and their state changes."""

    def create(
        self,
        *,
        record_id: str,
        submission_key: str,
        at: datetime,
        actor: str,
        snapshot: Mapping[str, Any],
    ) -> bool:
        """Store a new record.

        Returns ``True`` when the record was stored, and ``False`` when another
        record already holds ``submission_key``.
        """
        ...

    def append(
        self,
        *,
        record_id: str,
        kind: EventKind,
        at: datetime,
        actor: str,
        snapshot: Mapping[str, Any],
        detail: Mapping[str, Any] | None = None,
    ) -> Event:
        """Append a state change, refusing transitions the state machine forbids."""
        ...

    def current(self, record_id: str) -> Mapping[str, Any] | None:
        """Return the latest snapshot for a record, or ``None``."""
        ...

    def state(self, record_id: str) -> RecordState | None:
        """Return the record's current state, or ``None`` when it is unknown."""
        ...

    def events(self, record_id: str) -> tuple[Event, ...]:
        """Return every event for a record, oldest first."""
        ...

    def find(self, submission_key: str) -> str | None:
        """Return the id of the record holding ``submission_key``, if any."""
        ...

    def recent(self, limit: int = 50) -> tuple[Mapping[str, Any], ...]:
        """Return the newest records, one snapshot each."""
        ...

    def close(self) -> None:
        """Release any resources the ledger holds."""
        ...


class MemoryLedger:
    """A ledger that lives in this process, for tests and throwaway scripts."""

    def __init__(self) -> None:
        self._by_key: dict[str, str] = {}
        self._events: dict[str, list[Event]] = {}
        self._seq = 0
        self._lock = threading.Lock()

    def create(
        self,
        *,
        record_id: str,
        submission_key: str,
        at: datetime,
        actor: str,
        snapshot: Mapping[str, Any],
    ) -> bool:
        """Store a new record; return ``False`` when the key is taken."""
        with self._lock:
            if submission_key in self._by_key:
                return False
            self._by_key[submission_key] = record_id
            self._seq += 1
            self._events[record_id] = [
                Event(self._seq, record_id, EventKind.CREATED, at, actor, dict(snapshot), {})
            ]
            return True

    def append(
        self,
        *,
        record_id: str,
        kind: EventKind,
        at: datetime,
        actor: str,
        snapshot: Mapping[str, Any],
        detail: Mapping[str, Any] | None = None,
    ) -> Event:
        """Append a state change after checking the state machine."""
        with self._lock:
            history = self._events.get(record_id)
            if not history:
                raise LedgerError(f"unknown record {record_id!r}")
            check_transition(state_of(history[-1].kind), kind)
            self._seq += 1
            event = Event(self._seq, record_id, kind, at, actor, dict(snapshot), dict(detail or {}))
            history.append(event)
            return event

    def current(self, record_id: str) -> Mapping[str, Any] | None:
        """Return the latest snapshot for a record."""
        history = self._events.get(record_id)
        return history[-1].snapshot if history else None

    def state(self, record_id: str) -> RecordState | None:
        """Return the record's current state."""
        history = self._events.get(record_id)
        return state_of(history[-1].kind) if history else None

    def events(self, record_id: str) -> tuple[Event, ...]:
        """Return every event for a record, oldest first."""
        return tuple(self._events.get(record_id, ()))

    def find(self, submission_key: str) -> str | None:
        """Return the record id holding this submission key."""
        return self._by_key.get(submission_key)

    def recent(self, limit: int = 50) -> tuple[Mapping[str, Any], ...]:
        """Return the newest records, one snapshot each."""
        rows = sorted(self._events.values(), key=lambda history: history[0].seq, reverse=True)
        return tuple(history[-1].snapshot for history in rows[:limit])

    def close(self) -> None:
        """Nothing to release for an in-memory ledger."""

    def __len__(self) -> int:
        return len(self._events)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    record_id      TEXT PRIMARY KEY,
    submission_key TEXT NOT NULL UNIQUE,
    created_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id  TEXT NOT NULL REFERENCES records(record_id),
    kind       TEXT NOT NULL,
    at         TEXT NOT NULL,
    actor      TEXT NOT NULL,
    snapshot   TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS events_by_record ON events(record_id, seq);
CREATE UNIQUE INDEX IF NOT EXISTS one_decision_per_record
    ON events(record_id, kind)
    WHERE kind IN ('approved', 'rejected', 'committed');
"""


class SqliteLedger:
    """A ledger in a SQLite file: durable, and safe to share between processes.

    Args:
        path: The database file. Created if missing. Use ``":memory:"`` for a
            throwaway ledger.

    Writes take ``BEGIN IMMEDIATE`` so that a read-then-append pair is atomic
    against another process doing the same thing. That is the mechanism behind
    "commits once and only once" when two workers retry at the same moment.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SCHEMA)

    def create(
        self,
        *,
        record_id: str,
        submission_key: str,
        at: datetime,
        actor: str,
        snapshot: Mapping[str, Any],
    ) -> bool:
        """Store a new record; return ``False`` when the key is taken."""
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                self._conn.execute(
                    "INSERT INTO records(record_id, submission_key, created_at) VALUES (?,?,?)",
                    (record_id, submission_key, at.isoformat()),
                )
                self._conn.execute(
                    "INSERT INTO events(record_id, kind, at, actor, snapshot, detail) VALUES (?,?,?,?,?,?)",
                    (record_id, EventKind.CREATED.value, at.isoformat(), actor, _dump(snapshot), "{}"),
                )
                self._conn.execute("COMMIT")
                return True
            except sqlite3.IntegrityError:
                self._conn.execute("ROLLBACK")
                return False
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def append(
        self,
        *,
        record_id: str,
        kind: EventKind,
        at: datetime,
        actor: str,
        snapshot: Mapping[str, Any],
        detail: Mapping[str, Any] | None = None,
    ) -> Event:
        """Append a state change after checking the state machine."""
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT kind, seq FROM events WHERE record_id = ? ORDER BY seq DESC LIMIT 1",
                    (record_id,),
                ).fetchone()
                if row is None:
                    raise LedgerError(f"unknown record {record_id!r}")
                check_transition(state_of(EventKind(row["kind"])), kind)
                cursor = self._conn.execute(
                    "INSERT INTO events(record_id, kind, at, actor, snapshot, detail) VALUES (?,?,?,?,?,?)",
                    (record_id, kind.value, at.isoformat(), actor, _dump(snapshot), _dump(detail or {})),
                )
                seq = int(cursor.lastrowid or 0)
                self._conn.execute("COMMIT")
                return Event(seq, record_id, kind, at, actor, dict(snapshot), dict(detail or {}))
            except sqlite3.IntegrityError as error:
                self._conn.execute("ROLLBACK")
                raise TransitionRefused(
                    f"record {record_id!r} already has a {kind.value!r} event"
                ) from error
            except Exception:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def current(self, record_id: str) -> Mapping[str, Any] | None:
        """Return the latest snapshot for a record."""
        with self._lock:
            row = self._conn.execute(
                "SELECT snapshot FROM events WHERE record_id = ? ORDER BY seq DESC LIMIT 1",
                (record_id,),
            ).fetchone()
        return json.loads(row["snapshot"]) if row else None

    def state(self, record_id: str) -> RecordState | None:
        """Return the record's current state."""
        with self._lock:
            row = self._conn.execute(
                "SELECT kind FROM events WHERE record_id = ? ORDER BY seq DESC LIMIT 1",
                (record_id,),
            ).fetchone()
        return state_of(EventKind(row["kind"])) if row else None

    def events(self, record_id: str) -> tuple[Event, ...]:
        """Return every event for a record, oldest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events WHERE record_id = ? ORDER BY seq", (record_id,)
            ).fetchall()
        return tuple(
            Event(
                seq=int(row["seq"]),
                record_id=row["record_id"],
                kind=EventKind(row["kind"]),
                at=datetime.fromisoformat(row["at"]),
                actor=row["actor"],
                snapshot=json.loads(row["snapshot"]),
                detail=json.loads(row["detail"]),
            )
            for row in rows
        )

    def find(self, submission_key: str) -> str | None:
        """Return the record id holding this submission key."""
        with self._lock:
            row = self._conn.execute(
                "SELECT record_id FROM records WHERE submission_key = ?", (submission_key,)
            ).fetchone()
        return row["record_id"] if row else None

    def recent(self, limit: int = 50) -> tuple[Mapping[str, Any], ...]:
        """Return the newest records, one snapshot each."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT e.snapshot
                FROM records r
                JOIN events e ON e.seq = (
                    SELECT MAX(seq) FROM events WHERE record_id = r.record_id
                )
                ORDER BY r.rowid DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return tuple(json.loads(row["snapshot"]) for row in rows)

    def count(self) -> int:
        """Return how many records the ledger holds."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM records").fetchone()
        return int(row["n"])

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()


def _dump(data: Mapping[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
