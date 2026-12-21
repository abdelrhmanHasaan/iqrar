"""A clinic booking that arrives as a WhatsApp message, and the reviewer fixing it.

    python examples/clinic.py

The extractor reads the phone number, the day and the time. It does not know who
"د. سارة" is to the patient, so the reviewer renames the field before approving.
"""

from __future__ import annotations

from iqrar import AlreadyDecidedError, Pipeline, RuleExtractor, SqliteLedger
from iqrar.examples import CLINIC_BOOKING
from iqrar.values import format_value

pipeline = Pipeline(CLINIC_BOOKING, RuleExtractor(), SqliteLedger("clinic-demo.db"))
message = "عايز أحجز مع د. سارة بكرة الساعة ٤ العصر، رقمي ٠١٠٩٣٤١١٦١١"

pending = pipeline.submit(message, actor="whatsapp")
print(f"record {pending.id}, revision {pending.revision}")
for name in pending.values:
    print(f"  {name:<9} {format_value(pending.values[name])!s:<24} confidence {pending.confidence[name]:.2f}")
if pending.missing:
    print(f"  missing: {', '.join(pending.missing)}")

# The same message arriving twice does not create a second booking.
again = pipeline.submit(message, actor="whatsapp")
print(f"\nresubmitted: same record? {again.id == pending.id}, duplicate flag {again.duplicate}")

# The reviewer decides the patient is "منى" and records the doctor separately.
fixed = pipeline.amend(pending, "patient", "منى عبد الله", actor="reception")
fixed = pipeline.amend(fixed, "doctor", "د. سارة", actor="reception")
approved = pipeline.approve(fixed, by="reception")
receipt = pipeline.commit(approved, by="reception")

print(f"\ncommitted {receipt.id} at sequence {receipt.sequence}")
print(f"  approved by {receipt.approved_by}, values { {k: format_value(v) for k, v in receipt.values.items()} }")

# After the commit, the same message is refused rather than duplicated.
try:
    pipeline.submit(message, actor="whatsapp")
except AlreadyDecidedError as error:
    print(f"  resubmitted after commit: refused, record is {error.state.value}")
pipeline.ledger.close()
