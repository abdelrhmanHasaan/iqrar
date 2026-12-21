"""Normalisation: the text folds, and the offsets still point at the original."""

from __future__ import annotations

import unittest

from iqrar.arabic import key_for, match_key, normalize


class NormalisationTests(unittest.TestCase):
    def test_diacritics_are_dropped(self) -> None:
        self.assertEqual(normalize("أَلْف").text, "الف")

    def test_alef_forms_fold(self) -> None:
        self.assertEqual(normalize("إحنا آمنين").text, "احنا امنين")

    def test_teh_marbuta_folds_to_heh(self) -> None:
        self.assertEqual(normalize("فاتورة").text, "فاتوره")

    def test_arabic_indic_digits_become_ascii(self) -> None:
        self.assertEqual(normalize("١٢٣٤٥٦٧٨٩٠").text, "1234567890")

    def test_eastern_arabic_digits_become_ascii(self) -> None:
        self.assertEqual(normalize("۱۲۳").text, "123")

    def test_decimal_separator_folds(self) -> None:
        self.assertEqual(normalize("٢٤٧٫٥٠").text, "247.50")

    def test_tatweel_is_dropped(self) -> None:
        self.assertEqual(normalize("مـيـة").text, "ميه")

    def test_bidi_marks_are_dropped(self) -> None:
        # OCR output carries right-to-left marks that would otherwise stick to a word.
        self.assertEqual(normalize("\u200fالاجمالي\u200e").text, "الاجمالي")

    def test_spans_point_into_the_original_text(self) -> None:
        raw = "دفعت أَلْف جنيه"
        norm = normalize(raw)
        start = norm.text.index("الف")
        span = norm.span(start, start + 3)
        self.assertEqual(raw[span[0] : span[1]], "أَلْف")

    def test_slice_returns_original_spelling(self) -> None:
        raw = "دفعت أَلْف جنيه"
        norm = normalize(raw)
        start = norm.text.index("جنيه")
        self.assertEqual(norm.slice(start, start + 4), "جنيه")

    def test_tokens_trim_punctuation_but_keep_offsets(self) -> None:
        raw = "ملاحظة: خضار، والأسبوع."
        tokens = normalize(raw).tokens()
        self.assertEqual([token.text for token in tokens], ["ملاحظه", "خضار", "والاسبوع"])
        self.assertEqual(raw[tokens[1].raw_start : tokens[1].raw_end], "خضار")

    def test_key_ignores_digit_style_and_spacing(self) -> None:
        self.assertEqual(key_for("دفعت ١٢٠٠  جنيه"), key_for("دفعت 1200 جنيه"))

    def test_key_ignores_diacritics(self) -> None:
        self.assertEqual(key_for("أَلْف"), key_for("الف"))

    def test_key_keeps_words_apart(self) -> None:
        self.assertNotEqual(key_for("دفعت ١٢٠٠"), key_for("دفعت ١٢٠١"))

    def test_match_key_casefolds_latin(self) -> None:
        self.assertEqual(match_key("EGP"), "egp")

    def test_empty_text_is_safe(self) -> None:
        self.assertEqual(normalize("").text, "")
        self.assertEqual(normalize("").tokens(), [])
        self.assertEqual(normalize("").span(0, 0), (0, 0))


if __name__ == "__main__":
    unittest.main()
