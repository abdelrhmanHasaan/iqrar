"""The demo server: the endpoints the browser face calls, including their refusals."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from http.server import ThreadingHTTPServer
from pathlib import Path

from iqrar.serve import Demo, find_docs, make_handler


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.mkdtemp(prefix="iqrar-serve-")
        cls.demo = Demo(Path(cls.folder) / "ledger.db", today=date(2026, 12, 21))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.demo, find_docs()))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.demo.ledger.close()

    # -- helpers -------------------------------------------------------- #

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def get(self, path: str) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(self.url(path), timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def post(self, path: str, body: dict[str, object]) -> tuple[int, dict[str, object]]:
        request = urllib.request.Request(
            self.url(path),
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def submit(self, text: str, schema: str = "bookkeeping_entry") -> dict[str, object]:
        status, payload = self.post("/api/submit", {"schema": schema, "text": text})
        self.assertEqual(status, 200, payload)
        return payload

    # -- read endpoints ------------------------------------------------- #

    def test_health(self) -> None:
        status, body = self.get("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

    def test_schemas_include_samples(self) -> None:
        status, body = self.get("/api/schemas")
        self.assertEqual(status, 200)
        schemas = json.loads(body)["schemas"]
        self.assertEqual(len(schemas), 3)
        self.assertTrue(all(item["sample"] for item in schemas))
        self.assertTrue(all(item["fields"] for item in schemas))

    def test_the_face_is_served(self) -> None:
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("إقرار", body.decode("utf-8"))

    def test_a_missing_static_file_is_404(self) -> None:
        status, _ = self.get("/nope.html")
        self.assertEqual(status, 404)

    def test_path_traversal_is_refused(self) -> None:
        status, _ = self.get("/../README.md")
        self.assertEqual(status, 404)

    # -- the four stages ------------------------------------------------- #

    def test_submit_returns_a_pending_record(self) -> None:
        payload = self.submit("دفعت ١٢٠٠ جنيه في سوق الخضار امبارح")
        self.assertEqual(payload["record"]["state"], "pending")
        self.assertEqual(payload["record"]["values"]["amount"]["v"]["amount"], "1200")

    def test_submitting_twice_reports_the_duplicate(self) -> None:
        text = "دفعت ٣٢٠٠ جنيه من محل الأدوات امبارح"
        first = self.submit(text)
        second = self.submit(text)
        self.assertEqual(first["record"]["id"], second["record"]["id"])
        self.assertIn("note", second)

    def test_full_flow_reaches_a_receipt(self) -> None:
        record = self.submit("دفعت ٤٥٠٠ جنيه من محل البناء يوم ١٢ ديسمبر")["record"]
        status, amended = self.post("/api/amend", {"schema": "bookkeeping_entry", "record_id": record["id"], "field": "note", "value": "أسمنت"})
        self.assertEqual(status, 200)
        status, approved = self.post("/api/approve", {"schema": "bookkeeping_entry", "record_id": record["id"], "by": "owner"})
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["record"]["state"], "approved")
        status, committed = self.post("/api/commit", {"schema": "bookkeeping_entry", "record_id": record["id"], "by": "owner"})
        self.assertEqual(status, 200, committed)
        self.assertIn("receipt", committed)
        self.assertEqual(committed["record"]["state"], "committed")
        self.assertGreater(committed["receipt"]["sequence"], 0)

    def test_commit_refuses_a_pending_record(self) -> None:
        record = self.submit("دفعت ١٢٠٠ جنيه من محل تاني")["record"]
        status, payload = self.post("/api/commit", {"schema": "bookkeeping_entry", "record_id": record["id"]})
        self.assertEqual(status, 409)
        self.assertIn("pending", payload["error"]["message"])

    def test_commit_twice_is_refused(self) -> None:
        record = self.submit("دفعت ٩٩٩ جنيه من محل ثالث امبارح")["record"]
        self.post("/api/approve", {"schema": "bookkeeping_entry", "record_id": record["id"], "by": "owner"})
        first = self.post("/api/commit", {"schema": "bookkeeping_entry", "record_id": record["id"]})
        self.assertEqual(first[0], 200)
        second = self.post("/api/commit", {"schema": "bookkeeping_entry", "record_id": record["id"]})
        self.assertEqual(second[0], 409)
        self.assertIn("already been committed", second[1]["error"]["message"])

    def test_approve_refuses_an_incomplete_record(self) -> None:
        record = self.submit("امبارح رحت السوق")["record"]
        self.assertIn("amount", record["missing"])
        status, payload = self.post("/api/approve", {"schema": "bookkeeping_entry", "record_id": record["id"], "by": "owner"})
        self.assertEqual(status, 409)
        self.assertIn("amount", payload["error"]["message"])

    def test_reject_then_approve_is_refused(self) -> None:
        record = self.submit("دفعت ٧٧٧ جنيه من محل رابع امبارح")["record"]
        self.post("/api/reject", {"schema": "bookkeeping_entry", "record_id": record["id"], "by": "owner", "reason": "خطأ"})
        status, payload = self.post("/api/approve", {"schema": "bookkeeping_entry", "record_id": record["id"], "by": "owner"})
        self.assertEqual(status, 409)
        self.assertIn("rejected", payload["error"]["message"])

    def test_amend_with_an_unreadable_value_is_a_400(self) -> None:
        record = self.submit("دفعت ٨٨٨ جنيه من محل خامس امبارح")["record"]
        status, payload = self.post("/api/amend", {"schema": "bookkeeping_entry", "record_id": record["id"], "field": "amount", "value": "مش مبلغ"})
        self.assertEqual(status, 400)
        self.assertIn("not an amount", payload["error"]["message"])

    def test_unknown_schema_is_404(self) -> None:
        status, _ = self.post("/api/submit", {"schema": "nope", "text": "x"})
        self.assertEqual(status, 404)

    def test_empty_text_is_a_400(self) -> None:
        status, payload = self.post("/api/submit", {"schema": "bookkeeping_entry", "text": "   "})
        self.assertEqual(status, 400)
        self.assertIn("paste a sentence", payload["error"]["message"])

    def test_an_unreadable_image_reports_ocr_unavailable(self) -> None:
        status, payload = self.post("/api/submit", {"schema": "receipt_line", "image": "data:image/png;base64,aGVsbG8="})
        self.assertEqual(status, 503)
        self.assertEqual(payload["error"]["type"], "OcrUnavailable")

    def test_records_listing_reports_state(self) -> None:
        self.submit("دفعت ١٢١٢ جنيه من محل سادس امبارح")
        status, body = self.get("/api/records?schema=bookkeeping_entry&limit=5")
        self.assertEqual(status, 200)
        records = json.loads(body)["records"]
        self.assertTrue(records)
        self.assertIn("state", records[0])


if __name__ == "__main__":
    unittest.main()
