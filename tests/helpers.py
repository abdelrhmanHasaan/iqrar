"""Shared fixtures for the test suite."""

from __future__ import annotations

import itertools
from datetime import date, datetime, timezone
from typing import Callable, Iterator

from iqrar import MemoryLedger, Pipeline, RuleExtractor, Schema
from iqrar.extract import Extractor, Extraction
from iqrar.readers import ReadResult

TODAY = date(2026, 12, 21)
"""A fixed Monday. Every relative date in the tests is resolved against it."""


def today() -> date:
    """Return the fixed date the extractor resolves relative expressions against."""
    return TODAY


def clock() -> datetime:
    """Return a fixed, timezone-aware instant."""
    return datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)


_IDS = itertools.count(1)


def ids(prefix: str = "rec_test") -> Callable[[], str]:
    """Return an id factory that counts, so ids are readable and unique."""
    return lambda: f"{prefix}{next(_IDS):03d}"


def pipeline_for(schema: Schema, ledger: MemoryLedger | None = None, **kwargs: object) -> Pipeline:
    """Build a pipeline with a fixed clock, fixed ids and an in-memory ledger."""
    return Pipeline(
        schema,
        RuleExtractor(today=today),
        ledger if ledger is not None else MemoryLedger(),
        clock=clock,
        id_factory=ids(),
        **kwargs,  # type: ignore[arg-type]
    )


class StubReader:
    """A reader that returns fixed text, for testing the reader seam."""

    name = "stub/1"

    def __init__(self, text: str, digest: str = "digest") -> None:
        self.text = text
        self.digest = digest

    def read(self, source: object) -> ReadResult:
        return ReadResult(kind="image", text=self.text, digest=self.digest, media_type="image/png")


class StubExtractor:
    """An extractor that returns fixed values, for testing the extractor seam."""

    name = "stub-extractor/1"

    def __init__(self, values: dict[str, object] | None = None) -> None:
        self.values = values or {}

    def extract(self, text: str, schema: Schema) -> Extraction:
        from iqrar.extract import Evidence
        from iqrar.values import Value

        values = {k: v for k, v in self.values.items() if k in {f.name for f in schema.fields}}
        evidence = tuple(
            Evidence(field=name, start=0, end=min(len(text), 3), text=text[:3], rule="stub")
            for name in values
        )
        return Extraction(
            values=values,  # type: ignore[arg-type]
            evidence=evidence,
            confidence={name: 0.5 for name in values},
            missing=tuple(n for n in schema.required if n not in values),
        )
