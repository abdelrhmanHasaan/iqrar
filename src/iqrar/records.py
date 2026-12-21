"""The record types, and the reason the approval step cannot be skipped.

There are four states a record can be in, and each one is a different Python
class rather than a flag on one class:

=====================  ==============================  =========================
state                  class                           can be passed to
=====================  ==============================  =========================
waiting for a person   :class:`PendingRecord`          ``Pipeline.amend``,
                                                       ``Pipeline.approve``,
                                                       ``Pipeline.reject``
approved               :class:`ApprovedRecord`         ``Pipeline.commit``
rejected               :class:`RejectedRecord`         nothing
committed              :class:`Receipt`                nothing
=====================  ==============================  =========================

The constructors are sealed with a module-private token, so the only way to
obtain an :class:`ApprovedRecord` is to call :meth:`iqrar.pipeline.Pipeline.approve`
on a pending one. That is what makes "a record that has not been approved cannot
be committed" a property of the type: ``Pipeline.commit`` is annotated
``ApprovedRecord``, so a type checker rejects the call, and it also checks
``isinstance`` at runtime, so a ``# type: ignore`` does not get past it either.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Any, Generic, Mapping, TypeVar

from .extract import Evidence
from .schema import Schema
from .values import Value, decode, encode

P = TypeVar("P")

_SEAL = object()
"""Module-private token. Only this module's helpers can construct a record."""


class RecordState(str, Enum):
    """The four states a record can be in."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    COMMITTED = "committed"


@dataclass(frozen=True, slots=True)
class Source:
    """What was read, before extraction.

    ``digest`` is the idempotency input: a SHA-256 of the normalised text, or of
    the image bytes for a photo. ``text`` is what the extractor actually saw,
    which for an image is the OCR output.
    """

    kind: str
    """``"text"`` or ``"image"``."""

    digest: str
    """Hex SHA-256 of the normalised text or the image bytes."""

    text: str
    """The text that was extracted from."""

    preview: str
    """A short single-line preview for listings."""

    media_type: str | None = None
    """MIME type of the original upload, when the source was an image."""

    def to_json(self) -> dict[str, Any]:
        """Return a JSON-safe description of this source."""
        return {
            "kind": self.kind,
            "digest": self.digest,
            "text": self.text,
            "preview": self.preview,
            "media_type": self.media_type,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Source":
        """Rebuild a source from :meth:`to_json` output."""
        return cls(
            kind=str(data["kind"]),
            digest=str(data["digest"]),
            text=str(data["text"]),
            preview=str(data.get("preview", "")),
            media_type=data.get("media_type"),
        )


def _canonical(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Record(Generic[P]):
    """The fields every record state shares: identity, values, evidence.

    Records are immutable. The only mutable piece in the whole library is the
    "already committed" latch on :class:`ApprovedRecord`, which exists so that a
    second commit of the same object fails in the same process, before the
    ledger is even asked.
    """

    __slots__ = (
        "id",
        "schema",
        "source",
        "values",
        "evidence",
        "confidence",
        "missing",
        "notes",
        "amended",
        "revision",
        "created_at",
        "extractor",
        "duplicate",
    )

    _state: RecordState = RecordState.PENDING

    @property
    def state(self) -> RecordState:
        """The record's state. A committed approval reports ``COMMITTED``."""
        return self._state

    def __init__(
        self,
        *,
        id: str,
        schema: Schema,
        source: Source,
        values: Mapping[str, Value],
        evidence: tuple[Evidence, ...],
        confidence: Mapping[str, float],
        missing: tuple[str, ...],
        notes: tuple[str, ...],
        amended: tuple[str, ...],
        revision: int,
        created_at: datetime,
        extractor: str,
        duplicate: bool = False,
        _seal: object | None = None,
    ) -> None:
        if _seal is not _SEAL:
            raise TypeError(
                f"{type(self).__name__} cannot be constructed directly: records are created by "
                "Pipeline.submit / approve / reject, which is what keeps an unapproved record "
                "out of the commit path"
            )
        self.id = id
        self.schema = schema
        self.source = source
        self.values: Mapping[str, Value] = MappingProxyType(dict(values))
        self.evidence = evidence
        self.confidence: Mapping[str, float] = MappingProxyType(dict(confidence))
        self.missing = missing
        self.notes = notes
        self.amended = amended
        self.revision = revision
        self.created_at = created_at
        self.extractor = extractor
        self.duplicate = duplicate

    # -- values ------------------------------------------------------------- #

    def __getitem__(self, field: str) -> Value:
        return self.values[field]

    @property
    def payload(self) -> dict[str, Any]:
        """The part of the record a commit actually persists: schema and values."""
        return {"schema": self.schema.fingerprint, "values": {k: encode(v) for k, v in self.values.items()}}

    @property
    def digest(self) -> str:
        """SHA-256 over the schema fingerprint and the values.

        An approval records this digest, and a commit re-checks it, so the thing
        that gets committed provably equals the thing a person approved.
        """
        return hashlib.sha256(_canonical(self.payload).encode("utf-8")).hexdigest()

    # -- serialisation ------------------------------------------------------ #

    def snapshot(self) -> dict[str, Any]:
        """Return the full record state as JSON-safe data, for the ledger."""
        data: dict[str, Any] = {
            "id": self.id,
            "state": self.state.value,
            "schema": self.schema.to_json(),
            "source": self.source.to_json(),
            "values": {name: encode(value) for name, value in self.values.items()},
            "evidence": [item.to_json() for item in self.evidence],
            "confidence": dict(self.confidence),
            "missing": list(self.missing),
            "notes": list(self.notes),
            "amended": list(self.amended),
            "revision": self.revision,
            "created_at": self.created_at.isoformat(),
            "extractor": self.extractor,
            "digest": self.digest,
        }
        data.update(self._extra())
        return data

    def _extra(self) -> dict[str, Any]:
        return {}

    def to_json(self) -> dict[str, Any]:
        """Return the record as the JSON the browser face and the ledger use."""
        data = self.snapshot()
        data["duplicate"] = self.duplicate
        return data

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{type(self).__name__} {self.id} {self.state.value} fields={sorted(self.values)}>"


