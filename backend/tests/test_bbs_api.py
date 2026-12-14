"""BBS API against a throwaway database, with Claude replaced by saved responses:
upload a DXF, the job runs, the Excel and audit log download, and access rules hold.

Run: python -m unittest discover -s tests
"""
import json
import shutil
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db import database
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser, Project
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.bbs import jobs
from app.services.bbs.config import settings
from app.services.modules import MODULE_BBS

from tests.test_bbs_pipeline import fixtures, make_dxf


class BbsApiTests(unittest.TestCase):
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
            s.add_all([Project(id=1, name="Tower A", code="TA"), Project(id=2, name="Old", status="archived")])
            s.commit()
        cls.user = AuthUser(id=1, email="eng@example.com", display_name="Engineer E", role_id=1)
        fixtures(cls.tmp / "fx")
        make_dxf(cls.tmp / "t.dxf")
        cls.saved = (database.SessionLocal, jobs.EAGER, settings.mock_llm, settings.mock_dir, settings.data_dir)
        database.SessionLocal = cls.Session          # the job runner's own sessions
        jobs.EAGER = True
        settings.mock_llm, settings.mock_dir, settings.data_dir = True, cls.tmp / "fx", cls.tmp / "data"
        app.dependency_overrides[get_db] = db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        (database.SessionLocal, jobs.EAGER, settings.mock_llm, settings.mock_dir, settings.data_dir) = cls.saved
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.as_user([MODULE_BBS])

    def as_user(self, modules):
        app.dependency_overrides[get_current_user] = lambda: self.user
        app.dependency_overrides[get_current_user_modules] = lambda: modules

    def start(self, project_id=1, name="t.dxf", options=None):
        data = (self.tmp / "t.dxf").read_bytes()
        return self.client.post(f"/api/bbs/projects/{project_id}/jobs",
                                files=[("files", (name, data, "application/dxf"))],
                                data={"options": json.dumps(options or {"elements": ["beams"]})})

    def test_upload_runs_and_downloads(self):
        r = self.start()
        self.assertEqual(r.status_code, 201, r.text)
        job = self.client.get(f"/api/bbs/jobs/{r.json()['id']}").json()
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["options"]["project"], "TOWER A")   # defaults to the project's name
        self.assertEqual(job["files"], ["t.dxf"])
        self.assertGreater(job["result"]["totals_kg"]["beam"]["total"], 300)

        x = self.client.get(job["downloads"]["xlsx"])
        self.assertEqual(x.status_code, 200)
        self.assertIn("BBS - TOWER A.xlsx", x.headers["content-disposition"])
        self.assertIn("Review Items", load_workbook(BytesIO(x.content)).sheetnames)
        a = self.client.get(job["downloads"]["audit"])
        self.assertEqual(a.status_code, 200)
        self.assertEqual(a.content[:2], b"PK")

        listed = self.client.get("/api/bbs/projects/1/jobs").json()
        self.assertIn(job["id"], [j["id"] for j in listed])

        self.assertEqual(self.client.delete(f"/api/bbs/jobs/{job['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/bbs/jobs/{job['id']}").status_code, 404)
        self.assertFalse(jobs.job_dir(job["id"]).exists())

    def test_rejects_bad_input(self):
        self.assertEqual(self.start(name="t.pdf").status_code, 400)
        self.assertEqual(self.start(options={"conventions_preset": "nope"}).status_code, 422)
        self.assertEqual(self.start(options={"elements": ["roof"]}).status_code, 422)
        self.assertEqual(self.start(project_id=2).status_code, 400)     # archived
        self.assertEqual(self.start(project_id=99).status_code, 404)

    def test_dwg_that_cannot_be_converted_fails_with_export_as_dxf(self):
        from unittest import mock
        with mock.patch("app.services.bbs.dxf.convert.dwg2dxf_binary", return_value=None):
            r = self.start(name="t.dwg")
        self.assertEqual(r.status_code, 201, r.text)
        job = self.client.get(f"/api/bbs/jobs/{r.json()['id']}").json()
        self.assertEqual(job["status"], "failed")
        self.assertIn("export it from AutoCAD as DXF", job["error"])

    def test_conventions(self):
        names = {c["name"] for c in self.client.get("/api/bbs/conventions").json()}
        self.assertEqual(names, {"gbpl_site", "gbpl_c3_site", "is_code_default", "bits_site", "bits_designed", "radisson_site"})

    def test_needs_bbs_module(self):
        self.as_user([])
        self.assertEqual(self.client.get("/api/bbs/projects/1/jobs").status_code, 403)
