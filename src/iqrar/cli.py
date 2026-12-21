"""The command line: run the demo, or run the browser face.

    iqrar serve            # the browser face on http://127.0.0.1:8000
    iqrar demo "نص عربي"   # the four stages, printed in the terminal
    iqrar version
"""

from __future__ import annotations

import argparse
import sys
from datetime import date

from . import __version__
from .examples import BOOKKEEPING, EXAMPLES, SAMPLES
from .extract import RuleExtractor
from .ledger import MemoryLedger
from .pipeline import Pipeline, PipelineError
from .values import format_value


def _demo(text: str, schema_name: str) -> int:
    schema = EXAMPLES.get(schema_name, BOOKKEEPING)
    pipeline = Pipeline(schema, RuleExtractor(), MemoryLedger())
    print(f"schema   {schema.name} ({len(schema.fields)} fields)")
    print(f"input    {text}")
    pending = pipeline.submit(text, actor="cli")
    print(f"\n1-2 read + extract -> {pending.id} (revision {pending.revision})")
    for name in [field.name for field in schema.fields]:
        if name in pending.values:
            confidence = pending.confidence.get(name, 0.0)
            print(f"   {name:<10} {format_value(pending.values[name])!s:<28} confidence {confidence:.2f}")
        else:
            print(f"   {name:<10} {'-':<28} missing")
    if pending.notes:
        for note in pending.notes:
            print(f"   note: {note}")
    print("\n3 hold    a commit is impossible here: Pipeline.commit takes an ApprovedRecord")
    try:
        pipeline.commit(pending)  # type: ignore[arg-type]
    except TypeError as error:
        print(f"   refused: {error}")
    if pending.missing:
        print(f"\n   cannot approve yet, required fields empty: {', '.join(pending.missing)}")
        print("   (amend them first: pipeline.amend(record, 'field', 'value'))")
        return 1
    approved = pipeline.approve(pending, by="owner")
    print(f"   approved by {approved.approved_by}, payload digest {approved.approval_digest[:16]}…")
    receipt = pipeline.commit(approved)
    print(f"\n4 commit  sequence {receipt.sequence} at {receipt.committed_at.isoformat()}")
    print(f"   {receipt.payload_digest[:16]}… written once")
    try:
        pipeline.commit(approved)
    except PipelineError as error:
        print(f"   refused: {error}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``iqrar`` command."""
    parser = argparse.ArgumentParser(prog="iqrar", description="Read, extract, hold for approval, commit.")
    parser.add_argument("--version", action="version", version=f"iqrar {__version__}")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="run the browser face and its local endpoints")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--db", default=None, help="ledger file (default: a fresh temporary one)")
    serve.add_argument("--open", action="store_true", help="open the face in a browser")
    serve.add_argument("--today", default=None, help="fix today's date for the demo, as YYYY-MM-DD")

    demo = sub.add_parser("demo", help="run the four stages on one sentence and print them")
    demo.add_argument("text", nargs="?", default=SAMPLES["bookkeeping_entry"])
    demo.add_argument("--schema", default="bookkeeping_entry", choices=sorted(EXAMPLES))

    sub.add_parser("version", help="print the version")

    args = parser.parse_args(argv)
    if args.command == "serve":
        from .serve import serve as run_server

        run_server(
            host=args.host,
            port=args.port,
            db=args.db,
            open_browser=args.open,
            today=date.fromisoformat(args.today) if args.today else None,
        )
        return 0
    if args.command == "demo":
        return _demo(args.text, args.schema)
    if args.command == "version":
        print(f"iqrar {__version__}")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
