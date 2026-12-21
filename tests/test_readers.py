"""Readers: the text pass-through, and the local OCR path including its failure mode."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from iqrar.arabic import key_for
from iqrar.readers import OcrUnavailable, TesseractReader, TextReader, sniff_media_type

import hashlib


class TextReaderTests(unittest.TestCase):
    def test_digest_is_the_hash_of_the_normalised_text(self) -> None:
        result = TextReader().read("دفعت ١٢٠٠ جنيه")
        expected = hashlib.sha256(key_for("دفعت ١٢٠٠ جنيه").encode("utf-8")).hexdigest()
        self.assertEqual(result.digest, expected)
        self.assertEqual(result.kind, "text")

    def test_digit_style_does_not_change_the_digest(self) -> None:
        one = TextReader().read("دفعت ١٢٠٠ جنيه")
        two = TextReader().read("دفعت 1200 جنيه")
        self.assertEqual(one.digest, two.digest)

    def test_reads_from_a_path(self) -> None:
        folder = tempfile.mkdtemp(prefix="iqrar-reader-")
        path = Path(folder) / "note.txt"
        path.write_text("دفعت ١٢٠٠ جنيه", encoding="utf-8")
        self.assertEqual(TextReader().read(path).text, "دفعت ١٢٠٠ جنيه")

    def test_reads_from_utf8_bytes(self) -> None:
        self.assertEqual(TextReader().read("نص".encode("utf-8")).text, "نص")

    def test_preview_is_single_line_and_bounded(self) -> None:
        preview = TextReader().read("سطر\n" * 100).preview
        self.assertNotIn("\n", preview)
        self.assertLessEqual(len(preview), 161)


class MediaTypeTests(unittest.TestCase):
    def test_png(self) -> None:
        self.assertEqual(sniff_media_type(b"\x89PNG\r\n\x1a\n" + b"0" * 20), "image/png")

    def test_jpeg(self) -> None:
        self.assertEqual(sniff_media_type(b"\xff\xd8\xff\xe0" + b"0" * 20), "image/jpeg")

    def test_webp(self) -> None:
        self.assertEqual(sniff_media_type(b"RIFF0000WEBPVP8 "), "image/webp")

    def test_pdf_is_recognised_so_it_can_be_refused_with_a_reason(self) -> None:
        self.assertEqual(sniff_media_type(b"%PDF-1.7\n"), "application/pdf")

    def test_unknown_bytes(self) -> None:
        self.assertIsNone(sniff_media_type(b"hello there"))


class OcrFailureTests(unittest.TestCase):
    def test_missing_binary_is_reported_not_silently_empty(self) -> None:
        reader = TesseractReader(binary="definitely-not-tesseract")
        ok, reason = reader.available()
        self.assertFalse(ok)
        self.assertIn("tesseract", reason)

    def test_reading_an_image_without_the_binary_raises(self) -> None:
        reader = TesseractReader(binary="definitely-not-tesseract")
        with self.assertRaises(OcrUnavailable):
            reader.read(b"\x89PNG\r\n\x1a\n" + b"0" * 64)

    def test_reading_a_non_image_raises(self) -> None:
        with self.assertRaises(OcrUnavailable):
            TesseractReader().read(b"just text")

    def test_reading_a_pdf_says_what_to_do_instead(self) -> None:
        with self.assertRaises(OcrUnavailable) as caught:
            TesseractReader().read(b"%PDF-1.7\n" + b"0" * 64)
        self.assertIn("image", str(caught.exception))


class BundledDataTests(unittest.TestCase):
    def test_the_arabic_model_is_bundled_with_the_package(self) -> None:
        import iqrar

        data = Path(iqrar.__file__).resolve().parent / "data" / "ara.traineddata"
        self.assertTrue(data.is_file(), "ara.traineddata should ship inside the package")
        self.assertGreater(data.stat().st_size, 100_000)

    @unittest.skipIf(shutil.which("tesseract") is None, "tesseract binary not installed")
    def test_reads_the_sample_receipt(self) -> None:
        sample = Path(__file__).resolve().parents[1] / "docs" / "sample-receipt.png"
        if not sample.is_file():
            self.skipTest("sample receipt image not present")
        result = TesseractReader().read(sample)
        self.assertEqual(result.kind, "image")
        self.assertEqual(result.media_type, "image/png")
        self.assertIn("247", result.text)
        self.assertIn("ماركت", result.text)


if __name__ == "__main__":
    unittest.main()
