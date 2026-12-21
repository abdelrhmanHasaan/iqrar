"""Idempotency: the same input submitted twice must not create two records.

Retries are the reason this exists. A caller that times out and tries again, a
queue that redelivers, a supervisor who sends the same voice note twice: none of
them should produce a second bookkeeping entry.
"""

from __future__ import annotations

import threading
import unittest
from datetime import date

from iqrar import AlreadyDecidedError, MemoryLedger, Pipeline, RuleExtractor, SqliteLedger
from iqrar.examples import BOOKKEEPING, CLINIC_BOOKING, SAMPLES
from tests.helpers import StubReader, clock, ids, pipeline_for

import tempfile
from pathlib import Path


class DuplicateSubmissionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = MemoryLedger()
        self.pipeline = pipeline_for(BOOKKEEPING, self.ledger)

    def test_the_same_text_twice_returns_the_same_record(self) -> None:
        first = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        second = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.assertEqual(first.id, second.id)
        self.assertFalse(first.duplicate)
        self.assertTrue(second.duplicate)
        self.assertEqual(len(self.ledger), 1)

    def test_the_ledger_holds_one_record(self) -> None:
        self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.assertEqual(len(self.pipeline.records()), 1)

    def test_typography_does_not_make_a_new_record(self) -> None:
        first = self.pipeline.submit("دفعت ١٢٠٠ جنيه في سوق الخضار امبارح")
        second = self.pipeline.submit("دفعت   1200 جنيه في سوق الخضار امبارح")
        self.assertEqual(first.id, second.id)

    def test_different_words_make_a_new_record(self) -> None:
        first = self.pipeline.submit("دفعت ١٢٠٠ جنيه في سوق الخضار امبارح")
        second = self.pipeline.submit("دفعت ١٢٠٠ جنيه في محل الأدوات امبارح")
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(len(self.ledger), 2)

    def test_a_different_schema_makes_a_new_record(self) -> None:
        other = Pipeline(
            CLINIC_BOOKING,
            RuleExtractor(today=lambda: date(2026, 12, 21)),
            self.ledger,
            clock=clock,
            id_factory=ids("clinic"),
        )
        first = self.pipeline.submit("دفعت ١٢٠٠ جنيه في سوق الخضار")
        second = other.submit("دفعت ١٢٠٠ جنيه في سوق الخضار")
        self.assertNotEqual(first.id, second.id)

    def test_a_different_extractor_makes_a_new_record(self) -> None:
        other = Pipeline(
            BOOKKEEPING,
            StubExtractor(),  # type: ignore[arg-type]
            self.ledger,
            clock=clock,
            id_factory=ids("stub"),
        )
        first = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        second = other.submit(SAMPLES["bookkeeping_entry"])
        self.assertNotEqual(first.id, second.id)

    def test_resubmitting_a_committed_input_is_refused(self) -> None:
        pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.pipeline.commit(self.pipeline.approve(pending, by="owner"))
        with self.assertRaises(AlreadyDecidedError) as caught:
            self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.assertEqual(caught.exception.record_id, pending.id)
        self.assertEqual(len(self.ledger), 1)

    def test_resubmitting_a_rejected_input_is_refused(self) -> None:
        pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.pipeline.reject(pending, by="owner")
        with self.assertRaises(AlreadyDecidedError):
            self.pipeline.submit(SAMPLES["bookkeeping_entry"])

    def test_an_amended_record_comes_back_with_its_amendments(self) -> None:
        pending = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.pipeline.amend(pending, "note", "ملاحظة معدلة")
        again = self.pipeline.submit(SAMPLES["bookkeeping_entry"])
        self.assertEqual(again.id, pending.id)
        self.assertEqual(again.values["note"], "ملاحظة معدلة")
        self.assertIn("note", again.amended)


class ImageIdempotencyTests(unittest.TestCase):
    def test_the_same_image_bytes_produce_one_record(self) -> None:
        reader = StubReader("الاجمالي 247.50 EGP", digest="abc123")
        pipeline = pipeline_for(BOOKKEEPING, readers={"image": reader})
        first = pipeline.submit(b"\x89PNG\r\n\x1a\nfake")
        second = pipeline.submit(b"\x89PNG\r\n\x1a\nfake")
        self.assertEqual(first.id, second.id)
        self.assertTrue(second.duplicate)

    def test_different_image_bytes_produce_two_records(self) -> None:
        pipeline = pipeline_for(BOOKKEEPING, readers={"image": StubReader("نص", digest="a")})
        first = pipeline.submit(b"\x89PNG\r\n\x1a\none")
        pipeline._readers["image"] = StubReader("نص", digest="b")  # noqa: SLF001
        second = pipeline.submit(b"\x89PNG\r\n\x1a\ntwo")
        self.assertNotEqual(first.id, second.id)


class ConcurrencyTests(unittest.TestCase):
    def test_ten_threads_submitting_the_same_text_create_one_record(self) -> None:
        folder = tempfile.mkdtemp(prefix="iqrar-test-")
        path = Path(folder) / "ledger.db"
        ledger = SqliteLedger(path)
        results: list[str] = []
        errors: list[BaseException] = []
        barrier = threading.Barrier(10)

        def worker(index: int) -> None:
            pipeline = Pipeline(
                BOOKKEEPING,
                RuleExtractor(today=lambda: date(2026, 12, 21)),
                ledger,
                clock=clock,
                id_factory=ids(f"w{index}-"),
            )
            try:
                barrier.wait()
                results.append(pipeline.submit(SAMPLES["bookkeeping_entry"]).id)
            except BaseException as error:  # noqa: BLE001 - surfaced below
                errors.append(error)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(ledger.count(), 1)
        ledger.close()


class StubExtractor:
    """A second extractor identity, to prove the name is part of the key."""

    name = "stub-extractor/1"

    def extract(self, text: str, schema: object) -> object:
        from iqrar.extract import Extraction

        return Extraction(values={}, evidence=(), confidence={}, missing=("amount",))


if __name__ == "__main__":
    unittest.main()
