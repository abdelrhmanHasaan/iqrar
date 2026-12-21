"""Typed values a record field can hold, plus their JSON round-trip.

Every value a field can hold is one of the types in :data:`Value`. Keeping the
set small is deliberate: a record that a human approves should be readable at a
glance, and a value that needs a paragraph to explain itself is a value that
belongs in the source text, not in a field.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal
from typing import Any, Mapping, Union


@dataclass(frozen=True, slots=True)
class Money:
    """An amount of money in a named currency.

    ``amount`` is a :class:`~decimal.Decimal` so that 0.1 + 0.2 stays 0.3 and so
    that a total approved by a human is the same number that gets committed.
    ``currency`` is an ISO 4217 code; the extractor defaults it to the schema's
    ``default_currency`` when the text does not name one.
    """

    amount: Decimal
    currency: str = "EGP"

    def __str__(self) -> str:
        return f"{self.amount:,.2f} {self.currency}"

    def to_json(self) -> dict[str, str]:
        """Return a JSON-safe dict for this amount."""
        return {"amount": str(self.amount), "currency": self.currency}

    @classmethod
    def from_json(cls, data: Mapping[str, str]) -> "Money":
        """Rebuild an amount from :meth:`to_json` output."""
        return cls(Decimal(str(data["amount"])), str(data["currency"]))


#: The complete set of types a field value may take.
Value = Union[str, Money, date, time, int, Decimal, bool]

_TAGS: dict[type, str] = {
    str: "text",
    Money: "money",
    date: "date",
    time: "time",
    int: "integer",
    Decimal: "decimal",
    bool: "boolean",
}


def encode(value: Value) -> dict[str, Any]:
    """Encode a field value as a JSON-safe tagged dict."""
    if isinstance(value, Money):
        return {"t": "money", "v": value.to_json()}
    if isinstance(value, bool):
        return {"t": "boolean", "v": value}
    if isinstance(value, date) and not isinstance(value, time):
        return {"t": "date", "v": value.isoformat()}
    if isinstance(value, time):
        return {"t": "time", "v": value.isoformat()}
    if isinstance(value, int):
        return {"t": "integer", "v": value}
    if isinstance(value, Decimal):
        return {"t": "decimal", "v": str(value)}
    if isinstance(value, str):
        return {"t": "text", "v": value}
    raise TypeError(f"cannot encode value of type {type(value).__name__}")


def decode(data: Mapping[str, Any]) -> Value:
    """Rebuild a field value from :func:`encode` output."""
    tag = data["t"]
    raw = data["v"]
    if tag == "money":
        return Money.from_json(raw)
    if tag == "boolean":
        return bool(raw)
    if tag == "date":
        return date.fromisoformat(raw)
    if tag == "time":
        return time.fromisoformat(raw)
    if tag == "integer":
        return int(raw)
    if tag == "decimal":
        return Decimal(str(raw))
    if tag == "text":
        return str(raw)
    raise ValueError(f"unknown value tag {tag!r}")


def format_value(value: Value) -> str:
    """Format a value for display in a terminal or a log line."""
    if isinstance(value, Money):
        return str(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, date) and not isinstance(value, time):
        return value.isoformat()
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)
