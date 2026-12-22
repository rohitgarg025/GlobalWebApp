"""Contract extractor API against a throwaway database, with Claude replaced by a fake client and the private
AI by a fake engine: upload a document, the run finishes, quotes are checked, the Excel file downloads,
and each user sees only their own runs.

Run: python -m unittest discover -s tests
"""
import json
import shutil
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db import database
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.contracts import jobs, rag_engine
from app.services.contracts.config import settings
from app.services.contracts.fields import FIELDS
from app.services.contracts.text import verify_quote_on_page
from app.services.modules import MODULE_CONTRACT_EXTRACTOR

CLAUSE = "The Contractor shall complete the entire work within 18 months from the date of this order."
LD = "Liquidated damages at 0.5% of the contract value per week of delay, limited to 5% of the contract value."


def answer(fields):
    rows = {f["name"]: {"field_name": f["name"], "value": "Not found", "exact_quote": None, "source_page": None,
                        "status": "Not found", "confidence": "Low"} for f in FIELDS}
    rows.update(fields)
    return {"fields": list(rows.values())}


CLAUDE_ANSWER = answer({
    "completion_period": {"field_name": "completion_period", "value": "18 months from the date of the order",
                          "exact_quote": "complete the entire work within 18 months from the date of this order",
                          "source_page": 1, "status": "Stated", "confidence": "High"},
    "liquidated_damages": {"field_name": "liquidated_damages", "value": "0.5% per week, max 10%",
                           "exact_quote": "0.5% per week, capped at 10%",      # not in the document
                           "source_page": 1, "status": "Stated", "confidence": "High"},
})


