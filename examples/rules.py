"""Every rule the library enforces, attempted and refused, in one run.

    python examples/rules.py

Nothing here is asserted by hand: each block tries the forbidden thing and prints
the exception the library raised instead.
"""

from __future__ import annotations

from iqrar import (
    AlreadyCommittedError,
    AlreadyDecidedError,
    IncompleteRecordError,
    MemoryLedger,
    Pipeline,
    RuleExtractor,
    WrongStateError,
)
from iqrar.examples import BOOKKEEPING, SAMPLES

MESSAGE = SAMPLES["bookkeeping_entry"]


def show(label: str, action) -> None:  # type: ignore[no-untyped-def]
    try:
        action()
        print(f"  {label}: NOT REFUSED (this would be a bug)")
    except Exception as error:  # noqa: BLE001 - the point is to print whatever comes out
        print(f"  {label}: {type(error).__name__}: {error}")


ledger = MemoryLedger()
pipeline = Pipeline(BOOKKEEPING, RuleExtractor(), ledger)
pending = pipeline.submit(MESSAGE)

print("1. a pending record cannot be committed")
show("commit(pending)", lambda: pipeline.commit(pending))

print("2. a record missing a required field cannot be approved")
incomplete = pipeline.submit("امبارح رحت السوق")
show("approve(incomplete)", lambda: pipeline.approve(incomplete, by="owner"))

print("3. an approval commits once")
approved = pipeline.approve(pending, by="owner")
pipeline.commit(approved)
show("commit(approved) again", lambda: pipeline.commit(approved))

print("4. a rejected record cannot come back")
second = pipeline.submit("دفعت ٣٠٠ جنيه في محل تاني امبارح")
rejected = pipeline.reject(second, by="owner", reason="مكرر")
show("approve(rejected)", lambda: pipeline.approve(rejected, by="owner"))
show("approve(stale pending)", lambda: pipeline.approve(second, by="owner"))

print("5. the same input twice is one record")
first = pipeline.submit("دفعت ٧٥٠ جنيه في محل الأدوات امبارح")
again = pipeline.submit("دفعت ٧٥٠ جنيه في محل الأدوات امبارح")
print(f"  resubmit while pending: same id? {first.id == again.id}, duplicate flag {again.duplicate}")
show("resubmit after commit", lambda: pipeline.submit(MESSAGE))

print("6. an approved record cannot be edited")
show("amend(approved)", lambda: pipeline.amend(approved, "amount", "1"))
print(f"\nledger holds {len(ledger)} records, and every state change is an event")
for event in pipeline.history(pending.id):
    print(f"  #{event.seq} {event.kind.value:<9} by {event.actor}")
