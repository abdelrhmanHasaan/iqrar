"""The extractor protocol and the offline rule-based extractor that ships with it.

An extractor turns text into values for a schema's fields. The protocol is two
members wide so that a caller can plug in anything: a local model, a remote
model, or the deterministic parser in this module. What the library requires of
an implementation is that it is deterministic for a given text and schema (so
that idempotency means something) and that it reports where each value came
from, because a human is about to approve it.

:class:`RuleExtractor` is the shipped implementation. It is not a stub and it
does not return canned data: it normalises Arabic, reads numbers written as
words or digits, resolves dates and clock times, finds money with its currency,
normalises phone numbers, and captures anchored free text. It is deliberately
rule-based: no download, no API key, no model file, and the same sentence always
produces the same record.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dataclass_field
from datetime import date, datetime
from decimal import Decimal
from typing import Callable, Mapping, Protocol, Sequence, runtime_checkable

from .arabic import Normalized, match_key, normalize
from .dates import MONTHS, WEEKDAYS, DateMention, TimeMention, _NEXT, _PERIODS, _PREV, _RELATIVE_DAYS, scan_dates, scan_times
from .numbers import NumberMention, scan_numbers
from .schema import Field, FieldType, Schema
from .values import Money, Value


@dataclass(frozen=True, slots=True)
class Evidence:
    """Where in the source text one field's value came from."""

    field: str
    start: int
    """Offset of the first character of the evidence in the original text."""

    end: int
    """Offset just past the last character of the evidence in the original text."""

    text: str
    """The original substring, exactly as the person wrote it."""

    rule: str
    """The recogniser that produced the value, e.g. ``"money.currency"``."""

    def to_json(self) -> dict[str, object]:
        """Return a JSON-safe description of this evidence."""
        return {"field": self.field, "start": self.start, "end": self.end, "text": self.text, "rule": self.rule}


@dataclass(frozen=True, slots=True)
class Extraction:
    """The result of running an extractor: values, evidence, and what is missing."""

    values: Mapping[str, Value]
    evidence: tuple[Evidence, ...]
    confidence: Mapping[str, float]
    missing: tuple[str, ...]
    notes: tuple[str, ...] = dataclass_field(default_factory=tuple)

    def to_json(self) -> dict[str, object]:
        """Return a JSON-safe description of this extraction."""
        from .values import encode

        return {
            "values": {name: encode(value) for name, value in self.values.items()},
            "evidence": [item.to_json() for item in self.evidence],
            "confidence": dict(self.confidence),
            "missing": list(self.missing),
            "notes": list(self.notes),
        }


@runtime_checkable
class Extractor(Protocol):
    """The interface a caller implements to plug in their own extraction.

    Implementations must be deterministic: the same text and schema must produce
    the same values, because the pipeline deduplicates submissions by hashing
    the input and expects a re-run to be a no-op.
    """

    name: str
    """A stable identifier, recorded on every record. Change it when the rules change."""

    def extract(self, text: str, schema: Schema) -> Extraction:
        """Return values for ``schema``'s fields, with evidence, from ``text``."""
        ...


# --------------------------------------------------------------------------- #
# Currency and phone vocabularies
# --------------------------------------------------------------------------- #

_CURRENCY_WORDS: dict[str, str] = {
    **{match_key(word): "EGP" for word in ("جنيه", "جنية", "جنيه مصري", "ج.م", "egp", "le", "£e")},
    **{match_key(word): "SAR" for word in ("ريال", "ريال سعودي", "sar", "ر.س")},
    **{match_key(word): "AED" for word in ("درهم", "درهم اماراتي", "aed", "د.إ")},
    **{match_key(word): "KWD" for word in ("دينار", "kwd")},
    **{match_key(word): "USD" for word in ("دولار", "دولار امريكي", "usd", "$")},
    **{match_key(word): "EUR" for word in ("يورو", "eur", "€")},
}