class FakeClaude:
    def __init__(self):
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create),
                                    files=SimpleNamespace(upload=None, delete=lambda *a, **k: None))

    def _create(self, **kw):
        self.calls.append(kw)
        assert "tool_choice" not in kw and kw["output_config"]["format"]["type"] == "json_schema"
        answer = {"fields": [{**f, "exact_quote": f["exact_quote"] or "", "source_page": f["source_page"] or 0}
                             for f in CLAUDE_ANSWER["fields"]]}
        block = SimpleNamespace(type="text", text=json.dumps(answer))
        return SimpleNamespace(content=[block], stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


def fake_rag(path, progress):
    progress("reading", 0.5)
    fields = [{"field_name": "completion_period", "label": "Time of Completion & Grace Period",
               "value": "18 months", "exact_quote": "within 18 months", "source_page": 1, "status": "Stated",
               "quote_verified": True, "needs_review": False, "review_reasons": []},
              {"field_name": "liquidated_damages", "label": "Liquidated Damages / Delay Penalty",
               "value": "0.5% per week, max 5%", "exact_quote": LD, "source_page": 1, "status": "Stated",
               "quote_verified": True, "needs_review": False, "review_reasons": []}]
    return {"engine": "rag", "model": rag_engine.MODEL_NOTE, "pages": 1, "fields": fields, "timings": {"total_s": 1}}


class ContractsApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        engine = create_engine(f"sqlite:///{cls.tmp}/test.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        with cls.Session() as s:
            s.add(AuthRole(id=1, name="engineer", modules="[]"))
            s.add(AuthUser(id=1, email="eng@example.com", display_name="Engineer E", role_id=1))
            s.commit()
        cls.user = AuthUser(id=1, email="eng@example.com", display_name="Engineer E", role_id=1)

        d = Document()
        d.add_paragraph("WORK ORDER")
        d.add_paragraph(CLAUSE)
        d.add_paragraph(LD)
        buf = BytesIO()
        d.save(buf)
        cls.docx = buf.getvalue()

        cls.no_s3 = mock.patch.dict("os.environ", {"S3_BUCKET": ""})     # local disk, whatever the shell has set
        cls.no_s3.start()
        cls.saved = (database.SessionLocal, jobs.EAGER, jobs.claude_client, dict(jobs.run_engine), settings.data_dir)
        database.SessionLocal = cls.Session
        jobs.EAGER = True
        settings.data_dir = cls.tmp / "data"
        app.dependency_overrides[get_db] = db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        (database.SessionLocal, jobs.EAGER, jobs.claude_client, run_engine, settings.data_dir) = cls.saved
        jobs.run_engine.update(run_engine)
        cls.no_s3.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        app.dependency_overrides[get_current_user] = lambda: self.user
        app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_CONTRACT_EXTRACTOR]
        self.fake = FakeClaude()
        jobs.claude_client = self.fake
        jobs.run_engine["rag"] = fake_rag
        self.rag_up = mock.patch.object(rag_engine, "available", return_value=True)
        self.rag_up.start()

    def tearDown(self):
        self.rag_up.stop()

    def start(self, engine="claude", name="Work order.docx", data=None):
        return self.client.post("/api/contracts/jobs",
                                files={"file": (name, self.docx if data is None else data, "application/octet-stream")},
                                data={"engine": engine})

    def test_claude_run_checks_quotes_and_downloads(self):
        r = self.start()
        self.assertEqual(r.status_code, 201, r.text)
        job = self.client.get(f"/api/contracts/jobs/{r.json()['id']}").json()
        self.assertEqual(job["status"], "done", job.get("error"))
        res = json.loads((settings.data_dir / "jobs" / job["id"] / "result.json").read_text(encoding="utf-8"))
        by = {f["field_name"]: f for f in res["fields"]}
        self.assertEqual(len(res["fields"]), len(FIELDS))
        self.assertTrue(by["completion_period"]["quote_verified"])
        self.assertFalse(by["liquidated_damages"]["quote_verified"])     # quote is not in the document
        self.assertTrue(by["liquidated_damages"]["needs_review"])
        self.assertEqual(by["document_reference"]["status"], "Not found")
        self.assertIn("=== Page 1 ===", self.fake.calls[0]["messages"][0]["content"][0]["text"])

        self.assertEqual(job["summary"]["verified"], 1)
        self.assertEqual(job["summary"]["check"], 1)
        self.assertEqual(job["summary"]["not_found"], len(FIELDS) - 2)

        x = self.client.get(job["excel"])
        self.assertEqual(x.status_code, 200)
        self.assertIn("Work order - extracted fields.xlsx", x.headers["content-disposition"])
        ws = load_workbook(BytesIO(x.content))["Extracted fields"]
        statuses = {row[0]: row[2] for row in ws.iter_rows(min_row=2, values_only=True)}
        self.assertEqual(statuses["Time of Completion & Grace Period"], "Verified")
        self.assertEqual(statuses["Liquidated Damages / Delay Penalty"], "Please check")

        listed = self.client.get("/api/contracts/jobs").json()
        self.assertIn(job["id"], [j["id"] for j in listed])

        self.assertEqual(self.client.delete(f"/api/contracts/jobs/{job['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/contracts/jobs/{job['id']}").status_code, 404)
        self.assertFalse((settings.data_dir / "jobs" / job["id"]).exists())

    def test_digital_pdf(self):
        import pymupdf
        doc = pymupdf.open()
        doc.new_page().insert_textbox(pymupdf.Rect(50, 50, 550, 400), CLAUSE + "\n" + LD, fontsize=11)
        r = self.start(name="order.pdf", data=doc.tobytes())
        job = self.client.get(f"/api/contracts/jobs/{r.json()['id']}").json()
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(self.fake.calls[0]["messages"][0]["content"][0]["type"], "document")
        self.assertEqual(job["summary"]["verified"], 1)

    def test_big_scan_is_shrunk_and_sent_inline(self):
        import pymupdf
        from app.services.contracts import claude_engine
        import os
        doc = pymupdf.open()      # a "scan": one page holding a 2000x2000 photo that does not compress (12 MB)
        noise = pymupdf.Pixmap(pymupdf.csRGB, 2000, 2000, os.urandom(2000 * 2000 * 3), False)
        doc.new_page().insert_image(pymupdf.Rect(0, 0, 595, 842), pixmap=noise)
        with mock.patch.object(settings, "inline_limit_mb", 5):
            data = doc.tobytes()
            uploaded = []
            block, uses_files = claude_engine._pdf_block(self.fake, data, uploaded)
        self.assertFalse(uses_files)
        self.assertEqual(block["source"]["type"], "base64")
        self.assertEqual(uploaded, [])

    def test_private_ai(self):
        job = self.client.get(f"/api/contracts/jobs/{self.start(engine='rag').json()['id']}").json()
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["summary"]["verified"], 2)
        self.assertEqual(self.client.get(job["excel"]).status_code, 200)

    def test_failure_is_reported(self):
        def broken(path, progress):
            raise RuntimeError("GPU server unreachable")
        jobs.run_engine["rag"] = broken
        job = self.client.get(f"/api/contracts/jobs/{self.start(engine='rag').json()['id']}").json()
        self.assertEqual(job["status"], "failed")
        self.assertIn("GPU server unreachable", job["error"])
        self.assertIsNone(job["excel"])
        self.assertEqual(self.client.get(f"/api/contracts/jobs/{job['id']}/excel").status_code, 409)

    def test_mark_tender_or_potential_project(self):
        a = self.start().json()["id"]
        b = self.start().json()["id"]
        self.assertIsNone(self.client.get(f"/api/contracts/jobs/{a}").json()["category"])
        r = self.client.patch(f"/api/contracts/jobs/{a}", json={"category": "tender"})
        self.assertEqual(r.json()["category"], "tender")
        self.client.patch(f"/api/contracts/jobs/{b}", json={"category": "potential_project"})
        tenders = [j["id"] for j in self.client.get("/api/contracts/jobs?category=tender").json()]
        projects = [j["id"] for j in self.client.get("/api/contracts/jobs?category=potential_project").json()]
        self.assertIn(a, tenders)
        self.assertNotIn(b, tenders)
        self.assertIn(b, projects)
        self.assertEqual(self.client.patch(f"/api/contracts/jobs/{a}", json={"category": "lead"}).status_code, 422)
        self.assertEqual(self.client.get("/api/contracts/jobs?category=lead").status_code, 422)
        self.assertIsNone(self.client.patch(f"/api/contracts/jobs/{a}", json={"category": None}).json()["category"])

    def test_runs_are_private(self):
        jid = self.start().json()["id"]
        other = AuthUser(id=2, email="other@example.com", display_name="Other", role_id=1)
        app.dependency_overrides[get_current_user] = lambda: other
        self.assertEqual(self.client.get(f"/api/contracts/jobs/{jid}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/contracts/jobs/{jid}/excel").status_code, 404)
        self.assertNotIn(jid, [j["id"] for j in self.client.get("/api/contracts/jobs").json()])
        self.assertEqual(self.client.patch(f"/api/contracts/jobs/{jid}", json={"category": "tender"}).status_code, 404)

    def test_engines_and_bad_input(self):
        e = self.client.get("/api/contracts/engines").json()
        self.assertTrue(e["claude"]["available"] and e["rag"]["available"])
        self.assertEqual(self.start(name="drawing.dwg").status_code, 400)
        self.assertEqual(self.start(data=b"").status_code, 400)
        self.assertEqual(self.start(engine="gpt").status_code, 422)
        self.assertEqual(self.start(engine="compare").status_code, 422)
        with mock.patch.object(rag_engine, "available", return_value=False):
            r = self.start(engine="rag")
            self.assertEqual(r.status_code, 503)
            self.assertIn("Private AI", r.json()["detail"])

    def test_needs_the_module(self):
        app.dependency_overrides[get_current_user_modules] = lambda: ["bbs"]
        self.assertEqual(self.client.get("/api/contracts/engines").status_code, 403)
        self.assertEqual(self.start().status_code, 403)


class QuoteCheckTests(unittest.TestCase):
    def test_quote_check(self):
        page = "Clause 7.2 - Retention: 5% of each R.A. bill shall be retained; released after DLP."
        self.assertTrue(verify_quote_on_page("5% of each RA bill shall be retained", page.replace("R.A.", "RA")))
        self.assertTrue(verify_quote_on_page("Retention: 5% of each R.A. bill … released after DLP", page))
        self.assertFalse(verify_quote_on_page("10% of each R.A. bill shall be retained", page))


if __name__ == "__main__":
    unittest.main()
