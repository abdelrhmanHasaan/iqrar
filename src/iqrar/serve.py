"""A tiny local server so the browser face in ``docs/`` can drive the library.

The library is pure Python, so the face cannot run the extractor itself. This
module is the smallest thing that closes that gap: ``python -m iqrar serve``
serves ``docs/index.html`` and eight JSON endpoints, all on 127.0.0.1, with no
dependencies beyond the standard library.

It is a demo, not a product: no authentication, no pagination, and a ledger in a
temporary directory unless you pass ``--db``. Do not put it on a public port.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import webbrowser
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import parse_qs, urlparse

from .examples import EXAMPLES, SAMPLES
from .extract import RuleExtractor
from .ledger import SqliteLedger
from .pipeline import Pipeline, PipelineError
from .readers import OcrUnavailable
from .records import ApprovedRecord, PendingRecord, RecordState, RejectedRecord
from .schema import Schema

_MEDIA = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def find_docs() -> Path:
    """Locate the ``docs/`` directory that holds the browser face.

    Looks at ``$IQRAR_DOCS``, then ``./docs``, then the repository this package
    was imported from.
    """
    candidates: list[Path] = []
    env = os.environ.get("IQRAR_DOCS")
    if env:
        candidates.append(Path(env))
    candidates.append(Path.cwd() / "docs")
    candidates.append(Path(__file__).resolve().parents[2] / "docs")
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    raise FileNotFoundError(
        "could not find docs/index.html: run `iqrar serve` from the repository root, "
        "or set IQRAR_DOCS to the docs directory"
    )


class Demo:
    """The demo's state: one pipeline per example schema, one shared ledger."""

    def __init__(self, db_path: str | Path, *, today: date | None = None) -> None:
        self.ledger = SqliteLedger(db_path)
        self.today = today
        self.pipelines: dict[str, Pipeline] = {}
        today_fn: Callable[[], date] | None = None
        if self.today is not None:
            fixed = self.today
            today_fn = lambda: fixed  # noqa: E731 - a closure over a fixed date
        for name, schema in EXAMPLES.items():
            self.pipelines[name] = Pipeline(schema, RuleExtractor(today=today_fn), self.ledger)

    def schema(self, name: str) -> Schema:
        if name not in self.pipelines:
            raise KeyError(f"unknown schema {name!r}")
        return self.pipelines[name].schema

    def pipeline(self, name: str) -> Pipeline:
        if name not in self.pipelines:
            raise KeyError(f"unknown schema {name!r}")
        return self.pipelines[name]

    def record(self, schema: str, record_id: str) -> dict[str, Any]:
        pipeline = self.pipeline(schema)
        record = pipeline.get(record_id)
        data = record.to_json()
        receipt = pipeline.receipt(record_id)
        data["receipt"] = receipt.to_json() if receipt else None
        data["history"] = [event.to_json() for event in pipeline.history(record_id)]
        return data


class Conflict(Exception):
    """A request the library refuses because of the record's state."""


def _json_error(message: str, kind: str, status: int) -> tuple[int, dict[str, Any]]:
    return status, {"error": {"type": kind, "message": message}}