#: Words that end a free-text capture. Without them, "من سوق الخضار امبارح"
#: would capture the date as part of the vendor name.
_STOP_WORDS: frozenset[str] = frozenset(
    match_key(word)
    for word in (
        "في", "على", "علي", "من", "عند", "الى", "إلى", "مع", "عن", "بـ", "ب",
        "الساعة", "الساعه", "يوم", "تاريخ", "رقم", "بسعر", "بمبلغ", "قيمة", "اجمالي",
        "النهارده", "النهاردة", "امبارح", "بكرة", "بكره", "غدا", "دلوقتي",
    )
) | frozenset(MONTHS) | frozenset(WEEKDAYS) | frozenset(_RELATIVE_DAYS) | frozenset(_PERIODS)

_YES = frozenset(match_key(word) for word in ("أيوة", "ايوه", "ايوة", "تمام", "موافق", "أكد", "اكد", "نعم", "صح", "ماشي"))
_NO = frozenset(match_key(word) for word in ("لا", "لأ", "مش", "رفض", "رفضت", "غلط", "مش موافق"))

_PHONE_RE = re.compile(r"(?<![\d/.-])(?:\+|00)?\d(?:[\d\s\-]{6,16})\d(?![\d/.-])")

_MAX_TEXT_WORDS = 3


@dataclass(frozen=True, slots=True)
class _Candidate:
    """One value the recognisers found, before it is assigned to a field."""

    kind: FieldType
    value: Value
    start: int
    end: int
    rule: str
    base: float
    field: str | None = None
    """Set for text candidates, which are captured for one field only."""


