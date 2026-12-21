"""Iqrar: turn an Arabic message or a photo into a structured record, then wait.

Iqrar is one pipeline with four named stages:

``read``
    Arabic text, a voice transcript, or an image, turned into text.
``extract``
    Text turned into a typed record against a schema the caller supplies.
``hold``
    The record waits for a person. Nothing can commit it yet.
``commit``
    An approved record is written, once.

The middle stage is the reason the library exists. A record that has not been
approved cannot reach ``commit``: that is enforced by the type of the argument,
not by a comment or a convention.

    >>> from iqrar import Field, FieldType, MemoryLedger, Pipeline, RuleExtractor, Schema
    >>> schema = Schema("entry", (Field("amount", FieldType.MONEY), Field("vendor", FieldType.TEXT, hints=("من",))))
    >>> pipeline = Pipeline(schema, RuleExtractor(), MemoryLedger())
    >>> pending = pipeline.submit("دفعت ١٢٠٠ جنيه من سوق الخضار")
    >>> receipt = pipeline.commit(pipeline.approve(pending, by="owner"))
    >>> str(receipt.values["amount"])
    '1,200.00 EGP'
"""

from __future__ import annotations

from .arabic import match_key, normalize
from .extract import Evidence, Extraction, Extractor, RuleExtractor
from .ledger import (
    Event,
    EventKind,
    Ledger,
    LedgerError,
    MemoryLedger,
    SqliteLedger,
    TransitionRefused,
)
from .pipeline import (
    AlreadyCommittedError,
    AlreadyDecidedError,
    IncompleteRecordError,
    Pipeline,
    PipelineError,
    TamperedRecordError,
    WrongStateError,
    coerce_value,
)
from .readers import OcrUnavailable, ReadResult, Reader, TesseractReader, TextReader
from .records import (
    ApprovedRecord,
    PendingRecord,
    Receipt,
    Record,
    RecordState,
    RejectedRecord,
    Source,
)
from .schema import Field, FieldType, Schema, schema_of
from .values import Money, Value, format_value

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # schema
    "Field",
    "FieldType",
    "Schema",
    "schema_of",
    # values
    "Money",
    "Value",
    "format_value",
    # extraction
    "Extractor",
    "Extraction",
    "Evidence",
    "RuleExtractor",
    # records
    "Record",
    "PendingRecord",
    "ApprovedRecord",
    "RejectedRecord",
    "Receipt",
    "RecordState",
    "Source",
    # storage
    "Ledger",
    "MemoryLedger",
    "SqliteLedger",
    "Event",
    "EventKind",
    "LedgerError",
    "TransitionRefused",
    # pipeline
    "Pipeline",
    "PipelineError",
    "AlreadyDecidedError",
    "AlreadyCommittedError",
    "IncompleteRecordError",
    "TamperedRecordError",
    "WrongStateError",
    "coerce_value",
    # reading
    "Reader",
    "ReadResult",
    "TextReader",
    "TesseractReader",
    "OcrUnavailable",
    # text helpers
    "normalize",
    "match_key",
]
