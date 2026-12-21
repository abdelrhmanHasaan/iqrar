"""The pipeline: the four stages, wired together, with the rules enforced here.

    read  ->  extract  ->  hold for approval  ->  commit

``submit`` runs the first two and hands back a :class:`~iqrar.records.PendingRecord`.
Nothing else in the library can move a record forward: ``approve`` and ``reject``
are the only doors out of pending, ``commit`` is the only door out of approved,
and it accepts nothing but an :class:`~iqrar.records.ApprovedRecord`.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .arabic import normalize
from .dates import scan_dates, scan_times
from .extract import Extraction, Extractor
from .ledger import Event, EventKind, Ledger, LedgerError, TransitionRefused, state_of
from .numbers import parse_digits, scan_numbers
from .readers import ReadResult, Reader, TextReader, TesseractReader
from .records import (
    _SEAL,
    ApprovedRecord,
    PendingRecord,
    Receipt,
    Record,
    RecordState,
    RejectedRecord,
    Source,
    build_record,
)
from .schema import Field, FieldType, Schema
from .values import Money, Value



class PipelineError(Exception):
    """Base class for pipeline failures."""


class AlreadyDecidedError(PipelineError):
    """Raised when the same input was already submitted and has been decided.

    The record is not resubmitted: the error carries the existing record's id and
    state, so a retrying caller can look at what happened instead of creating a
    second copy of it.
    """

    def __init__(self, record_id: str, state: RecordState) -> None:
        super().__init__(
            f"this input already produced record {record_id!r}, which is {state.value}; "
            "it was not submitted again"
        )
        self.record_id = record_id
        self.state = state


class IncompleteRecordError(PipelineError):
    """Raised when approval is attempted while a required field is empty."""

    def __init__(self, record_id: str, missing: Sequence[str]) -> None:
        super().__init__(
            f"record {record_id!r} cannot be approved: required field(s) {', '.join(missing)} are empty"
        )
        self.record_id = record_id
        self.missing = tuple(missing)


class AlreadyCommittedError(PipelineError):
    """Raised when an approval is committed a second time."""

    def __init__(self, record_id: str) -> None:
        super().__init__(f"record {record_id!r} has already been committed; a commit happens once")
        self.record_id = record_id


class TamperedRecordError(PipelineError):
    """Raised when the values about to be committed are not the values approved."""

    def __init__(self, record_id: str) -> None:
        super().__init__(
            f"record {record_id!r} does not match the payload the ledger recorded as approved"
        )
        self.record_id = record_id


class WrongStateError(PipelineError):
    """Raised when an operation is asked for on a record in the wrong state."""

    def __init__(self, record_id: str, state: RecordState, wanted: str) -> None:
        super().__init__(f"record {record_id!r} is {state.value} and cannot be {wanted}")
        self.record_id = record_id
        self.state = state


class Pipeline:
    """Read, extract, hold for approval, commit. One object, one schema.

    Args:
        schema: The fields to fill and their types.
        extractor: Anything satisfying :class:`~iqrar.extract.Extractor`. The
            shipped :class:`~iqrar.extract.RuleExtractor` needs no network.
        ledger: Where records and their state changes are stored. Use
            :class:`~iqrar.ledger.SqliteLedger` for anything durable.
        readers: How an input becomes text. Defaults to text pass-through plus
            local OCR for images.
        clock: Returns the current UTC time. Inject it in tests.
        id_factory: Returns a new record id. Inject it in tests.
        actor: Default name recorded when a caller does not say who is acting.

    Example:
        >>> pipeline = Pipeline(schema, RuleExtractor(), SqliteLedger("records.db"))
        >>> pending = pipeline.submit("دفعت ١٢٠٠ جنيه في سوق الخضار امبارح")
        >>> receipt = pipeline.commit(pipeline.approve(pending, by="owner"))
    """

    def __init__(
        self,
        schema: Schema,
        extractor: Extractor,
        ledger: Ledger,
        *,
        readers: Mapping[str, Reader] | None = None,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
        actor: str = "system",
    ) -> None:
        self.schema = schema
        self.extractor = extractor
        self.ledger = ledger
        self.actor = actor
        self._readers: dict[str, Reader] = {
            "text": TextReader(),
            "image": TesseractReader(),
        }
        if readers:
            self._readers.update(readers)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._id_factory = id_factory or (lambda: "rec_" + secrets.token_hex(8))

    # -- stage 1 + 2 -------------------------------------------------------- #

    def submit(self, source: str | bytes | Path, *, actor: str | None = None) -> PendingRecord[Any]:
        """Read an input, extract a record, and hold it for approval.

        Submitting the same input twice returns the same record: the second call
        is answered from the ledger with ``duplicate=True`` instead of creating a
        second record. If the first record has already been approved, rejected or
        committed, the call raises :class:`AlreadyDecidedError` rather than
        producing a second copy of a decided record.

        Args:
            source: Arabic text, image bytes, or a path to a ``.txt`` or image file.
            actor: Who submitted it, recorded in the ledger.

        Raises:
            AlreadyDecidedError: the same input already produced a decided record.
            OcrUnavailable: an image was submitted and no local OCR is available.
        """
        read = self._read(source)
        key = self._submission_key(read)
        existing = self.ledger.find(key)
        if existing is not None:
            return self._existing_pending(existing)

        extraction = self.extractor.extract(read.text, self.schema)
        now = self._clock()
        record: PendingRecord[Any] = PendingRecord(
            id=self._id_factory(),
            schema=self.schema,
            source=Source(
                kind=read.kind,
                digest=read.digest,
                text=read.text,
                preview=read.preview,
                media_type=read.media_type,
            ),
            values=extraction.values,
            evidence=extraction.evidence,
            confidence=extraction.confidence,
            missing=extraction.missing,
            notes=extraction.notes,
            amended=(),
            revision=1,
            created_at=now,
            extractor=self.extractor.name,
            _seal=_SEAL,
        )
        stored = self.ledger.create(
            record_id=record.id,
            submission_key=key,
            at=now,
            actor=actor or self.actor,
            snapshot=record.snapshot(),
        )
        if not stored:
            raced = self.ledger.find(key)
            if raced is None:  # pragma: no cover - the key vanished between two reads
                raise LedgerError("submission key disappeared while creating a record")
            return self._existing_pending(raced)
        return record

    def _existing_pending(self, record_id: str) -> PendingRecord[Any]:
        state = self.ledger.state(record_id)
        if state is None:  # pragma: no cover - defensive
            raise LedgerError(f"record {record_id!r} has a key but no events")
        if state is not RecordState.PENDING:
            raise AlreadyDecidedError(record_id, state)
        snapshot = self.ledger.current(record_id)
        if snapshot is None:  # pragma: no cover - defensive
            raise LedgerError(f"record {record_id!r} has no snapshot")
        return build_record(RecordState.PENDING, snapshot, duplicate=True)  # type: ignore[return-value]

    # -- stage 3 ------------------------------------------------------------ #

    def amend(
        self,
        record: PendingRecord[Any],
        field: str,
        value: Value | str | None,
        *,
        actor: str | None = None,
    ) -> PendingRecord[Any]:
        """Change one field of a pending record, before it is approved.

        This is the human half of extraction: the parser gets most fields right
        and a reviewer fixes the rest. Amendment is only possible while the
        record is pending, and an empty value clears the field.

        Args:
            record: The pending record to change.
            field: The field name to set.
            value: The new value, as a typed value or as the string a person typed.
            actor: Who changed it.

        Raises:
            WrongStateError: the record is not pending any more.
            KeyError: the schema has no such field.
            ValueError: the value cannot be read as the field's type.
        """
        self._require(record, PendingRecord, "amended")
        self._require_state(record.id, RecordState.PENDING, "amended")
        spec = self.schema.field(field)
        coerced = coerce_value(spec, value)
        values = dict(record.values)
        confidence = dict(record.confidence)
        if coerced is None:
            values.pop(field, None)
            confidence.pop(field, None)
        else:
            values[field] = coerced
            confidence[field] = 1.0
        amended = tuple(dict.fromkeys(record.amended + (field,)))
        now = self._clock()
        updated: PendingRecord[Any] = PendingRecord(
            id=record.id,
            schema=self.schema,
            source=record.source,
            values=values,
            evidence=record.evidence,
            confidence=confidence,
            missing=tuple(name for name in self.schema.required if name not in values),
            notes=record.notes,
            amended=amended,
            revision=record.revision + 1,
            created_at=record.created_at,
            extractor=record.extractor,
            _seal=_SEAL,
        )
        self.ledger.append(
            record_id=record.id,
            kind=EventKind.AMENDED,
            at=now,
            actor=actor or self.actor,
            snapshot=updated.snapshot(),
            detail={"field": field, "value": str(coerced) if coerced is not None else None},
        )
        return updated

    def approve(self, record: PendingRecord[Any], *, by: str) -> ApprovedRecord[Any]:
        """Approve a pending record, naming the person who did it.

        Approval freezes the record: the approved values are the ones a commit
        will write, and they cannot be amended afterwards because
        :class:`~iqrar.records.ApprovedRecord` has no amendment path.

        Args:
            record: The pending record to approve.
            by: The person or system approving it. Required, not defaulted.

        Raises:
            IncompleteRecordError: a required field is still empty.
            WrongStateError: the record is not pending any more.
        """
        self._require(record, PendingRecord, "approved")
        self._require_state(record.id, RecordState.PENDING, "approved")
        if record.missing:
            raise IncompleteRecordError(record.id, record.missing)
        now = self._clock()
        approved: ApprovedRecord[Any] = ApprovedRecord(
            id=record.id,
            schema=self.schema,
            source=record.source,
            values=record.values,
            evidence=record.evidence,
            confidence=record.confidence,
            missing=record.missing,
            notes=record.notes,
            amended=record.amended,
            revision=record.revision,
            created_at=record.created_at,
            extractor=record.extractor,
            approved_by=by,
            approved_at=now,
            approval_digest=record.digest,
            _seal=_SEAL,
        )
        self.ledger.append(
            record_id=record.id,
            kind=EventKind.APPROVED,
            at=now,
            actor=by,
            snapshot=approved.snapshot(),
            detail={"digest": approved.approval_digest, "revision": record.revision},
        )
        return approved

    def reject(self, record: PendingRecord[Any], *, by: str, reason: str = "") -> RejectedRecord[Any]:
        """Reject a pending record. Rejection is terminal.

        There is no method that takes a :class:`~iqrar.records.RejectedRecord` and
        returns anything else, which is what "cannot be resurrected" means here.

        Args:
            record: The pending record to reject.
            by: The person or system rejecting it.
            reason: Optional free-text reason, shown in the ledger.
        """
        self._require(record, PendingRecord, "rejected")
        self._require_state(record.id, RecordState.PENDING, "rejected")
        now = self._clock()
        rejected: RejectedRecord[Any] = RejectedRecord(
            id=record.id,
            schema=self.schema,
            source=record.source,
            values=record.values,
            evidence=record.evidence,
            confidence=record.confidence,
            missing=record.missing,
            notes=record.notes,
            amended=record.amended,
            revision=record.revision,
            created_at=record.created_at,
            extractor=record.extractor,
            rejected_by=by,
            rejected_at=now,
            reason=reason,
            _seal=_SEAL,
        )
        self.ledger.append(
            record_id=record.id,
            kind=EventKind.REJECTED,
            at=now,
            actor=by,
            snapshot=rejected.snapshot(),
            detail={"reason": reason},
        )
        return rejected

    # -- stage 4 ------------------------------------------------------------ #

    def commit(self, record: ApprovedRecord[Any], *, by: str | None = None) -> Receipt[Any]:
        """Write an approved record, once.

        The parameter is an :class:`~iqrar.records.ApprovedRecord` on purpose: a
        :class:`~iqrar.records.PendingRecord` is not one, so this call does not
        type-check, and the runtime check below stops it as well.

        Args:
            record: The approval to commit.
            by: Who is committing it. Defaults to the approver.

        Raises:
            TypeError: ``record`` is not an approved record.
            AlreadyCommittedError: this approval was already committed.
            TamperedRecordError: the values do not match what the ledger says was approved.
        """
        if not isinstance(record, ApprovedRecord):
            raise TypeError(
                "commit() takes an ApprovedRecord; a record must be approved by a person first "
                f"(got {type(record).__name__})"
            )
        if record.committed:
            raise AlreadyCommittedError(record.id)
        state = self.ledger.state(record.id)
        if state is None:
            raise WrongStateError(record.id, RecordState.PENDING, "committed")
        if state is not RecordState.APPROVED:
            if state is RecordState.COMMITTED:
                raise AlreadyCommittedError(record.id)
            raise WrongStateError(record.id, state, "committed")
        snapshot = self.ledger.current(record.id) or {}
        if snapshot.get("approval_digest") != record.digest:
            raise TamperedRecordError(record.id)

        now = self._clock()
        committed_by = by or record.approved_by
        final = record.snapshot()
        final["state"] = RecordState.COMMITTED.value
        final["committed"] = True
        try:
            event = self.ledger.append(
                record_id=record.id,
                kind=EventKind.COMMITTED,
                at=now,
                actor=committed_by,
                snapshot=final,
                detail={"digest": record.digest, "approval_digest": record.approval_digest},
            )
        except TransitionRefused as error:
            raise AlreadyCommittedError(record.id) from error
        record._mark_committed()
        return Receipt(
            id=record.id,
            schema_name=self.schema.name,
            values=dict(record.values),
            payload_digest=record.digest,
            approval_digest=record.approval_digest,
            approved_by=record.approved_by,
            committed_by=committed_by,
            committed_at=now,
            sequence=event.seq,
            source_kind=record.source.kind,
        )

    # -- reading back ------------------------------------------------------- #

    def get(self, record_id: str) -> Record[Any]:
        """Return a record in its current state, rebuilt from the ledger."""
        state = self.ledger.state(record_id)
        snapshot = self.ledger.current(record_id)
        if state is None or snapshot is None:
            raise KeyError(record_id)
        record = build_record(state, snapshot)
        if state is RecordState.COMMITTED and isinstance(record, ApprovedRecord):
            record._mark_committed()
        return record  # type: ignore[return-value]

    def receipt(self, record_id: str) -> Receipt[Any] | None:
        """Return the receipt for a committed record, or ``None``."""
        snapshot = self.ledger.current(record_id)
        if snapshot is None or snapshot.get("state") != RecordState.COMMITTED.value:
            return None
        events = [event for event in self.ledger.events(record_id) if event.kind is EventKind.COMMITTED]
        if not events:
            return None
        event = events[-1]
        return Receipt(
            id=record_id,
            schema_name=self.schema.name,
            values={name: _decode_value(value) for name, value in snapshot["values"].items()},
            payload_digest=str(snapshot.get("digest", "")),
            approval_digest=str(snapshot.get("approval_digest", "")),
            approved_by=str(snapshot.get("approved_by", "")),
            committed_by=event.actor,
            committed_at=event.at,
            sequence=event.seq,
            source_kind=str(snapshot.get("source", {}).get("kind", "text")),
        )

    def history(self, record_id: str) -> tuple[Event, ...]:
        """Return every state change for a record, oldest first."""
        return self.ledger.events(record_id)

    def records(self, limit: int = 50) -> tuple[Mapping[str, Any], ...]:
        """Return the newest records in their current state."""
        return self.ledger.recent(limit)

    # -- helpers ------------------------------------------------------------ #

    def _read(self, source: str | bytes | Path) -> ReadResult:
        if isinstance(source, bytes):
            return self._readers["image"].read(source)
        if isinstance(source, Path):
            if source.suffix.lower() in {".txt", ".md", ".text"}:
                return self._readers["text"].read(source)
            return self._readers["image"].read(source)
        return self._readers["text"].read(source)

    def _submission_key(self, read: ReadResult) -> str:
        material = f"{self.schema.fingerprint}|{self.extractor.name}|{read.kind}|{read.digest}"
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _require(self, record: object, kind: type, verb: str) -> None:
        if not isinstance(record, kind):
            raise TypeError(
                f"only a {kind.__name__} can be {verb}; got {type(record).__name__}"
            )

    def _require_state(self, record_id: str, expected: RecordState, verb: str) -> None:
        state = self.ledger.state(record_id)
        if state is None:
            raise WrongStateError(record_id, expected, verb)
        if state is not expected:
            raise WrongStateError(record_id, state, verb)


def _decode_value(data: Mapping[str, Any]) -> Value:
    from .values import decode

    return decode(data)


_CURRENCY_HINTS = {
    "جنيه": "EGP", "جنية": "EGP", "ج.م": "EGP", "egp": "EGP", "le": "EGP",
    "ريال": "SAR", "sar": "SAR", "درهم": "AED", "aed": "AED",
    "دولار": "USD", "usd": "USD", "$": "USD", "يورو": "EUR", "eur": "EUR",
}


def coerce_value(field: Field, value: Value | str | None) -> Value | None:
    """Turn a value a person typed into the field's type.

    ``None`` and the empty string clear the field. A string is parsed as the
    field's type, so the browser face can post plain strings and the pipeline
    still stores a real ``Money``, ``date`` or ``time``.

    Raises:
        ValueError: the string cannot be read as the field's type.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if field.type is FieldType.TEXT:
        return str(value).strip()
    if field.type is FieldType.MONEY:
        if isinstance(value, Money):
            return value
        norm = normalize(str(value))
        numbers = scan_numbers(norm)
        if not numbers:
            raise ValueError(f"{value!r} is not an amount")
        amount = numbers[0].value
        currency = None
        for token in norm.tokens():
            code = _CURRENCY_HINTS.get(token.text)
            if code:
                currency = code
                break
        return Money(Decimal(amount), currency or "EGP")
    if field.type is FieldType.DATE:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = str(value).strip()
        try:
            return date.fromisoformat(text)
        except ValueError:
            parsed_dates = scan_dates(normalize(text), date.today())
            if parsed_dates:
                return parsed_dates[0].value
            raise ValueError(f"{value!r} is not a date") from None
    if field.type is FieldType.TIME:
        if isinstance(value, time):
            return value
        text = str(value).strip()
        try:
            return time.fromisoformat(text)
        except ValueError:
            parsed_times = scan_times(normalize(text))
            if parsed_times:
                return parsed_times[0].value
            raise ValueError(f"{value!r} is not a time") from None
    if field.type is FieldType.INTEGER:
        if isinstance(value, bool):
            raise ValueError(f"{value!r} is not an integer")
        try:
            return int(Decimal(str(value).replace(",", "")))
        except (InvalidOperation, ValueError):
            raise ValueError(f"{value!r} is not an integer") from None
    if field.type is FieldType.DECIMAL:
        try:
            return Decimal(str(value).replace(",", ""))
        except InvalidOperation:
            raise ValueError(f"{value!r} is not a number") from None
    if field.type is FieldType.BOOLEAN:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"true", "1", "yes", "نعم", "أيوة", "ايوه", "تمام"}:
            return True
        if text in {"false", "0", "no", "لا", "مش"}:
            return False
        raise ValueError(f"{value!r} is not a yes/no answer")
    raise ValueError(f"unsupported field type {field.type!r}")