class PendingRecord(Record[P]):
    """A record that has been extracted and is waiting for a person.

    It has no ``commit`` method and no way to become approved on its own: the
    only doors out of this state are :meth:`iqrar.pipeline.Pipeline.approve` and
    :meth:`iqrar.pipeline.Pipeline.reject`.
    """

    __slots__ = ()
    _state = RecordState.PENDING


class ApprovedRecord(Record[P]):
    """A record a named person approved, and the only type ``commit`` accepts."""

    __slots__ = ("approved_by", "approved_at", "approval_digest", "_committed")

    _state = RecordState.APPROVED

    @property
    def state(self) -> RecordState:
        """``APPROVED`` until the approval is committed, then ``COMMITTED``."""
        return RecordState.COMMITTED if self._committed else RecordState.APPROVED

    def __init__(
        self,
        *,
        approved_by: str,
        approved_at: datetime,
        approval_digest: str,
        committed: bool = False,
        _seal: object | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(_seal=_seal, **kwargs)
        self.approved_by = approved_by
        self.approved_at = approved_at
        self.approval_digest = approval_digest
        self._committed = committed

    @property
    def committed(self) -> bool:
        """Whether this approval has already been committed."""
        return self._committed

    def _mark_committed(self) -> None:
        self._committed = True

    def _extra(self) -> dict[str, Any]:
        return {
            "approved_by": self.approved_by,
            "approved_at": self.approved_at.isoformat(),
            "approval_digest": self.approval_digest,
            "committed": self._committed,
        }


class RejectedRecord(Record[P]):
    """A record a person rejected. Rejection is terminal: there is no way back."""

    __slots__ = ("rejected_by", "rejected_at", "reason")

    _state = RecordState.REJECTED

    def __init__(
        self,
        *,
        rejected_by: str,
        rejected_at: datetime,
        reason: str = "",
        _seal: object | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(_seal=_seal, **kwargs)
        self.rejected_by = rejected_by
        self.rejected_at = rejected_at
        self.reason = reason

    def _extra(self) -> dict[str, Any]:
        return {"rejected_by": self.rejected_by, "rejected_at": self.rejected_at.isoformat(), "reason": self.reason}


@dataclass(frozen=True, slots=True)
class Receipt(Generic[P]):
    """What a commit returns: proof that an approved record was written once.

    A receipt is the end of the line. It carries the digest of the approved
    payload, so anyone holding it can check that the committed values are the
    values that were approved, and it carries the ledger sequence number of the
    commit event, which is the position in the append-only log.
    """

    id: str
    schema_name: str
    values: Mapping[str, Value]
    payload_digest: str
    approval_digest: str
    approved_by: str
    committed_by: str
    committed_at: datetime
    sequence: int
    source_kind: str

    def to_json(self) -> dict[str, Any]:
        """Return the receipt as JSON for the browser face."""
        return {
            "id": self.id,
            "state": RecordState.COMMITTED.value,
            "schema_name": self.schema_name,
            "values": {name: encode(value) for name, value in self.values.items()},
            "payload_digest": self.payload_digest,
            "approval_digest": self.approval_digest,
            "approved_by": self.approved_by,
            "committed_by": self.committed_by,
            "committed_at": self.committed_at.isoformat(),
            "sequence": self.sequence,
            "source_kind": self.source_kind,
        }


def build_record(state: RecordState, data: Mapping[str, Any], *, duplicate: bool = False) -> Record[Any]:
    """Rebuild a record from :meth:`Record.snapshot` output.

    Used by the pipeline to hand back a record the ledger already holds, so a
    retried submission returns the same record rather than a copy of it.
    """
    common: dict[str, Any] = {
        "id": str(data["id"]),
        "schema": Schema.from_json(data["schema"]),
        "source": Source.from_json(data["source"]),
        "values": {name: decode(value) for name, value in data["values"].items()},
        "evidence": tuple(
            Evidence(
                field=str(item["field"]),
                start=int(item["start"]),
                end=int(item["end"]),
                text=str(item["text"]),
                rule=str(item["rule"]),
            )
            for item in data.get("evidence", ())
        ),
        "confidence": {name: float(value) for name, value in data.get("confidence", {}).items()},
        "missing": tuple(data.get("missing", ())),
        "notes": tuple(data.get("notes", ())),
        "amended": tuple(data.get("amended", ())),
        "revision": int(data.get("revision", 1)),
        "created_at": datetime.fromisoformat(data["created_at"]),
        "extractor": str(data.get("extractor", "")),
        "duplicate": duplicate,
    }
    if state in (RecordState.APPROVED, RecordState.COMMITTED):
        return ApprovedRecord(
            approved_by=str(data["approved_by"]),
            approved_at=datetime.fromisoformat(data["approved_at"]),
            approval_digest=str(data.get("approval_digest", "")),
            committed=state is RecordState.COMMITTED,
            _seal=_SEAL,
            **common,
        )
    if state is RecordState.REJECTED:
        return RejectedRecord(
            rejected_by=str(data["rejected_by"]),
            rejected_at=datetime.fromisoformat(data["rejected_at"]),
            reason=str(data.get("reason", "")),
            _seal=_SEAL,
            **common,
        )
    return PendingRecord(_seal=_SEAL, **common)
