"""Ledgers: both implementations must enforce the same state machine."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from iqrar import EventKind, MemoryLedger, RecordState, SqliteLedger, TransitionRefused
from iqrar.ledger import LedgerError

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)


def snapshot(state: str = "pending") -> dict[str, object]:
    return {"id": "rec_1", "state": state, "values": {}}


class LedgerContract:
    """The behaviour both ledgers must share. Mixed into per-backend tests."""

    def make(self) -> object:  # pragma: no cover - overridden
        raise NotImplementedError

    def setUp(self) -> None:
        self.ledger = self.make()
        self.assertTrue(
            self.ledger.create(record_id="rec_1", submission_key="key-1", at=NOW, actor="tester", snapshot=snapshot())
        )

    def test_a_duplicate_submission_key_is_refused(self) -> None:
        self.assertFalse(
            self.ledger.create(record_id="rec_2", submission_key="key-1", at=NOW, actor="tester", snapshot=snapshot())
        )
        self.assertEqual(self.ledger.find("key-1"), "rec_1")

    def test_unknown_key_returns_none(self) -> None:
        self.assertIsNone(self.ledger.find("nope"))

    def test_state_starts_pending(self) -> None:
        self.assertEqual(self.ledger.state("rec_1"), RecordState.PENDING)

    def test_amend_keeps_the_record_pending(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.AMENDED, at=NOW, actor="tester", snapshot=snapshot())
        self.assertEqual(self.ledger.state("rec_1"), RecordState.PENDING)

    def test_approve_then_commit(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))
        self.assertEqual(self.ledger.state("rec_1"), RecordState.APPROVED)
        self.ledger.append(record_id="rec_1", kind=EventKind.COMMITTED, at=NOW, actor="owner", snapshot=snapshot("committed"))
        self.assertEqual(self.ledger.state("rec_1"), RecordState.COMMITTED)

    def test_commit_without_approval_is_refused(self) -> None:
        with self.assertRaises(TransitionRefused):
            self.ledger.append(record_id="rec_1", kind=EventKind.COMMITTED, at=NOW, actor="owner", snapshot=snapshot())

    def test_approving_twice_is_refused(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))
        with self.assertRaises(TransitionRefused):
            self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))

    def test_rejecting_after_approval_is_refused(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))
        with self.assertRaises(TransitionRefused):
            self.ledger.append(record_id="rec_1", kind=EventKind.REJECTED, at=NOW, actor="owner", snapshot=snapshot("rejected"))

    def test_rejection_is_terminal(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.REJECTED, at=NOW, actor="owner", snapshot=snapshot("rejected"))
        for kind in (EventKind.APPROVED, EventKind.COMMITTED, EventKind.AMENDED):
            with self.assertRaises(TransitionRefused):
                self.ledger.append(record_id="rec_1", kind=kind, at=NOW, actor="owner", snapshot=snapshot())

    def test_commit_is_terminal(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))
        self.ledger.append(record_id="rec_1", kind=EventKind.COMMITTED, at=NOW, actor="owner", snapshot=snapshot("committed"))
        with self.assertRaises(TransitionRefused):
            self.ledger.append(record_id="rec_1", kind=EventKind.COMMITTED, at=NOW, actor="owner", snapshot=snapshot("committed"))

    def test_events_are_ordered_and_numbered(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.AMENDED, at=NOW, actor="tester", snapshot=snapshot())
        self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))
        events = self.ledger.events("rec_1")
        self.assertEqual([event.kind for event in events], [EventKind.CREATED, EventKind.AMENDED, EventKind.APPROVED])
        self.assertEqual([event.seq for event in events], sorted(event.seq for event in events))

    def test_append_to_an_unknown_record_is_refused(self) -> None:
        with self.assertRaises(LedgerError):
            self.ledger.append(record_id="rec_nope", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot())

    def test_current_returns_the_latest_snapshot(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))
        self.assertEqual(self.ledger.current("rec_1")["state"], "approved")

    def test_recent_returns_newest_first(self) -> None:
        self.ledger.create(record_id="rec_2", submission_key="key-2", at=NOW, actor="tester", snapshot={"id": "rec_2"})
        ids = [row["id"] for row in self.ledger.recent(10)]
        self.assertEqual(ids[0], "rec_2")
        self.assertIn("rec_1", ids)

    def test_recent_respects_the_limit(self) -> None:
        for index in range(5):
            self.ledger.create(record_id=f"rec_x{index}", submission_key=f"key-x{index}", at=NOW, actor="t", snapshot={"id": f"rec_x{index}"})
        self.assertEqual(len(self.ledger.recent(3)), 3)


class MemoryLedgerTests(LedgerContract, unittest.TestCase):
    def make(self) -> MemoryLedger:
        return MemoryLedger()

    def test_len_counts_records(self) -> None:
        self.assertEqual(len(self.ledger), 1)


class SqliteLedgerTests(LedgerContract, unittest.TestCase):
    def make(self) -> SqliteLedger:
        self.folder = tempfile.mkdtemp(prefix="iqrar-ledger-")
        self.path = Path(self.folder) / "ledger.db"
        return SqliteLedger(self.path)

    def test_records_survive_reopening_the_file(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))
        self.ledger.close()
        reopened = SqliteLedger(self.path)
        self.assertEqual(reopened.find("key-1"), "rec_1")
        self.assertEqual(reopened.state("rec_1"), RecordState.APPROVED)
        self.assertEqual(len(reopened.events("rec_1")), 2)
        reopened.close()

    def test_a_second_connection_cannot_commit_the_same_record(self) -> None:
        self.ledger.append(record_id="rec_1", kind=EventKind.APPROVED, at=NOW, actor="owner", snapshot=snapshot("approved"))
        other = SqliteLedger(self.path)
        self.ledger.append(record_id="rec_1", kind=EventKind.COMMITTED, at=NOW, actor="owner", snapshot=snapshot("committed"))
        with self.assertRaises(TransitionRefused):
            other.append(record_id="rec_1", kind=EventKind.COMMITTED, at=NOW, actor="owner", snapshot=snapshot("committed"))
        other.close()

    def test_two_connections_cannot_claim_the_same_submission_key(self) -> None:
        other = SqliteLedger(self.path)
        self.assertFalse(
            other.create(record_id="rec_9", submission_key="key-1", at=NOW, actor="t", snapshot=snapshot())
        )
        other.close()

    def test_count_reports_records(self) -> None:
        self.assertEqual(self.ledger.count(), 1)


if __name__ == "__main__":
    unittest.main()