def make_handler(demo: Demo, docs: Path) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to one demo instance and one docs directory."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "iqrar-demo/0.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
            if os.environ.get("IQRAR_VERBOSE"):
                super().log_message(format, *args)

        # -- plumbing --------------------------------------------------- #

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Mapping[str, Any]) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"), _MEDIA[".json"])

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError as error:
                raise ValueError(f"body is not JSON: {error}") from error
            if not isinstance(data, dict):
                raise ValueError("body must be a JSON object")
            return data

        # -- routing ---------------------------------------------------- #

        def do_GET(self) -> None:  # noqa: N802 - stdlib name
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/schemas":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "schemas": [
                            {**schema.to_json(), "sample": SAMPLES.get(name, "")}
                            for name, schema in EXAMPLES.items()
                        ]
                    },
                )
                return
            if path == "/api/records":
                query = parse_qs(parsed.query)
                schema_name = (query.get("schema") or [""])[0]
                limit = int((query.get("limit") or ["30"])[0])
                pipeline = demo.pipeline(schema_name)
                records = []
                for snapshot in pipeline.records(limit):
                    receipt = pipeline.receipt(str(snapshot.get("id")))
                    records.append(
                        {
                            "id": snapshot.get("id"),
                            "state": snapshot.get("state"),
                            "created_at": snapshot.get("created_at"),
                            "preview": (snapshot.get("source") or {}).get("preview", ""),
                            "digest": snapshot.get("digest"),
                            "receipt_sequence": receipt.sequence if receipt else None,
                        }
                    )
                self._send_json(HTTPStatus.OK, {"records": records})
                return
            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True, "schemas": list(EXAMPLES)})
                return
            self._serve_static(path)

        def do_POST(self) -> None:  # noqa: N802 - stdlib name
            try:
                data = self._body()
                status, payload = self._dispatch(urlparse(self.path).path, data)
            except OcrUnavailable as error:
                status, payload = _json_error(str(error), "OcrUnavailable", HTTPStatus.SERVICE_UNAVAILABLE)
            except PipelineError as error:
                status, payload = _json_error(str(error), type(error).__name__, HTTPStatus.CONFLICT)
            except Conflict as error:
                status, payload = _json_error(str(error), "Conflict", HTTPStatus.CONFLICT)
            except KeyError as error:
                status, payload = _json_error(f"not found: {error}", "NotFound", HTTPStatus.NOT_FOUND)
            except ValueError as error:
                status, payload = _json_error(str(error), "ValueError", HTTPStatus.BAD_REQUEST)
            except Exception as error:  # pragma: no cover - last resort for the demo
                status, payload = _json_error(f"{type(error).__name__}: {error}", "ServerError", HTTPStatus.INTERNAL_SERVER_ERROR)
            self._send_json(int(status), payload)

        def _dispatch(self, path: str, data: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            schema_name = str(data.get("schema", ""))
            if path == "/api/submit":
                pipeline = demo.pipeline(schema_name)
                source: str | bytes
                if data.get("image"):
                    source = _decode_data_url(str(data["image"]))
                else:
                    source = str(data.get("text", ""))
                if isinstance(source, str) and not source.strip():
                    return _json_error("nothing to read: paste a sentence or upload an image", "ValueError", HTTPStatus.BAD_REQUEST)
                record = pipeline.submit(source, actor=str(data.get("actor", "site")))
                payload: dict[str, Any] = {"record": record.to_json(), "schema": pipeline.schema.to_json()}
                if record.duplicate:
                    payload["note"] = "this exact input was already submitted, so the existing record came back"
                return HTTPStatus.OK, payload
            if path == "/api/amend":
                pipeline = demo.pipeline(schema_name)
                existing = pipeline.get(str(data["record_id"]))
                if not isinstance(existing, PendingRecord):
                    raise Conflict(f"record is {existing.state.value}; only a pending record can be amended")
                updated = pipeline.amend(existing, str(data["field"]), data.get("value"), actor=str(data.get("actor", "owner")))
                return HTTPStatus.OK, {"record": updated.to_json()}
            if path == "/api/approve":
                pipeline = demo.pipeline(schema_name)
                pending = pipeline.get(str(data["record_id"]))
                if not isinstance(pending, PendingRecord):
                    raise Conflict(f"record is {pending.state.value}; only a pending record can be approved")
                approved = pipeline.approve(pending, by=str(data.get("by", "owner")))
                return HTTPStatus.OK, {"record": approved.to_json()}
            if path == "/api/reject":
                pipeline = demo.pipeline(schema_name)
                waiting = pipeline.get(str(data["record_id"]))
                if not isinstance(waiting, PendingRecord):
                    raise Conflict(f"record is {waiting.state.value}; only a pending record can be rejected")
                rejected = pipeline.reject(waiting, by=str(data.get("by", "owner")), reason=str(data.get("reason", "")))
                return HTTPStatus.OK, {"record": rejected.to_json()}
            if path == "/api/commit":
                pipeline = demo.pipeline(schema_name)
                decided = pipeline.get(str(data["record_id"]))
                if not isinstance(decided, ApprovedRecord):
                    raise Conflict(f"record is {decided.state.value}; only an approved record can be committed")
                receipt = pipeline.commit(decided, by=str(data.get("by", "owner")))
                return HTTPStatus.OK, {"receipt": receipt.to_json(), "record": demo.record(schema_name, receipt.id)}
            if path == "/api/record":
                return HTTPStatus.OK, {"record": demo.record(schema_name, str(data["record_id"]))}
            return _json_error(f"no such endpoint {path}", "NotFound", HTTPStatus.NOT_FOUND)

        # -- static files ----------------------------------------------- #

        def _serve_static(self, path: str) -> None:
            relative = "index.html" if path in ("", "/") else path.lstrip("/")
            target = (docs / relative).resolve()
            if not str(target).startswith(str(docs.resolve())) or not target.is_file():
                self._send(HTTPStatus.NOT_FOUND, b"not found", _MEDIA[".html"])
                return
            media = _MEDIA.get(target.suffix.lower(), "application/octet-stream")
            self._send(HTTPStatus.OK, target.read_bytes(), media)

    return Handler


def _decode_data_url(value: str) -> bytes:
    if value.startswith("data:"):
        _, _, encoded = value.partition(",")
        return base64.b64decode(encoded)
    return base64.b64decode(value)


def serve(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    db: str | Path | None = None,
    open_browser: bool = False,
    today: date | None = None,
) -> None:
    """Run the demo server until interrupted.

    Args:
        host: Interface to bind. Keep it on 127.0.0.1.
        port: Port to listen on. ``0`` picks a free one.
        db: SQLite file for the demo ledger. Defaults to a fresh temporary file,
            so every run starts with an empty ledger.
        open_browser: Open the face in the default browser once the server is up.
        today: Fix "today" so relative dates are reproducible in a demo.
    """
    docs = find_docs()
    if db is None:
        db = Path(tempfile.mkdtemp(prefix="iqrar-demo-")) / "ledger.db"
    demo = Demo(db, today=today)
    server = ThreadingHTTPServer((host, port), make_handler(demo, docs))
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"iqrar demo on {url}")
    print(f"  face:   {docs}")
    print(f"  ledger: {db}")
    print("  press Ctrl+C to stop")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
        demo.ledger.close()
