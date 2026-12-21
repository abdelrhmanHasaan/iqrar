"""Records: sealed constructors, immutability, digests, snapshots."""

from __future__ import annotations

import unittest
from decimal import Decimal

from iqrar import (
    ApprovedRecord,
    MemoryLedger,
    Money,
    PendingRecord,
    RecordState,
    RejectedRecord,
    Schema,
    Source,
)
from iqrar.records import build_record
from iqrar.examples import BOOKKEEPING, SAMPLES
from tests.helpers import clock, pipeline_for


def base_kwargs() -> dict[str, object]:
    return {
        "id": "rec_manual",
        "schema": BOOKKEEPING,
        "source": Source(kind="text", digest="d", text="t", preview="t"),
        "values": {},
        "evidence": (),
        "confidence": {},
        "missing": (),
        "notes": (),
        "amended": (),
        "revision": 1,
        "created_at": clock(),
        "extractor": "test",
    }


class SealTests(unittest.TestCase):
    def test_pending_record_cannot_be_constructed_directly(self) -> None:
        with self.assertRaises(TypeError) as caught:
            PendingRecord(**base_kwargs())  # type: ignore[arg-type]
        self.assertIn("cannot be constructed directly", str(caught.exception))

    def test_approved_record_cannot_be_constructed_directly(self) -> None:
        with self.assertRaises(TypeError):
            ApprovedRecord(  # type: ignore[arg-type]
                approved_by="me",
                approved_at=clock(),
                approval_digest="d",
                **base_kwargs(),
            )

    def test_rejected_record_cannot_be_constructed_directly(self) -> None:
        with self.assertRaises(TypeError):
            RejectedRecord(rejected_by="me", rejected_at=clock(), **base_kwargs())  # type: ignore[arg-type]


class ImmutabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pipeline = pipeline_for(BOOKKEEPING)
        self.record = self.pipeline.submit(SAMPLES["bookkeeping_entry"])

    def test_values_mapping_is_read_only(self) -> None:
        with self.assertRaises(TypeError):
            self.record.values["amount"] = Money(Decimal("1"), "EGP")  # type: ignore[index]

    def test_confidence_mapping_is_read_only(self) -> None:
        with self.assertRaises(TypeError):
            self.record.confidence["amount"] = 0.1  # type: ignore[index]

    def test_state_is_a_class_property(self) -> None:
        self.assertEqual(self.record.state, RecordState.PENDING)
        approved = self.pipeline.approve(self.record, by="owner")
        self.assertEqual(approved.state, RecordState.APPROVED)


class DigestTests(unittest.TestCase):
    def test_the_same_values_give_the_same_digest(self) -> None:
        one = pipeline_for(BOOKKEEPING).submit(SAMPLES["bookkeeping_entry"])
        two = pipeline_for(BOOKKEEPING).submit(SAMPLES["bookkeeping_entry"])
        self.assertNotEqual(one.id, two.id)  # different ledgers, so different ids
        self.assertEqual(one.digest, two.digest)

    def test_a_changed_value_changes_the_digest(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        record = pipeline.submit(SAMPLES["bookkeeping_entry"])
        amended = pipeline.amend(record, "amount", "1500 EGP")
        self.assertNotEqual(record.digest, amended.digest)

    def test_a_changed_schema_changes_the_digest(self) -> None:
        one = pipeline_for(BOOKKEEPING).submit(SAMPLES["bookkeeping_entry"])
        other_schema = Schema("other", BOOKKEEPING.fields, version=BOOKKEEPING.version)
        two = pipeline_for(other_schema).submit(SAMPLES["bookkeeping_entry"])
        self.assertNotEqual(one.digest, two.digest)


class SnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = MemoryLedger()
        self.pipeline = pipeline_for(BOOKKEEPING, self.ledger)
        self.pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])

    def test_snapshot_is_json_safe(self) -> None:
        import json

        json.dumps(self.pending.snapshot(), ensure_ascii=False)

    def test_snapshot_round_trips_to_the_same_digest(self) -> None:
        rebuilt = build_record(RecordState.PENDING, self.pending.snapshot())
        self.assertEqual(rebuilt.digest, self.pending.digest)
        self.assertEqual(rebuilt.values["amount"], self.pending.values["amount"])
        self.assertEqual(rebuilt.evidence, self.pending.evidence)

    def test_approved_snapshot_round_trips(self) -> None:
        approved = self.pipeline.approve(self.pending, by="owner")
        rebuilt = build_record(RecordState.APPROVED, approved.snapshot())
        self.assertIsInstance(rebuilt, ApprovedRecord)
        self.assertEqual(rebuilt.approved_by, "owner")
        self.assertFalse(rebuilt.committed)  # type: ignore[union-attr]

    def test_committed_snapshot_round_trips_as_committed(self) -> None:
        approved = self.pipeline.approve(self.pending, by="owner")
        self.pipeline.commit(approved)
        snapshot = self.ledger.current(self.pending.id)
        rebuilt = build_record(RecordState.COMMITTED, snapshot)  # type: ignore[arg-type]
        self.assertEqual(rebuilt.state, RecordState.COMMITTED)
        self.assertTrue(rebuilt.committed)  # type: ignore[union-attr]

    def test_rejected_snapshot_round_trips(self) -> None:
        rejected = self.pipeline.reject(self.pending, by="owner", reason="خطأ")
        rebuilt = build_record(RecordState.REJECTED, rejected.snapshot())
        self.assertIsInstance(rebuilt, RejectedRecord)
        self.assertEqual(rebuilt.reason, "خطأ")  # type: ignore[union-attr]

    def test_to_json_carries_the_evidence_and_the_state(self) -> None:
        payload = self.pending.to_json()
        self.assertEqual(payload["state"], "pending")
        self.assertTrue(payload["evidence"])
        self.assertIn("amount", payload["values"])
        self.assertEqual(payload["values"]["amount"]["t"], "money")


if __name__ == "__main__":
    unittest.main()
