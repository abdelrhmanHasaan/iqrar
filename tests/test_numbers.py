"""Numbers: digits with either separator convention, and spelled-out Arabic."""

from __future__ import annotations

import unittest
from decimal import Decimal

from iqrar.arabic import normalize
from iqrar.numbers import parse_digits, parse_word_number, scan_numbers


class DigitTests(unittest.TestCase):
    def test_plain_integer(self) -> None:
        self.assertEqual(parse_digits("1200"), Decimal("1200"))

    def test_thousands_separator(self) -> None:
        self.assertEqual(parse_digits("1,200"), Decimal("1200"))
        self.assertEqual(parse_digits("2,400"), Decimal("2400"))

    def test_two_decimals(self) -> None:
        self.assertEqual(parse_digits("247.50"), Decimal("247.50"))
        self.assertEqual(parse_digits("12.00"), Decimal("12.00"))

    def test_both_separators(self) -> None:
        self.assertEqual(parse_digits("1,200.50"), Decimal("1200.50"))

    def test_european_order(self) -> None:
        self.assertEqual(parse_digits("1.200,50"), Decimal("1200.50"))

    def test_three_digit_group_is_thousands(self) -> None:
        self.assertEqual(parse_digits("1.200"), Decimal("1200"))

    def test_not_a_number(self) -> None:
        self.assertIsNone(parse_digits("سلام"))
        self.assertIsNone(parse_digits(""))


class WordNumberTests(unittest.TestCase):
    def value(self, text: str) -> tuple[Decimal, int]:
        return parse_word_number(normalize(text).tokens() and [t.text for t in normalize(text).tokens()])

    def test_single_unit(self) -> None:
        self.assertEqual(self.value("واحد"), (Decimal(1), 1))

    def test_egyptian_two(self) -> None:
        self.assertEqual(self.value("اتنين"), (Decimal(2), 1))

    def test_hundred_and_tens(self) -> None:
        self.assertEqual(self.value("مية وخمسين"), (Decimal(150), 2))

    def test_thousand_with_connector(self) -> None:
        self.assertEqual(self.value("ألف وميتين"), (Decimal(1200), 2))

    def test_plural_scale(self) -> None:
        self.assertEqual(self.value("تلات آلاف"), (Decimal(3000), 2))

    def test_tens_before_scale(self) -> None:
        self.assertEqual(self.value("خمسة وعشرين ألف"), (Decimal(25000), 3))

    def test_million(self) -> None:
        self.assertEqual(self.value("مليون"), (Decimal(1000000), 1))

    def test_fraction_after_number(self) -> None:
        self.assertEqual(self.value("سبعة ونص"), (Decimal("7.5"), 2))

    def test_fraction_alone(self) -> None:
        self.assertEqual(self.value("نص"), (Decimal("0.5"), 1))

    def test_non_number_consumes_nothing(self) -> None:
        self.assertEqual(self.value("سلام"), (Decimal(0), 0))


class ScanTests(unittest.TestCase):
    def test_finds_arabic_indic_digits(self) -> None:
        found = scan_numbers(normalize("دفعت ١٢٠٠ جنيه"))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].value, Decimal("1200"))
        self.assertEqual(found[0].kind, "digits")

    def test_finds_word_number_with_span(self) -> None:
        raw = "دفعت ألف وميتين جنيه"
        found = scan_numbers(normalize(raw))
        self.assertEqual(found[0].value, Decimal("1200"))
        self.assertEqual(raw[found[0].start : found[0].end], "ألف وميتين")

    def test_finds_money_style_decimal(self) -> None:
        found = scan_numbers(normalize("الاجمالي ٢٤٧٫٥٠ جنيه"))
        self.assertEqual(found[0].value, Decimal("247.50"))

    def test_numbers_are_sorted_by_position(self) -> None:
        found = scan_numbers(normalize("خمسة جنيه و ١٢ دولار"))
        self.assertEqual([item.value for item in found], [Decimal(5), Decimal(12)])


if __name__ == "__main__":
    unittest.main()