class RuleExtractor:
    """The shipped offline extractor: deterministic Arabic parsing, no model.

    Args:
        today: A callable returning the date to resolve relative expressions
            against. Defaults to :func:`datetime.date.today`. Inject it in tests
            so that "امبارح" means the same thing on every run.

    The extractor reports a confidence per field. Confidence is not a
    probability: it is the strength of the rule that fired, and its only job is
    to tell a reviewer which fields to look at first. A value at 0.55 is a bare
    number that might be an amount; a value at 0.95 is an amount with a currency
    word attached to it.
    """

    name = "iqrar.rules/1"

    def __init__(self, *, today: Callable[[], date] | None = None) -> None:
        self._today = today or date.today

    def extract(self, text: str, schema: Schema) -> Extraction:
        """Extract a record's values from ``text`` against ``schema``."""
        norm = normalize(text)
        today = self._today()
        candidates: list[_Candidate] = []
        notes: list[str] = []

        numbers = scan_numbers(norm)
        dates = scan_dates(norm, today)
        times = scan_times(norm)

        candidates.extend(self._money(norm, numbers, schema, dates, times))
        candidates.extend(self._dates(dates))
        candidates.extend(self._times(times))
        candidates.extend(self._phones(norm, dates, times))
        candidates.extend(self._numerics(numbers, schema))
        candidates.extend(self._booleans(norm))
        candidates.extend(self._texts(norm, schema))

        values, evidence, confidence = self._assign(schema, candidates, norm)

        extra = sum(1 for item in candidates if item.kind is FieldType.MONEY and item.base >= 0.9) - sum(
            1 for item in evidence if schema.field(item.field).type is FieldType.MONEY
        )
        if extra > 0:
            notes.append(f"{extra} further amount(s) in the text were not assigned to a field")
        missing = tuple(name for name in schema.required if name not in values)
        return Extraction(
            values=values,
            evidence=tuple(evidence),
            confidence=confidence,
            missing=missing,
            notes=tuple(notes),
        )

    # -- recognisers -------------------------------------------------------- #

    def _money(
        self,
        norm: Normalized,
        numbers: Sequence[NumberMention],
        schema: Schema,
        dates: Sequence[DateMention],
        times: Sequence[TimeMention],
    ) -> list[_Candidate]:
        tokens = norm.tokens()
        found: list[_Candidate] = []
        blocked = [(item.start, item.end) for item in list(dates) + list(times)]
        for mention in numbers:
            if any(start <= mention.start < end or start < mention.end <= end for start, end in blocked):
                continue
            if mention.kind == "digits" and len(mention.raw.replace(",", "").replace(".", "")) > 9:
                continue
            currency, span_end, rule, base = None, mention.end, "money.bare", 0.45
            for token in tokens:
                if token.start >= mention.end and token.start - mention.end <= 2:
                    code = _CURRENCY_WORDS.get(token.text.casefold())
                    if code:
                        currency, span_end, rule, base = code, token.end, "money.currency", 0.92
                    break
                if token.end <= mention.start and mention.start - token.end <= 2:
                    code = _CURRENCY_WORDS.get(token.text.casefold())
                    if code:
                        currency, rule, base = code, "money.currency-prefix", 0.9
            found.append(
                _Candidate(
                    kind=FieldType.MONEY,
                    value=Money(Decimal(mention.value), currency or schema.default_currency),
                    start=mention.start,
                    end=span_end,
                    rule=rule,
                    base=base,
                )
            )
        return found

    def _dates(self, dates: Sequence[DateMention]) -> list[_Candidate]:
        return [
            _Candidate(kind=FieldType.DATE, value=item.value, start=item.start, end=item.end, rule=f"date.{item.kind}", base=item.confidence)
            for item in dates
        ]

    def _times(self, times: Sequence[TimeMention]) -> list[_Candidate]:
        return [
            _Candidate(kind=FieldType.TIME, value=item.value, start=item.start, end=item.end, rule=f"time.{item.kind}", base=item.confidence)
            for item in times
        ]

    def _phones(self, norm: Normalized, dates: Sequence[DateMention], times: Sequence[TimeMention]) -> list[_Candidate]:
        blocked = [(item.start, item.end) for item in list(dates) + list(times)]
        found: list[_Candidate] = []
        for match in _PHONE_RE.finditer(norm.text):
            if any(start <= match.start() < end for start, end in blocked):
                continue
            digits = re.sub(r"[^\d+]", "", match.group(0))
            value = _to_e164(digits)
            if value is None:
                continue
            found.append(
                _Candidate(
                    kind=FieldType.PHONE,
                    value=value,
                    start=match.start(),
                    end=match.end(),
                    rule="phone.e164",
                    base=0.9 if digits.startswith(("+", "00", "0")) else 0.7,
                )
            )
        return found

    def _numerics(self, numbers: Sequence[NumberMention], schema: Schema) -> list[_Candidate]:
        wants_decimal = any(item.type is FieldType.DECIMAL for item in schema.fields)
        found: list[_Candidate] = []
        for mention in numbers:
            found.append(
                _Candidate(
                    kind=FieldType.INTEGER,
                    value=int(mention.value) if mention.value == mention.value.to_integral_value() else mention.value,
                    start=mention.start,
                    end=mention.end,
                    rule="number.integer",
                    base=0.5,
                )
            )
            if wants_decimal:
                found.append(
                    _Candidate(
                        kind=FieldType.DECIMAL,
                        value=Decimal(mention.value),
                        start=mention.start,
                        end=mention.end,
                        rule="number.decimal",
                        base=0.5,
                    )
                )
        return found

    def _booleans(self, norm: Normalized) -> list[_Candidate]:
        found: list[_Candidate] = []
        for token in norm.tokens():
            if token.text.casefold() in _YES:
                found.append(_Candidate(FieldType.BOOLEAN, True, token.start, token.end, "boolean.yes", 0.55))
            elif token.text.casefold() in _NO:
                found.append(_Candidate(FieldType.BOOLEAN, False, token.start, token.end, "boolean.no", 0.55))
        return found

    def _texts(self, norm: Normalized, schema: Schema) -> list[_Candidate]:
        found: list[_Candidate] = []
        tokens = norm.tokens()
        for field in schema.fields:
            if field.type is not FieldType.TEXT or not field.hints:
                continue
            for hint in field.hints:
                key = match_key(hint)
                for index, token in enumerate(tokens):
                    if not _hint_matches(token.text, key):
                        continue
                    captured = []
                    for follower in tokens[index + 1 : index + 1 + _MAX_TEXT_WORDS]:
                        word = follower.text.casefold()
                        if (
                            word in _STOP_WORDS
                            or word in _CURRENCY_WORDS
                            or word.isdigit()
                            or any(ch.isdigit() for ch in word)
                            or word in _YES
                            or word in _NO
                        ):
                            break
                        captured.append(follower)
                    if not captured:
                        continue
                    start = captured[0].start
                    end = captured[-1].end
                    value = norm.slice(start, end).strip(" .,:،؛-")
                    if not value:
                        continue
                    found.append(
                        _Candidate(
                            kind=FieldType.TEXT,
                            value=value,
                            start=start,
                            end=end,
                            rule=f"text.after:{match_key(hint)}",
                            base=0.62 + 0.2 * min(len(captured), 2) / 2,
                            field=field.name,
                        )
                    )
        return found

    # -- assignment --------------------------------------------------------- #

    def _assign(
        self, schema: Schema, candidates: Sequence[_Candidate], norm: Normalized
    ) -> tuple[dict[str, Value], list[Evidence], dict[str, float]]:
        hint_spans = {field.name: _hint_spans(norm, field.hints) for field in schema.fields}
        scored: list[tuple[float, Field, _Candidate]] = []
        for field in schema.fields:
            for candidate in candidates:
                if candidate.field is not None and candidate.field != field.name:
                    continue
                if candidate.field is None and candidate.kind is not field.type:
                    continue
                if candidate.field is not None and field.type is not FieldType.TEXT:
                    continue
                score = candidate.base + _hint_bonus(candidate, hint_spans[field.name])
                if score >= 0.5:
                    scored.append((min(score, 0.99), field, candidate))
        scored.sort(key=lambda item: (-item[0], item[2].start))

        values: dict[str, Value] = {}
        evidence: list[Evidence] = []
        confidence: dict[str, float] = {}
        used: set[int] = set()
        for score, field, candidate in scored:
            if field.name in values or id(candidate) in used:
                continue
            values[field.name] = candidate.value
            confidence[field.name] = round(score, 2)
            used.add(id(candidate))
            start, end = norm.span(candidate.start, candidate.end)
            evidence.append(
                Evidence(field=field.name, start=start, end=end, text=norm.raw[start:end], rule=candidate.rule)
            )
        ordered_values = {item.name: values[item.name] for item in schema.fields if item.name in values}
        ordered_evidence = sorted(evidence, key=lambda item: item.start)
        ordered_confidence = {item.name: confidence[item.name] for item in schema.fields if item.name in confidence}
        return ordered_values, ordered_evidence, ordered_confidence


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _hint_matches(token: str, key: str) -> bool:
    token = token.casefold()
    if token == key:
        return True
    if token.startswith("ال") and token[2:] == key:
        return True
    if token.startswith("ب") and token[1:] == key:
        return True
    if token.startswith("ل") and token[1:] == key:
        return True
    return False


