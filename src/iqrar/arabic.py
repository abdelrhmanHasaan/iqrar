"""Arabic text normalisation that preserves character offsets.

The extractor needs two things from normalisation at the same time: text that is
easy to match against a lexicon, and evidence spans that point back into the
original string a human will read. Those pull in opposite directions, because
stripping a diacritic shortens the string.

The solution here is :class:`Normalized`, which keeps the original text and a
per-character index map from the normalised string back to the original. Every
recogniser works on ``Normalized.text`` and reports spans through
:meth:`Normalized.span`, so the highlight a reviewer sees in the browser face
lands on the exact characters that produced the value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Harakat, tanween, shadda, sukun, superscript alef and the tatweel used for
#: justification. All of them are typography: they never change a word's meaning
#: for matching purposes.
_TASHKEEL = frozenset(
    list(range(0x064B, 0x0660))
    + [0x0670, 0x0640, 0x06D6, 0x06D7, 0x06D8, 0x06D9, 0x06DA, 0x06DB]
    # bidi control characters: OCR output is full of them (RLM, LRM, embeddings,
    # isolates), and they are invisible, so they must not glue themselves to a
    # word and stop it matching a lexicon entry.
    + [0x200E, 0x200F, 0x061C]
    + list(range(0x202A, 0x202F))
    + list(range(0x2066, 0x206A))
    + [0xFEFF]
)

#: One-to-one letter folds. Length preserving, which keeps the index map trivial.
_FOLD = {
    "\u0623": "\u0627",  # أ -> ا
    "\u0625": "\u0627",  # إ -> ا
    "\u0622": "\u0627",  # آ -> ا
    "\u0671": "\u0627",  # ٱ -> ا
    "\u0649": "\u064A",  # ى -> ي
    "\u0626": "\u064A",  # ئ -> ي
    "\u0624": "\u0648",  # ؤ -> و
    "\u0629": "\u0647",  # ة -> ه
    "\u06A9": "\u0643",  # ک -> ك
    "\u06CC": "\u064A",  # ی -> ي
    "\u06BE": "\u0647",  # ھ -> ه
    "\u0640": "\u0640",  # tatweel handled by _TASHKEEL
}

#: Arabic-Indic and Eastern Arabic-Indic digits, plus the two Arabic separators.
_DIGITS = {chr(0x0660 + i): str(i) for i in range(10)}
_DIGITS.update({chr(0x06F0 + i): str(i) for i in range(10)})
_DIGITS["\u066B"] = "."  # ٫ decimal separator
_DIGITS["\u066C"] = ","  # ٬ thousands separator
_DIGITS["\u060C"] = ","  # ، Arabic comma
_DIGITS["\u061B"] = ";"  # ؛ Arabic semicolon
_DIGITS["\u061F"] = "?"  # ؟ Arabic question mark
_DIGITS["\u00A0"] = " "  # non-breaking space

_WS = re.compile(r"[ \t\r\n\f\v]+")


@dataclass(frozen=True, slots=True)
class Token:
    """One whitespace-delimited word of a :class:`Normalized` string."""

    text: str
    """The normalised word, with surrounding punctuation removed."""

    start: int
    """Start offset of the word in the normalised string."""

    end: int
    """End offset (exclusive) of the word in the normalised string."""

    raw_start: int
    """Start offset of the word in the original text."""

    raw_end: int
    """End offset (exclusive) of the word in the original text."""


class Normalized:
    """A normalised copy of a string plus the map back to its offsets."""

    __slots__ = ("raw", "text", "_map")

    def __init__(self, raw: str) -> None:
        out: list[str] = []
        index: list[int] = []
        for position, character in enumerate(raw):
            code = ord(character)
            if code in _TASHKEEL:
                continue
            replacement = _DIGITS.get(character) or _FOLD.get(character) or character
            for produced in replacement:
                out.append(produced)
                index.append(position)
        self.raw = raw
        self.text = "".join(out)
        self._map = index

    def span(self, start: int, end: int) -> tuple[int, int]:
        """Map a span of the normalised text back onto the original text."""
        if not self._map:
            return (0, 0)
        start = max(0, min(start, len(self._map)))
        end = max(start, min(end, len(self._map)))
        if start == end:
            offset = self._map[start] if start < len(self._map) else len(self.raw)
            return (offset, offset)
        return (self._map[start], self._map[end - 1] + 1)

    def slice(self, start: int, end: int) -> str:
        """Return the original text covered by a normalised span."""
        raw_start, raw_end = self.span(start, end)
        return self.raw[raw_start:raw_end]

    def tokens(self) -> list[Token]:
        """Split the normalised text into words, trimming edge punctuation."""
        result: list[Token] = []
        for match in re.finditer(r"\S+", self.text):
            raw = match.group(0)
            core = raw.strip(".,;:!?()[]{}<>\"'«»…،؛؟*-_/\\|")
            if not core:
                continue
            lead = len(raw) - len(raw.lstrip(".,;:!?()[]{}<>\"'«»…،؛؟*-_/\\|"))
            start = match.start() + lead
            result.append(
                Token(
                    text=core,
                    start=start,
                    end=start + len(core),
                    raw_start=self.span(start, start + len(core))[0],
                    raw_end=self.span(start, start + len(core))[1],
                )
            )
        return result

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Normalized({self.text!r})"


def normalize(text: str) -> Normalized:
    """Normalise Arabic text for matching while keeping offsets intact."""
    return Normalized(text)


def match_key(text: str) -> str:
    """Return the folded, whitespace-collapsed form of ``text``.

    Used to build lexicon keys and to compare hint words, so that "ألف",
    "الف" and "اَلْف" all land on the same key.
    """
    return _WS.sub(" ", normalize(text).text).strip().casefold()


def key_for(text: str) -> str:
    """Return a stable comparison key for an input text.

    This is what idempotency hashes: it ignores diacritics, tatweel, digit
    style (Arabic-Indic versus ASCII), Arabic punctuation and repeated spaces.
    It does not ignore words, so two different messages never collide.
    """
    return _WS.sub(" ", normalize(text).text).strip().casefold()
