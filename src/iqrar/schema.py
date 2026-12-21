"""The caller-supplied shape of a record.

A :class:`Schema` is the only thing the library needs to know about a domain.
It names the fields, the type each field holds, and (optionally) the Arabic
words that introduce a field in a sentence. Nothing in the library knows what a
"bookkeeping entry" or a "clinic booking" is; those live in ``examples/``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dataclass_field
from enum import Enum
from typing import Any, Iterable, Mapping

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


class FieldType(str, Enum):
    """The types a field can hold.

    The extractor's recognisers are chosen by type, so a caller gets the same
    behaviour for a new schema without writing any parsing code.
    """

    TEXT = "text"
    """Free text, captured from an anchor word: ``من سوق الخضار`` -> ``سوق الخضار``."""

    MONEY = "money"
    """An amount plus a currency: ``١٢٠٠ جنيه`` -> ``Money(1200, "EGP")``."""

    DATE = "date"
    """A calendar date: ``امبارح``, ``١٥ مارس``, ``2026-03-15``."""

    TIME = "time"
    """A clock time: ``٤ العصر`` -> ``16:00``, ``٧:٣٠`` -> ``07:30``."""

    PHONE = "phone"
    """A phone number, normalised to E.164 where the country is known."""

    INTEGER = "integer"
    """A whole number."""

    DECIMAL = "decimal"
    """A decimal number that is not money."""

    BOOLEAN = "boolean"
    """A yes/no answer, from words like ``أيوة`` or ``لا``."""


@dataclass(frozen=True, slots=True)
class Field:
    """One field of a record.

    ``hints`` are anchor words that introduce the field in a sentence, in the
    spelling a person would actually type. They are matched after Arabic
    normalisation, so ``بائع`` also matches ``البائع``.
    """

    name: str
    type: FieldType
    label: str = ""
    hints: tuple[str, ...] = dataclass_field(default_factory=tuple)
    required: bool = True

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise ValueError(
                f"field name {self.name!r} must be lower_snake_case starting with a letter"
            )
        if not isinstance(self.type, FieldType):
            object.__setattr__(self, "type", FieldType(self.type))
        object.__setattr__(self, "hints", tuple(self.hints))

    @property
    def display(self) -> str:
        """The human label for this field, falling back to the field name."""
        return self.label or self.name

    def to_json(self) -> dict[str, Any]:
        """Return a JSON-safe description of this field."""
        return {
            "name": self.name,
            "type": self.type.value,
            "label": self.display,
            "hints": list(self.hints),
            "required": self.required,
        }


@dataclass(frozen=True, slots=True)
class Schema:
    """A named set of fields, plus the defaults used when text does not say.

    ``default_currency`` is used for a :attr:`FieldType.MONEY` field whose text
    names no currency, and ``default_country`` sets the country code used to
    normalise a phone number written in local form (``0109...``).
    """

    name: str
    fields: tuple[Field, ...]
    version: int = 1
    title: str = ""
    default_currency: str = "EGP"
    default_country: str = "EG"

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("schema name must not be empty")
        fields = tuple(self.fields)
        object.__setattr__(self, "fields", fields)
        if not fields:
            raise ValueError(f"schema {self.name!r} must declare at least one field")
        seen: set[str] = set()
        for item in fields:
            if not isinstance(item, Field):
                raise TypeError(f"schema {self.name!r} fields must be Field instances")
            if item.name in seen:
                raise ValueError(f"schema {self.name!r} declares field {item.name!r} twice")
            seen.add(item.name)

    def field(self, name: str) -> Field:
        """Return the field called ``name``.

        Raises:
            KeyError: when no field has that name.
        """
        for item in self.fields:
            if item.name == name:
                return item
        raise KeyError(name)

    @property
    def required(self) -> tuple[str, ...]:
        """The names of the fields a record needs before it can be approved."""
        return tuple(item.name for item in self.fields if item.required)

    @property
    def display(self) -> str:
        """The human label for the schema, falling back to its name."""
        return self.title or self.name

    @property
    def fingerprint(self) -> str:
        """A stable string identifying this schema's shape and version.

        Part of the idempotency key: the same sentence extracted against a
        changed schema is a different submission, not a duplicate.
        """
        parts = [f"{self.name}@{self.version}"]
        for item in self.fields:
            parts.append(f"{item.name}:{item.type.value}:{int(item.required)}:{'|'.join(item.hints)}")
        return ";".join(parts)

    def to_json(self) -> dict[str, Any]:
        """Return a JSON-safe description of this schema."""
        return {
            "name": self.name,
            "title": self.display,
            "version": self.version,
            "default_currency": self.default_currency,
            "default_country": self.default_country,
            "fields": [item.to_json() for item in self.fields],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Schema":
        """Build a schema from :meth:`to_json` output."""
        return cls(
            name=str(data["name"]),
            fields=tuple(
                Field(
                    name=str(item["name"]),
                    type=FieldType(item["type"]),
                    label=str(item.get("label", "")),
                    hints=tuple(item.get("hints", ())),
                    required=bool(item.get("required", True)),
                )
                for item in data["fields"]
            ),
            version=int(data.get("version", 1)),
            title=str(data.get("title", "")),
            default_currency=str(data.get("default_currency", "EGP")),
            default_country=str(data.get("default_country", "EG")),
        )


def schema_of(fields: Iterable[Field], name: str = "record", **kwargs: Any) -> Schema:
    """Shorthand for building a schema from a list of fields."""
    return Schema(name=name, fields=tuple(fields), **kwargs)
