"""The rules: no commit without approval, one commit per approval, rejection is final.

These are the tests that matter most. Each one names a rule from the README and
fails if the rule stops being true.
"""

from __future__ import annotations

import typing
import unittest
from datetime import date, time
from decimal import Decimal

from iqrar import (
    AlreadyCommittedError,
    ApprovedRecord,
    IncompleteRecordError,
    MemoryLedger,
    Money,
    PendingRecord,
    Pipeline,
    Receipt,
    RecordState,
    RejectedRecord,
    RuleExtractor,
    Schema,
    Field,
    FieldType,
    TamperedRecordError,
    WrongStateError,
)
from iqrar.examples import BOOKKEEPING, SAMPLES
from tests.helpers import clock, ids, pipeline_for


class CommitNeedsApprovalTests(unittest.TestCase):
    def test_commit_refuses_a_pending_record(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        pending = pipeline.submit(SAMPLES["bookkeeping_entry"])
        with self.assertRaises(TypeError) as caught:
            pipeline.commit(pending)  # type: ignore[arg-type]
        self.assertIn("ApprovedRecord", str(caught.exception))

    def test_commit_refuses_a_rejected_record(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        rejected = pipeline.reject(pipeline.submit(SAMPLES["bookkeeping_entry"]), by="owner")
        with self.assertRaises(TypeError):
            pipeline.commit(rejected)  # type: ignore[arg-type]

    def test_commit_is_annotated_with_the_approved_type(self) -> None:
        # The type is what makes the rule structural rather than conventional.
        hints = typing.get_type_hints(Pipeline.commit)
        self.assertIs(typing.get_origin(hints["record"]) or hints["record"], ApprovedRecord)

    def test_pending_record_has_no_commit_method(self) -> None:
        self.assertFalse(hasattr(PendingRecord, "commit"))
        self.assertFalse(hasattr(ApprovedRecord, "commit"))


class ApprovalTests(unittest.TestCase):
    def test_approval_must_name_who_approved(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        pending = pipeline.submit(SAMPLES["bookkeeping_entry"])
        with self.assertRaises(TypeError):
            pipeline.approve(pending)  # type: ignore[call-arg]

    def test_approval_records_the_name_and_the_time(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        approved = pipeline.approve(pipeline.submit(SAMPLES["bookkeeping_entry"]), by="أمينة")
        self.assertEqual(approved.approved_by, "أمينة")
        self.assertEqual(approved.approved_at, clock())

    def test_approval_is_refused_while_a_required_field_is_empty(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        pending = pipeline.submit("امبارح رحت السوق")
        with self.assertRaises(IncompleteRecordError) as caught:
            pipeline.approve(pending, by="owner")
        self.assertIn("amount", caught.exception.missing)

    def test_approval_digest_is_the_payload_digest(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        pending = pipeline.submit(SAMPLES["bookkeeping_entry"])
        approved = pipeline.approve(pending, by="owner")
        self.assertEqual(approved.approval_digest, pending.digest)

    def test_approved_values_cannot_be_changed(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        approved = pipeline.approve(pipeline.submit(SAMPLES["bookkeeping_entry"]), by="owner")
        with self.assertRaises(TypeError):
            approved.values["amount"] = Money(Decimal("1"), "EGP")  # type: ignore[index]

    def test_approved_record_has_no_amend_path(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING)
        approved = pipeline.approve(pipeline.submit(SAMPLES["bookkeeping_entry"]), by="owner")
        self.assertFalse(hasattr(approved, "amend"))
        with self.assertRaises(TypeError):
            pipeline.amend(approved, "amount", "10")  # type: ignore[arg-type]


class CommitOnceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = MemoryLedger()
        self.pipeline = pipeline_for(BOOKKEEPING, self.ledger)
        self.pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.approved = self.pipeline.approve(self.pending, by="owner")

    def test_commit_returns_a_receipt(self) -> None:
        receipt = self.pipeline.commit(self.approved)
        self.assertIsInstance(receipt, Receipt)
        self.assertEqual(receipt.id, self.pending.id)
        self.assertEqual(receipt.approved_by, "owner")
        self.assertEqual(receipt.payload_digest, self.approved.digest)
        self.assertGreater(receipt.sequence, 0)

    def test_committing_twice_is_refused(self) -> None:
        self.pipeline.commit(self.approved)
        with self.assertRaises(AlreadyCommittedError):
            self.pipeline.commit(self.approved)

    def test_only_one_commit_event_is_written(self) -> None:
        self.pipeline.commit(self.approved)
        try:
            self.pipeline.commit(self.approved)
        except AlreadyCommittedError:
            pass
        kinds = [event.kind.value for event in self.ledger.events(self.pending.id)]
        self.assertEqual(kinds.count("committed"), 1)
        self.assertEqual(kinds, ["created", "approved", "committed"])

    def test_a_second_pipeline_over_the_same_ledger_cannot_commit_again(self) -> None:
        self.pipeline.commit(self.approved)
        other = Pipeline(BOOKKEEPING, RuleExtractor(today=lambda: date(2026, 12, 21)), self.ledger, clock=clock, id_factory=ids("other"))
        rebuilt = other.get(self.pending.id)
        self.assertIsInstance(rebuilt, ApprovedRecord)
        with self.assertRaises(AlreadyCommittedError):
            other.commit(rebuilt)  # type: ignore[arg-type]

    def test_receipt_values_are_the_approved_values(self) -> None:
        receipt = self.pipeline.commit(self.approved)
        self.assertEqual(receipt.values, dict(self.approved.values))

    def test_committed_record_reports_the_committed_state(self) -> None:
        self.pipeline.commit(self.approved)
        self.assertEqual(self.approved.state, RecordState.COMMITTED)
        self.assertEqual(self.pipeline.get(self.pending.id).state, RecordState.COMMITTED)

    def test_commit_can_name_a_different_actor(self) -> None:
        receipt = self.pipeline.commit(self.approved, by="سامي")
        self.assertEqual(receipt.committed_by, "سامي")
        self.assertEqual(receipt.approved_by, "owner")


class RejectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = MemoryLedger()
        self.pipeline = pipeline_for(BOOKKEEPING, self.ledger)
        self.pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.rejected = self.pipeline.reject(self.pending, by="owner", reason="المبلغ غلط")

    def test_rejection_records_who_and_why(self) -> None:
        self.assertEqual(self.rejected.rejected_by, "owner")
        self.assertEqual(self.rejected.reason, "المبلغ غلط")
        self.assertEqual(self.rejected.state, RecordState.REJECTED)

    def test_a_rejected_record_has_no_approve_method(self) -> None:
        self.assertFalse(hasattr(self.rejected, "approve"))

    def test_approving_a_rejected_record_is_a_type_error(self) -> None:
        with self.assertRaises(TypeError):
            self.pipeline.approve(self.rejected, by="owner")  # type: ignore[arg-type]

    def test_a_stale_pending_handle_cannot_be_approved_after_rejection(self) -> None:
        with self.assertRaises(WrongStateError):
            self.pipeline.approve(self.pending, by="owner")

    def test_rejecting_twice_is_refused(self) -> None:
        with self.assertRaises(WrongStateError):
            self.pipeline.reject(self.pending, by="owner")

    def test_a_rejected_record_never_reaches_the_ledger_as_committed(self) -> None:
        kinds = [event.kind.value for event in self.ledger.events(self.pending.id)]
        self.assertEqual(kinds, ["created", "rejected"])


class AmendmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pipeline = pipeline_for(BOOKKEEPING)
        self.pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])

    def test_amend_replaces_a_value_and_bumps_the_revision(self) -> None:
        amended = self.pipeline.amend(self.pending, "amount", "1500 EGP")
        self.assertEqual(amended.values["amount"], Money(Decimal("1500"), "EGP"))
        self.assertEqual(amended.revision, self.pending.revision + 1)
        self.assertIn("amount", amended.amended)

    def test_amend_clears_a_field_with_an_empty_string(self) -> None:
        amended = self.pipeline.amend(self.pending, "vendor", "")
        self.assertNotIn("vendor", amended.values)
        self.assertIn("vendor", amended.missing)

    def test_amended_values_are_what_get_committed(self) -> None:
        amended = self.pipeline.amend(self.pending, "amount", "1500 EGP")
        approved = self.pipeline.approve(amended, by="owner")
        receipt = self.pipeline.commit(approved)
        self.assertEqual(receipt.values["amount"], Money(Decimal("1500"), "EGP"))

    def test_amend_coerces_each_type(self) -> None:
        schema = Schema(
            "coerce",
            (
                Field("when", FieldType.DATE),
                Field("at", FieldType.TIME),
                Field("count", FieldType.INTEGER),
                Field("ratio", FieldType.DECIMAL),
                Field("ok", FieldType.BOOLEAN),
            ),
        )
        pipeline = pipeline_for(schema)
        pending = pipeline.submit("١٢٣")
        pending = pipeline.amend(pending, "when", "2027-01-02")
        pending = pipeline.amend(pending, "at", "09:30")
        pending = pipeline.amend(pending, "count", "42")
        pending = pipeline.amend(pending, "ratio", "0.75")
        pending = pipeline.amend(pending, "ok", "نعم")
        self.assertEqual(pending.values["when"], date(2027, 1, 2))
        self.assertEqual(pending.values["at"], time(9, 30))
        self.assertEqual(pending.values["count"], 42)
        self.assertEqual(pending.values["ratio"], Decimal("0.75"))
        self.assertIs(pending.values["ok"], True)

    def test_amend_refuses_a_value_it_cannot_read(self) -> None:
        with self.assertRaises(ValueError):
            self.pipeline.amend(self.pending, "amount", "مش مبلغ")

    def test_amend_refuses_an_unknown_field(self) -> None:
        with self.assertRaises(KeyError):
            self.pipeline.amend(self.pending, "nope", "x")

    def test_amend_after_commit_is_refused(self) -> None:
        approved = self.pipeline.approve(self.pending, by="owner")
        self.pipeline.commit(approved)
        with self.assertRaises(TypeError):
            self.pipeline.amend(approved, "amount", "1")  # type: ignore[arg-type]


class TamperTests(unittest.TestCase):
    def test_commit_refuses_when_the_ledger_no_longer_matches_the_approval(self) -> None:
        ledger = MemoryLedger()
        pipeline = pipeline_for(BOOKKEEPING, ledger)
        pending = pipeline.submit(SAMPLES["bookkeeping_entry"])
        approved = pipeline.approve(pending, by="owner")
        snapshot = ledger._events[pending.id][-1].snapshot  # noqa: SLF001 - deliberate tampering
        snapshot["approval_digest"] = "0" * 64
        with self.assertRaises(TamperedRecordError):
            pipeline.commit(approved)


class ReadingBackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = MemoryLedger()
        self.pipeline = pipeline_for(BOOKKEEPING, self.ledger)

    def test_get_returns_the_right_class_for_each_state(self) -> None:
        pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.assertIsInstance(self.pipeline.get(pending.id), PendingRecord)
        approved = self.pipeline.approve(pending, by="owner")
        self.assertIsInstance(self.pipeline.get(pending.id), ApprovedRecord)
        self.pipeline.commit(approved)
        rebuilt = self.pipeline.get(pending.id)
        self.assertIsInstance(rebuilt, ApprovedRecord)
        self.assertTrue(rebuilt.committed)  # type: ignore[union-attr]

    def test_get_returns_a_rejected_record(self) -> None:
        pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.pipeline.reject(pending, by="owner")
        self.assertIsInstance(self.pipeline.get(pending.id), RejectedRecord)

    def test_receipt_is_none_before_commit(self) -> None:
        pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.assertIsNone(self.pipeline.receipt(pending.id))

    def test_history_lists_every_state_change(self) -> None:
        pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.pipeline.amend(pending, "note", "تعديل")
        approved = self.pipeline.approve(self.pipeline.get(pending.id), by="owner")  # type: ignore[arg-type]
        self.pipeline.commit(approved)
        kinds = [event.kind.value for event in self.pipeline.history(pending.id)]
        self.assertEqual(kinds, ["created", "amended", "approved", "committed"])

    def test_get_raises_for_an_unknown_id(self) -> None:
        with self.assertRaises(KeyError):
            self.pipeline.get("rec_nope")


if __name__ == "__main__":
    unittest.main()
