"""The type check itself: ``commit`` does not accept an unapproved record.

A runtime check proves the call fails. This module proves the *type checker*
rejects it before the program runs, which is the difference between "we check
for it" and "it cannot be expressed".
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SNIPPET = """
from iqrar import Field, FieldType, MemoryLedger, Pipeline, RuleExtractor, Schema

schema = Schema("t", (Field("amount", FieldType.MONEY),))
pipeline = Pipeline(schema, RuleExtractor(), MemoryLedger())
pending = pipeline.submit("دفعت ١٢٠٠ جنيه")
pipeline.commit(pending)
"""

GOOD_SNIPPET = """
from iqrar import Field, FieldType, MemoryLedger, Pipeline, RuleExtractor, Schema

schema = Schema("t", (Field("amount", FieldType.MONEY),))
pipeline = Pipeline(schema, RuleExtractor(), MemoryLedger())
pending = pipeline.submit("دفعت ١٢٠٠ جنيه")
approved = pipeline.approve(pending, by="owner")
pipeline.commit(approved)
"""


def mypy_available() -> bool:
    if shutil.which("mypy"):
        return True
    try:
        import mypy  # noqa: F401
    except ImportError:
        return False
    return True


def run_mypy(source: str) -> subprocess.CompletedProcess[str]:
    folder = tempfile.mkdtemp(prefix="iqrar-mypy-")
    path = Path(folder) / "snippet.py"
    path.write_text(source, encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--no-error-summary",
            "--follow-imports=silent",
            "--no-incremental",
            "--cache-dir",
            str(Path(folder) / "cache"),
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


@unittest.skipUnless(mypy_available(), "mypy is not installed")
class TypeTests(unittest.TestCase):
    def test_committing_a_pending_record_does_not_type_check(self) -> None:
        result = run_mypy(SNIPPET)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("ApprovedRecord", result.stdout)
        self.assertIn("commit", result.stdout)

    def test_committing_an_approved_record_type_checks(self) -> None:
        result = run_mypy(GOOD_SNIPPET)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class AnnotationTests(unittest.TestCase):
    def test_approve_returns_an_approved_record(self) -> None:
        import typing

        from iqrar import ApprovedRecord, Pipeline

        hints = typing.get_type_hints(Pipeline.approve)
        self.assertIs(typing.get_origin(hints["return"]) or hints["return"], ApprovedRecord)

    def test_commit_returns_a_receipt(self) -> None:
        import typing

        from iqrar import Pipeline, Receipt

        hints = typing.get_type_hints(Pipeline.commit)
        self.assertIs(typing.get_origin(hints["return"]) or hints["return"], Receipt)

    def test_reject_returns_a_rejected_record(self) -> None:
        import typing

        from iqrar import Pipeline, RejectedRecord

        hints = typing.get_type_hints(Pipeline.reject)
        self.assertIs(typing.get_origin(hints["return"]) or hints["return"], RejectedRecord)


if __name__ == "__main__":
    unittest.main()