def _hint_spans(norm: Normalized, hints: Sequence[str]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    keys = {match_key(hint) for hint in hints}
    tokens = norm.tokens()
    for index, token in enumerate(tokens):
        if any(_hint_matches(token.text, key) for key in keys):
            spans.append((token.start, token.end))
        if index + 1 < len(tokens):
            joined = match_key(token.text + " " + tokens[index + 1].text)
            if joined in keys:
                spans.append((token.start, tokens[index + 1].end))
    return spans


def _hint_bonus(candidate: _Candidate, spans: Sequence[tuple[int, int]]) -> float:
    if not spans:
        return 0.0
    for _, end in spans:
        distance = candidate.start - end
        if 0 <= distance <= 24:
            return 0.3
        if 0 <= distance <= 60:
            return 0.15
    return 0.05


def _to_e164(digits: str) -> str | None:
    """Normalise a phone number written in local or international form."""
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if not digits.startswith("+"):
        if len(digits) == 11 and digits.startswith("01"):
            digits = "+20" + digits[1:]
        elif len(digits) == 12 and digits.startswith("20"):
            digits = "+" + digits
        elif len(digits) == 10 and digits.startswith("1"):
            digits = "+20" + digits
        elif len(digits) >= 11:
            digits = "+" + digits
        else:
            return None
    if not 8 <= len(digits.lstrip("+")) <= 15:
        return None
    return digits
