"""Arabic number parsing: digits, number words, and the fractions people use.

Arabic messages mix three notations freely, sometimes in one sentence:
ASCII digits, Arabic-Indic digits (٠-٩), and spelled-out words ("ألف وميتين").
:func:`scan_numbers` finds all three in a normalised string and reports each one
with the span it came from, so the extractor can treat a written 1200 and a
spoken "ألف وميتين" as the same kind of evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from .arabic import Normalized, match_key


def _k(*words: str) -> dict[str, Decimal]:
    """Build a lexicon keyed by the same folding the text goes through."""
    return {match_key(word): Decimal(value) for word, value in (w.split("=") for w in words)}


# Lexicons are written as "word=value" so the folded key is produced by the same
# normaliser that folds the input text. That keeps "ألف" and "الف" from drifting
# apart, which is the classic way Arabic lexicons silently stop matching.
_UNITS = _k(
    "صفر=0", "واحد=1", "واحدة=1", "واحده=1", "اتنين=2", "اثنين=2", "تنين=2", "اثنتين=2",
    "تلاتة=3", "تلاته=3", "ثلاثة=3", "ثلاثه=3", "تلات=3", "ثلاث=3", "تالتة=3",
    "اربعة=4", "اربعه=4", "أربعة=4", "اربع=4", "أربع=4",
    "خمسة=5", "خمسه=5", "خمس=5",
    "ستة=6", "سته=6", "ست=6",
    "سبعة=7", "سبعه=7", "سبع=7",
    "تمانية=8", "تمانيه=8", "ثمانية=8", "ثمانيه=8", "تمان=8", "ثمان=8", "تمن=8",
    "تسعة=9", "تسعه=9", "تسع=9",
    "عشرة=10", "عشره=10", "عشر=10",
)

_TEENS = _k(
    "حداشر=11", "احداشر=11", "أحد عشر=11", "احد عشر=11", "واحد عشر=11",
    "اتناشر=12", "اثناشر=12", "اثنا عشر=12", "اتنا عشر=12", "اثني عشر=12",
    "تلاتاشر=13", "تلتاشر=13", "ثلاثة عشر=13", "ثلاثه عشر=13", "ثلاث عشر=13",
    "اربعطاشر=14", "اربعتاشر=14", "أربعة عشر=14", "اربعة عشر=14",
    "خمستاشر=15", "خمسطاشر=15", "خمسة عشر=15", "خمسه عشر=15",
    "ستاشر=16", "سطاشر=16", "ستة عشر=16", "سته عشر=16",
    "سبعتاشر=17", "سبعة عشر=17", "سبعه عشر=17",
    "تمنتاشر=18", "تمنتعشر=18", "ثمانية عشر=18", "ثمانيه عشر=18",
    "تسعتاشر=19", "تسعة عشر=19", "تسعه عشر=19",
)

_TENS = _k(
    "عشرين=20", "عشرون=20",
    "تلاتين=30", "ثلاثين=30", "ثلاثون=30", "تلتين=30",
    "اربعين=40", "أربعين=40", "اربعون=40",
    "خمسين=50", "خمسون=50",
    "ستين=60", "ستون=60",
    "سبعين=70", "سبعون=70",
    "تمانين=80", "ثمانين=80", "ثمانون=80",
    "تسعين=90", "تسعون=90",
)

_HUNDREDS = _k(
    "مية=100", "ميه=100", "مائة=100", "مئة=100", "مئه=100", "مأة=100", "مايه=100",
    "ميتين=200", "مئتين=200", "مائتين=200", "ميتان=200",
    "تلتمية=300", "تلاتمية=300", "تلاتميه=300", "ثلاثمئة=300", "ثلاثمائة=300",
    "ربعمية=400", "ربعميه=400", "اربعمئة=400", "أربعمائة=400",
    "خمسمية=500", "خمسميه=500", "خمسمئة=500", "خمسمائة=500",
    "ستمية=600", "ستميه=600", "ستمئة=600", "ستمائة=600",
    "سبعمية=700", "سبعميه=700", "سبعمئة=700", "سبعمائة=700",
    "تمنمية=800", "تمنميه=800", "ثمانمية=800", "ثمانمائة=800",
    "تسعمية=900", "تسعميه=900", "تسعمئة=900", "تسعمائة=900",
)

# scale -> the multiplier that scale word contributes on its own
_SCALES: dict[str, Decimal] = {
    **{match_key(word): Decimal(1000) for word in ("ألف", "الف", "آلاف", "الاف", "ألاف")},
    **{match_key(word): Decimal(2000) for word in ("ألفين", "الفين")},
    **{match_key(word): Decimal(1000000) for word in ("مليون", "مليونين", "ملايين")},
    **{match_key(word): Decimal(1000000000) for word in ("مليار", "مليارين", "مليارات")},
}
_SCALE_IS_VALUE = {match_key(w) for w in ("ألفين", "الفين", "مليونين", "مليارين")}

_FRACTIONS = _k("نص=0.5", "نصف=0.5", "ربع=0.25", "تلت=0.333333", "ثلث=0.333333")

_DIGITS_RE = re.compile(r"\d+(?:[.,]\d+)*")


@dataclass(frozen=True, slots=True)
class NumberMention:
    """A number found in a text, with the span it was written at."""

    value: Decimal
    start: int
    """Start offset in the normalised text."""

    end: int
    """End offset (exclusive) in the normalised text."""

    raw: str
    """The original substring that produced the number."""

    kind: str
    """``"digits"`` or ``"words"``."""


def parse_digits(text: str) -> Decimal | None:
    """Parse a run of digits with either separator convention.

    Handles ``1200``, ``1,200``, ``1,200.50``, ``1200.5`` and ``1.200,50``.
    Returns ``None`` when the string is not a number.
    """
    cleaned = text.strip()
    if not cleaned or not any(ch.isdigit() for ch in cleaned):
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        head, _, tail = cleaned.rpartition(",")
        cleaned = cleaned.replace(",", "") if len(tail) == 3 else cleaned.replace(",", ".")
    elif "." in cleaned:
        head, _, tail = cleaned.rpartition(".")
        if cleaned.count(".") > 1 or len(tail) == 3:
            cleaned = cleaned.replace(".", "")
    try:
        return Decimal(cleaned)
    except Exception:  # pragma: no cover - defensive
        return None


def parse_word_number(words: list[str], start: int = 0) -> tuple[Decimal, int]:
    """Parse a spelled-out number starting at ``words[start]``.

    Returns the value and how many words were consumed. A value of ``0`` with
    ``0`` consumed means the first word is not a number word.

    Handles Egyptian and MSA forms, the ``و`` connector ("ألف وميتين"), the
    plural scales ("تلات آلاف"), and the trailing fractions people use for
    money ("سبعة ونص").
    """
    total = Decimal(0)
    current = Decimal(0)
    used = 0
    index = start
    while index < len(words):
        word = words[index]
        candidates = [word]
        if word.startswith("و") and len(word) > 2:
            candidates.append(word[1:])
        matched: tuple[str, Decimal] | None = None
        for candidate in candidates:
            if candidate in _TEENS:
                matched = ("add", _TEENS[candidate])
            elif candidate in _TENS:
                matched = ("add", _TENS[candidate])
            elif candidate in _HUNDREDS:
                matched = ("add", _HUNDREDS[candidate])
            elif candidate in _UNITS:
                matched = ("add", _UNITS[candidate])
            elif candidate in _SCALES:
                matched = ("scale", _SCALES[candidate])
            elif candidate in _FRACTIONS:
                matched = ("fraction", _FRACTIONS[candidate])
            if matched:
                break
        if matched is None:
            break
        kind, value = matched
        if kind == "add":
            current += value
        elif kind == "fraction":
            current += value
        else:
            scale_key = next((c for c in candidates if c in _SCALES), word)
            if scale_key in _SCALE_IS_VALUE:
                total += value
            else:
                total += (current if current > 0 else Decimal(1)) * value
            current = Decimal(0)
        used += 1
        index += 1
    return (total + current, used)


def scan_numbers(norm: Normalized) -> list[NumberMention]:
    """Find every number in a normalised text, digits and words alike."""
    found: list[NumberMention] = []
    for match in _DIGITS_RE.finditer(norm.text):
        value = parse_digits(match.group(0))
        if value is None:
            continue
        found.append(
            NumberMention(
                value=value,
                start=match.start(),
                end=match.end(),
                raw=norm.raw[norm.span(match.start(), match.end())[0] : norm.span(match.start(), match.end())[1]],
                kind="digits",
            )
        )
    tokens = norm.tokens()
    index = 0
    while index < len(tokens):
        words = [token.text for token in tokens[index : index + 6]]
        value, used = parse_word_number(words, 0)
        if used > 0:
            start = tokens[index].start
            end = tokens[index + used - 1].end
            found.append(
                NumberMention(
                    value=value,
                    start=start,
                    end=end,
                    raw=norm.raw[norm.span(start, end)[0] : norm.span(start, end)[1]],
                    kind="words",
                )
            )
            index += used
        else:
            index += 1
    found.sort(key=lambda mention: mention.start)
    return found
