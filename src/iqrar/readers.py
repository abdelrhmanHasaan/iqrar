"""The read stage: text in, or an image turned into text by a local OCR.

Reading is the first of the four stages and the only one with an external
dependency. Text needs nothing. An image needs Tesseract with Arabic data, and
the package ships that data (Apache-2.0, see ``data/ATTRIBUTION.md``) so the
only system requirement is the ``tesseract`` binary itself.

If the binary is missing, :class:`TesseractReader` raises :class:`OcrUnavailable`
with the install line in the message. It never silently returns an empty string,
because an empty string would produce an empty record that a person might
approve.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from .arabic import key_for


class OcrUnavailable(RuntimeError):
    """Raised when an image is submitted and no working local OCR is available."""


@dataclass(frozen=True, slots=True)
class ReadResult:
    """What the read stage produced."""

    kind: str
    """``"text"`` or ``"image"``."""

    text: str
    """The text the extractor will see."""

    digest: str
    """Hex SHA-256 of the normalised text, or of the image bytes."""

    media_type: str | None = None
    """MIME type of the original bytes, when the source was an image."""

    @property
    def preview(self) -> str:
        """A single-line preview, safe for a listing."""
        collapsed = " ".join(self.text.split())
        return collapsed[:160] + ("…" if len(collapsed) > 160 else "")


@runtime_checkable
class Reader(Protocol):
    """Turns a submitted input into text the extractor can read."""

    name: str
    """A stable identifier for the reader, e.g. ``"tesseract/ara+eng"``."""

    def read(self, source: str | bytes | Path) -> ReadResult:
        """Read ``source`` and return its text plus a digest of its content."""
        ...


class TextReader:
    """Passes text through, hashing its normalised form for idempotency."""

    name = "text/1"

    def read(self, source: str | bytes | Path) -> ReadResult:
        """Return the text unchanged, with a digest of its normalised form."""
        if isinstance(source, Path):
            text = source.read_text(encoding="utf-8")
        elif isinstance(source, bytes):
            text = source.decode("utf-8")
        else:
            text = source
        return ReadResult(kind="text", text=text, digest=hashlib.sha256(key_for(text).encode("utf-8")).hexdigest())


_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
    (b"BM", "image/bmp"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
)


def sniff_media_type(data: bytes) -> str | None:
    """Return the MIME type of an image from its first bytes."""
    for signature, media_type in _SIGNATURES:
        if data.startswith(signature):
            return media_type
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:5] == b"%PDF-":
        return "application/pdf"
    return None


class TesseractReader:
    """Local OCR through the Tesseract binary, with Arabic data bundled.

    Args:
        lang: Tesseract language string. ``"ara+eng"`` reads Arabic with Latin
            numerals and brand names, which is what Egyptian receipts mix.
        data_dir: Directory holding ``ara.traineddata``. Defaults to the copy
            shipped inside the package, then to whatever Tesseract finds itself.
        binary: Name or path of the Tesseract executable.

    Raises:
        OcrUnavailable: from :meth:`read`, when the binary or the Arabic data is
            not there.
    """

    name = "tesseract/ara+eng"

    def __init__(self, *, lang: str = "ara+eng", data_dir: str | Path | None = None, binary: str = "tesseract") -> None:
        self.lang = lang
        self.binary = binary
        self.data_dir = self._resolve_data_dir(data_dir)

    def _resolve_data_dir(self, data_dir: str | Path | None) -> Path | None:
        candidates: list[Path] = []
        if data_dir is not None:
            candidates.append(Path(data_dir))
        env = os.environ.get("IQRAR_TESSDATA")
        if env:
            candidates.append(Path(env))
        candidates.append(Path(__file__).resolve().parent / "data")
        for candidate in candidates:
            if (candidate / "ara.traineddata").exists():
                return candidate
        return None

    def available(self) -> tuple[bool, str]:
        """Return whether OCR can run here, and a reason when it cannot."""
        if shutil.which(self.binary) is None:
            return False, f"{self.binary!r} is not on PATH: install it with `apt-get install tesseract-ocr`"
        if self.data_dir is None:
            listing = subprocess.run(
                [self.binary, "--list-langs"], capture_output=True, text=True, timeout=30, check=False
            )
            if "ara" not in listing.stdout.split():
                return False, "Tesseract has no Arabic data: install `tesseract-ocr-ara` or set IQRAR_TESSDATA"
        return True, ""

    def read(self, source: str | bytes | Path) -> ReadResult:
        """OCR an image into text, and hash the image bytes for idempotency."""
        data = source if isinstance(source, bytes) else Path(source).read_bytes()
        media_type = sniff_media_type(data)
        if media_type is None:
            raise OcrUnavailable("the uploaded file is not a PNG, JPEG, GIF, BMP, TIFF or WEBP image")
        if media_type == "application/pdf":
            raise OcrUnavailable("PDFs are not read directly: export the page as an image first")
        ok, reason = self.available()
        if not ok:
            raise OcrUnavailable(reason)

        suffix = "." + media_type.split("/")[1].replace("jpeg", "jpg")
        with tempfile.TemporaryDirectory(prefix="iqrar-ocr-") as folder:
            path = Path(folder) / f"input{suffix}"
            path.write_bytes(data)
            command = [self.binary, str(path), "stdout", "-l", self.lang, "--psm", "6"]
            if self.data_dir is not None:
                command += ["--tessdata-dir", str(self.data_dir)]
            completed = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
        if completed.returncode != 0:
            raise OcrUnavailable(f"tesseract failed: {completed.stderr.strip()[:300]}")
        text = "\n".join(line.strip() for line in completed.stdout.splitlines() if line.strip())
        return ReadResult(
            kind="image",
            text=text,
            digest=hashlib.sha256(data).hexdigest(),
            media_type=media_type,
        )
