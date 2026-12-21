"""A photo of a receipt, read offline, then approved and committed.

    python examples/receipt.py

Needs the `tesseract` binary on PATH. The Arabic and English models ship inside
the package, so no extra data download is required.
"""

from __future__ import annotations

import sys
from pathlib import Path

from iqrar import MemoryLedger, Pipeline, RuleExtractor, TesseractReader
from iqrar.examples import RECEIPT_LINE
from iqrar.readers import OcrUnavailable
from iqrar.values import format_value

image = Path(__file__).resolve().parents[1] / "docs" / "sample-receipt.png"
reader = TesseractReader()
ok, reason = reader.available()
if not ok:
    sys.exit(f"OCR is not available here: {reason}")

pipeline = Pipeline(RECEIPT_LINE, RuleExtractor(), MemoryLedger(), readers={"image": reader})
try:
    pending = pipeline.submit(image, actor="phone")
except OcrUnavailable as error:
    sys.exit(str(error))

print("what the OCR read:")
for line in pending.source.text.splitlines():
    print("   ", line)
print("\nrecord")
for name in pending.values:
    print(f"  {name:<9} {format_value(pending.values[name])!s:<20} confidence {pending.confidence[name]:.2f}")
if pending.missing:
    print(f"  missing: {', '.join(pending.missing)}")

receipt = pipeline.commit(pipeline.approve(pending, by="owner"))
print(f"\ncommitted {receipt.id}: { {k: format_value(v) for k, v in receipt.values.items()} }")
