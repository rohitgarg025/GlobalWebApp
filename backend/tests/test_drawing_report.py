"""Drawing Register report (Excel and CSV) against a throwaway database and file store.

Run: python -m unittest discover -s tests
"""
import csv
import io
import os
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser, DrawingRevision, Project
from app.main_api import app
from app.services import drawing_service as svc
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.modules import MODULE_DRAWING_REGISTER, MODULE_DRAWING_REGISTER_DELETE

PDF = b"%PDF-1.4\n%test\n"
HEADINGS = ["Drawing No.", "Drawing Name", "Discipline", "Drawing Created On", "Drawing Created By",
            "Revision", "Status", "Issue Type", "File Name", "Format", "File Size", "Uploaded By",
            "Upload Date", "Upload Time", "Remarks"]


class DrawingReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._env = os.environ.get("DRAWINGS_DIR")
        os.environ["DRAWINGS_DIR"] = str(Path(cls.tmp) / "files")
        engine = create_engine(f"sqlite:///{cls.tmp}/test.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)
        cls._session_local = svc.SessionLocal
        svc.SessionLocal = cls.Session

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        user = AuthUser(id=1, email="tester@example.com", display_name="Tester", role_id=1)
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: user
        cls.modules = [MODULE_DRAWING_REGISTER, MODULE_DRAWING_REGISTER_DELETE]
        app.dependency_overrides[get_current_user_modules] = lambda: cls.modules
        with cls.Session() as s:
            # role 1 is the global admin role, so project access checks pass; modules are faked above
            s.add(AuthRole(id=1, name="admin", modules="[]", is_system=True))
            s.add_all([
                Project(id=1, name="JWC Commercial", code="JWC", location="Wakad, Pune", client_name="Jain Wire"),
                Project(id=2, name="Empty Site"),
            ])
            s.commit()
        cls.client = TestClient(app)
        cls._fill()

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        svc.SessionLocal = cls._session_local
        if cls._env is None:
            os.environ.pop("DRAWINGS_DIR", None)
        else:
            os.environ["DRAWINGS_DIR"] = cls._env
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _fill(cls):
        base = "/api/drawing-register"

        def new(number, title, discipline, issue, name, remarks=""):
            r = cls.client.post(f"{base}/projects/1/drawings",
                                data={"number": number, "title": title, "discipline": discipline,
                                      "issue_type": issue, "remarks": remarks},
                                files={"file": (name, PDF)})
            assert r.status_code == 201, r.text
            return r.json()

        def revise(d, issue, name, remarks=""):
            r = cls.client.post(f"{base}/drawings/{d['id']}/revisions",
                                data={"issue_type": issue, "remarks": remarks}, files={"file": (name, PDF)})
            assert r.status_code == 201, r.text
            return r.json()

        st = new("ST-401", "Fourth Floor Framing", "Structural", "ADVANCE", "st401-r0.pdf")
        revise(st, "GFC", "st401-r1.pdf", "Issued for construction")
        st = revise(st, "GFC", "st401-r2.pdf", "Beam B-12 depth revised to 600")
        ar = new("AR-101", "Ground Floor Plan", "Architectural", "GFC", "ar101-r0.pdf")
        wrong = revise(ar, "ADVANCE", "ar101-wrong.pdf", "uploaded by mistake")
        gone = new("CV-010", "Site Drainage", "Civil", "GFC", "cv010.pdf")
        cls.client.delete(f"{base}/revisions/{wrong['revisions'][0]['id']}")  # deleted revision
        cls.client.delete(f"{base}/drawings/{gone['id']}")  # deleted drawing
        # a known upload time, to check the UTC → IST conversion
        with cls.Session() as s:
            r0 = s.query(DrawingRevision).filter_by(filename="ar101-r0.pdf").one()
            r0.uploaded_at = datetime(2026, 11, 18, 11, 12)  # 16:42 in India
            s.commit()

    def _xlsx(self, project=1):
        r = self.client.get(f"/api/drawing-register/projects/{project}/report")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("spreadsheetml", r.headers["content-type"])
        return r, load_workbook(io.BytesIO(r.content))

    def _csv(self, project=1):
        r = self.client.get(f"/api/drawing-register/projects/{project}/report?format=csv")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("text/csv", r.headers["content-type"])
        self.assertTrue(r.content.startswith(b"\xef\xbb\xbf"), "UTF-8 byte-order mark for Excel")
        return r, list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))

    def test_excel_lists_every_live_revision_in_order(self):
        r, wb = self._xlsx()
        self.assertRegex(r.headers["content-disposition"], r'filename="Drawing_Register_JWC_\d{8}_\d{4}\.xlsx"')
        self.assertEqual(wb.sheetnames, ["Drawing Register", "Summary"])
        ws = wb["Drawing Register"]
        self.assertEqual(ws["A1"].value, "Global Buildestate — Drawing Register Report")
        self.assertEqual(ws["A2"].value, "JWC Commercial")
        self.assertIn("Project code: JWC", ws["A3"].value)
        self.assertIn("Client: Jain Wire", ws["A3"].value)
        self.assertRegex(ws["A4"].value, r"^Generated \d\d \w{3} \d{4}, \d\d:\d\d IST by Tester$")
        self.assertEqual([c.value for c in ws[7]], HEADINGS)
        rows = [[c.value for c in row] for row in ws.iter_rows(min_row=8)]
        got = [(r[0], r[5], r[6], r[7], r[8]) for r in rows]
        self.assertEqual(got, [
            ("AR-101", "R0", "Current", "GFC", "ar101-r0.pdf"),
            ("ST-401", "R2", "Current", "GFC", "st401-r2.pdf"),
            ("ST-401", "R1", "Superseded", "GFC", "st401-r1.pdf"),
            ("ST-401", "R0", "Superseded", "Advance Copy", "st401-r0.pdf"),
        ])

    def test_deleted_items_are_left_out(self):
        _, wb = self._xlsx()
        text = " ".join(str(c.value) for row in wb["Drawing Register"].iter_rows() for c in row if c.value)
        for gone in ("CV-010", "Site Drainage", "ar101-wrong.pdf", "~deleted"):
            self.assertNotIn(gone, text)
        _, rows = self._csv()
        self.assertNotIn("CV-010", {r["Drawing No."] for r in rows})
        self.assertNotIn("ar101-wrong.pdf", {r["File Name"] for r in rows})

    def test_every_field_is_filled(self):
        _, rows = self._csv()
        ar = next(r for r in rows if r["Drawing No."] == "AR-101")
        self.assertEqual(ar["Project"], "JWC Commercial")
        self.assertEqual(ar["Project Code"], "JWC")
        self.assertEqual(ar["Drawing Name"], "Ground Floor Plan")
        self.assertEqual(ar["Discipline"], "Architectural")
        self.assertEqual(ar["Drawing Created By"], "Tester")
        self.assertRegex(ar["Drawing Created On"], r"^\d\d \w{3} \d{4}, \d\d:\d\d IST$")
        self.assertEqual(ar["Format"], "PDF")
        self.assertEqual(ar["File Size"], f"{len(PDF)} B")
        self.assertEqual(ar["Uploaded By"], "Tester")
        # stored 11:12 UTC → printed 16:42 IST, same day
        self.assertEqual((ar["Upload Date"], ar["Upload Time"]), ("18 Nov 2026", "16:42 IST"))
        self.assertEqual(ar["Remarks"], "Issued for construction")
        st = [r for r in rows if r["Drawing No."] == "ST-401"]
        self.assertEqual(st[0]["Remarks"], "Beam B-12 depth revised to 600")
        self.assertEqual(list(rows[0].keys()), ["Project", "Project Code"] + HEADINGS)

    def test_excel_formatting_and_print_setup(self):
        _, wb = self._xlsx()
        ws = wb["Drawing Register"]
        current = next(row for row in ws.iter_rows(min_row=8) if row[5].value == "R2")
        superseded = next(row for row in ws.iter_rows(min_row=8) if row[5].value == "R1")
        advance = next(row for row in ws.iter_rows(min_row=8) if row[7].value == "Advance Copy")
        self.assertTrue(current[0].font.bold)
        self.assertFalse(superseded[0].font.bold)
        self.assertEqual(advance[7].fill.fgColor.rgb[-6:], "FDF0D5")
        self.assertEqual(current[7].fill.fgColor.rgb[-6:], "E3F1E6")
        self.assertEqual(ws.freeze_panes, "C8")
        self.assertEqual(ws.auto_filter.ref, "A7:O11")
        self.assertEqual(ws.page_setup.orientation, "landscape")
        self.assertEqual(ws.print_title_rows, "$7:$7")

    def test_summary_sheet(self):
        _, wb = self._xlsx()
        values = {r[0].value: r[1].value for r in wb["Summary"].iter_rows(min_row=4) if r[0].value}
        self.assertEqual(values["Drawings"], 2)
        self.assertEqual(values["Revisions (all, incl. superseded)"], 4)
        self.assertEqual(values["Current revision is GFC"], 2)
        self.assertEqual(values["Current revision is Advance Copy"], 0)
        self.assertEqual(values["Architectural"], 1)
        self.assertEqual(values["Structural"], 1)
        self.assertNotIn("Civil", values)  # the deleted drawing
        self.assertEqual(values["PDF"], 2)

    def test_empty_project(self):
        _, wb = self._xlsx(project=2)
        self.assertEqual(wb["Drawing Register"]["A8"].value, "No drawings in this project yet.")
        _, rows = self._csv(project=2)
        self.assertEqual(rows, [])

    def test_unknown_project_and_format(self):
        self.assertEqual(self.client.get("/api/drawing-register/projects/99/report").status_code, 404)
        self.assertEqual(self.client.get("/api/drawing-register/projects/1/report?format=pdf").status_code, 422)

    def test_needs_drawing_register_access(self):
        type(self).modules = []
        try:
            self.assertEqual(self.client.get("/api/drawing-register/projects/1/report").status_code, 403)
        finally:
            type(self).modules = [MODULE_DRAWING_REGISTER, MODULE_DRAWING_REGISTER_DELETE]

    def test_csv_keeps_commas_quotes_and_new_lines(self):
        r = self.client.post("/api/drawing-register/projects/1/drawings",
                             data={"number": "MEP-210", "title": 'Riser, "Block A"', "discipline": "MEP",
                                   "issue_type": "ADVANCE", "remarks": "Line one\nline two, with comma"},
                             files={"file": ("riser.pdf", PDF)})
        self.assertEqual(r.status_code, 201, r.text)
        try:
            _, rows = self._csv()
            mep = next(x for x in rows if x["Drawing No."] == "MEP-210")
            self.assertEqual(mep["Drawing Name"], 'Riser, "Block A"')
            self.assertEqual(mep["Remarks"], "Line one\nline two, with comma")
            self.assertEqual(mep["Issue Type"], "Advance Copy")
        finally:
            self.client.delete(f"/api/drawing-register/drawings/{r.json()['id']}")


if __name__ == "__main__":
    unittest.main()
