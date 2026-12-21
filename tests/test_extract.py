"""The rule extractor: the three example domains, evidence, and honest gaps."""

from __future__ import annotations

import unittest
from datetime import date, time
from decimal import Decimal

from iqrar import Field, FieldType, Money, RuleExtractor, Schema
from iqrar.examples import BOOKKEEPING, CLINIC_BOOKING, RECEIPT_LINE, SAMPLES
from tests.helpers import TODAY


def extractor() -> RuleExtractor:
    return RuleExtractor(today=lambda: TODAY)


class BookkeepingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.result = extractor().extract(SAMPLES["bookkeeping_entry"], BOOKKEEPING)

    def test_amount_is_parsed_from_words(self) -> None:
        self.assertEqual(self.result.values["amount"], Money(Decimal("1200"), "EGP"))

    def test_vendor_is_captured_after_its_anchor(self) -> None:
        self.assertEqual(self.result.values["vendor"], "سوق الخضار")

    def test_relative_date_is_resolved(self) -> None:
        self.assertEqual(self.result.values["date"], date(2026, 12, 20))

    def test_note_is_captured_after_the_colon(self) -> None:
        self.assertEqual(self.result.values["note"], "خضار الأسبوع")

    def test_nothing_is_missing(self) -> None:
        self.assertEqual(self.result.missing, ())

    def test_evidence_points_at_the_original_substring(self) -> None:
        raw = SAMPLES["bookkeeping_entry"]
        for item in self.result.evidence:
            self.assertEqual(raw[item.start : item.end], item.text)
            self.assertTrue(item.text.strip())

    def test_amount_evidence_covers_the_currency_word(self) -> None:
        evidence = next(item for item in self.result.evidence if item.field == "amount")
        self.assertIn("جنيه", evidence.text)


class ClinicTests(unittest.TestCase):
    def setUp(self) -> None:
        self.result = extractor().extract(SAMPLES["clinic_booking"], CLINIC_BOOKING)

    def test_patient(self) -> None:
        self.assertEqual(self.result.values["patient"], "د. سارة")

    def test_phone_is_normalised_to_e164(self) -> None:
        self.assertEqual(self.result.values["phone"], "+201093411611")

    def test_date_and_time(self) -> None:
        self.assertEqual(self.result.values["date"], date(2026, 12, 22))
        self.assertEqual(self.result.values["time"], time(16, 0))

    def test_nothing_is_missing(self) -> None:
        self.assertEqual(self.result.missing, ())


class ReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        text = "سوبر ماركت النور\nالاجمالي ٢٤٧٫٥٠ جنيه\nالتاريخ ١٥/٠٣/٢٠٢٦"
        self.result = extractor().extract(text, RECEIPT_LINE)

    def test_total_prefers_the_hinted_amount(self) -> None:
        self.assertEqual(self.result.values["total"], Money(Decimal("247.50"), "EGP"))

    def test_date(self) -> None:
        self.assertEqual(self.result.values["date"], date(2026, 3, 15))

    def test_optional_fields_may_be_absent_without_blocking(self) -> None:
        self.assertEqual(self.result.missing, ())

    def test_hinted_amount_beats_an_unhinted_one(self) -> None:
        text = "قلم 10 جنيه\nالاجمالي 25 جنيه"
        result = extractor().extract(text, RECEIPT_LINE)
        self.assertEqual(result.values["total"], Money(Decimal("25"), "EGP"))


class HonestyTests(unittest.TestCase):
    def test_no_numbers_means_no_values(self) -> None:
        result = extractor().extract("مفيش أرقام هنا خالص", BOOKKEEPING)
        self.assertEqual(dict(result.values), {})
        self.assertEqual(result.missing, ("amount", "vendor", "date"))

    def test_a_hint_word_can_capture_a_phrase_that_is_not_really_a_vendor(self) -> None:
        # A known limit, kept visible on purpose: "في" anchors the vendor field,
        # so whatever follows it is captured. The reviewer sees the evidence and
        # the confidence, and this is exactly why the approval step exists.
        result = extractor().extract("مفيش أي أرقام في الرسالة دي", BOOKKEEPING)
        self.assertEqual(result.values.get("vendor"), "الرسالة دي")
        self.assertEqual(result.missing, ("amount", "date"))

    def test_a_bare_number_is_not_guessed_as_money(self) -> None:
        schema = Schema("m", (Field("amount", FieldType.MONEY),))
        result = extractor().extract("فيه ٥ أشياء في الشنطة", schema)
        self.assertNotIn("amount", result.values)

    def test_grams_are_not_a_currency(self) -> None:
        schema = Schema("m", (Field("total", FieldType.MONEY, hints=("اجمالي",)),))
        result = extractor().extract("جبنة 500 جم", schema)
        self.assertNotIn("total", result.values)

    def test_a_number_inside_a_date_is_not_money(self) -> None:
        schema = Schema("m", (Field("amount", FieldType.MONEY),))
        result = extractor().extract("ميعاد 2026-03-15", schema)
        self.assertNotIn("amount", result.values)

    def test_extraction_is_deterministic(self) -> None:
        first = extractor().extract(SAMPLES["clinic_booking"], CLINIC_BOOKING)
        second = extractor().extract(SAMPLES["clinic_booking"], CLINIC_BOOKING)
        self.assertEqual(first.values, second.values)
        self.assertEqual(first.evidence, second.evidence)
        self.assertEqual(first.confidence, second.confidence)

    def test_confidence_is_lower_for_unanchored_values(self) -> None:
        anchored = extractor().extract("الاجمالي ٢٤٧٫٥٠ جنيه", RECEIPT_LINE)
        bare = extractor().extract("حاجة بـ ٢٤٧٫٥٠ جنيه", RECEIPT_LINE)
        self.assertGreater(anchored.confidence["total"], bare.confidence["total"])

    def test_every_field_gets_a_confidence(self) -> None:
        result = extractor().extract(SAMPLES["bookkeeping_entry"], BOOKKEEPING)
        self.assertEqual(set(result.confidence), set(result.values))

    def test_empty_text_yields_missing_required_fields(self) -> None:
        result = extractor().extract("", BOOKKEEPING)
        self.assertEqual(result.values, {})
        self.assertIn("amount", result.missing)


class SchemaValidationTests(unittest.TestCase):
    def test_field_names_must_be_snake_case(self) -> None:
        with self.assertRaises(ValueError):
            Field("Amount", FieldType.MONEY)

    def test_duplicate_field_names_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            Schema("s", (Field("a", FieldType.TEXT), Field("a", FieldType.TEXT)))

    def test_a_schema_needs_a_field(self) -> None:
        with self.assertRaises(ValueError):
            Schema("s", ())

    def test_fingerprint_changes_with_the_shape(self) -> None:
        one = Schema("s", (Field("a", FieldType.TEXT),))
        two = Schema("s", (Field("a", FieldType.TEXT), Field("b", FieldType.DATE)))
        self.assertNotEqual(one.fingerprint, two.fingerprint)

    def test_fingerprint_changes_with_the_version(self) -> None:
        one = Schema("s", (Field("a", FieldType.TEXT),), version=1)
        two = Schema("s", (Field("a", FieldType.TEXT),), version=2)
        self.assertNotEqual(one.fingerprint, two.fingerprint)

    def test_schema_round_trips_through_json(self) -> None:
        self.assertEqual(Schema.from_json(BOOKKEEPING.to_json()).fingerprint, BOOKKEEPING.fingerprint)


if __name__ == "__main__":
    unittest.main()
