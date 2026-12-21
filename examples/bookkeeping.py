"""The five lines from the README, with the record printed.

    python examples/bookkeeping.py
"""

from __future__ import annotations

from iqrar import Field, FieldType, MemoryLedger, Pipeline, RuleExtractor, Schema
from iqrar.values import format_value

schema = Schema("entry", (Field("amount", FieldType.MONEY), Field("vendor", FieldType.TEXT, hints=("من", "في"))))
pipeline = Pipeline(schema, RuleExtractor(), MemoryLedger())
pending = pipeline.submit("دفعت ١٢٠٠ جنيه في سوق الخضار امبارح")
receipt = pipeline.commit(pipeline.approve(pending, by="owner"))

print("record ", receipt.id)
print("values ", {name: format_value(value) for name, value in receipt.values.items()})
print("digest ", receipt.payload_digest)
print("once   ", f"sequence {receipt.sequence}, committed by {receipt.committed_by}")
