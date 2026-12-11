"""BBS API against a throwaway database: access, members read from drawings (facts), corrections,
conflicts, the combined project BBS, issuing, and the Excel file.

Run: python -m unittest discover -s tests
"""
import shutil
import tempfile
import unittest
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db.database import Base, get_db
from app.db.models import (
    AuthRole, AuthUser, BbsCorrection, BbsDrawing, BbsMember, BbsMemberFact, BbsRequirement, Project,
    ProjectMember,
)
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.bbs import service
from app.services.modules import MODULE_BBS, MODULE_BBS_APPROVE

GEO = {"width": 230, "depth": 450, "clear_span": 4000, "support_left": 230, "support_right": 230}
GROUPS = [("rebar_top", {"role": "top", "dia": 12, "nos": 2}),
          ("rebar_bottom", {"role": "bottom", "dia": 16, "nos": 3}),
          ("stirrups", {"role": "stirrup", "dia": 8, "spacing_mm": 150, "confinement_spacing_mm": 70})]
REQS = [("beam", "geometry"), ("beam", "rebar_top"), ("beam", "rebar_bottom"), ("beam", "stirrups")]


class BbsApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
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
            s.add_all([AuthRole(id=1, name="admin", modules="[]", is_system=True),
                       AuthRole(id=2, name="engineer", modules="[]")])
            s.add_all([AuthUser(id=1, email="admin@example.com", display_name="Admin A", role_id=1),
                       AuthUser(id=2, email="eng@example.com", display_name="Engineer E", role_id=2)])
            s.add_all([Project(id=1, name="Tower A", code="TA"), Project(id=2, name="Old", status="archived")])
            s.flush()
            # the engineer edits both projects (the admin passes as a global admin)
            s.add_all([ProjectMember(project_id=p, user_id=2, role="editor") for p in (1, 2)])
            s.add_all([BbsRequirement(member_type=m, fact_type=f, required=True, typical_sheet_types_json=[],
                                      description=f) for m, f in REQS])
            s.add_all([BbsDrawing(id=1, project_id=1, filename="GF-beams.dwg", sha256="a", status="done",
                                  notes_json={"concrete_grade": "M30", "steel_grade": "Fe500D"}),
                       BbsDrawing(id=2, project_id=1, filename="GF-beams-rev.dwg", sha256="b", status="done")])
            s.commit()
        cls.users = {1: AuthUser(id=1, email="admin@example.com", display_name="Admin A", role_id=1),
                     2: AuthUser(id=2, email="eng@example.com", display_name="Engineer E", role_id=2)}
        app.dependency_overrides[get_db] = db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.as_user(2, [MODULE_BBS])

    def as_user(self, uid, modules):
        app.dependency_overrides[get_current_user] = lambda: self.users[uid]
        app.dependency_overrides[get_current_user_modules] = lambda: modules

    def beam(self, code, drawing_id=1, geo=GEO, groups=GROUPS, count=2):
        """A beam as Claude would have read it from a drawing."""
        with self.Session() as s:
            m = BbsMember(project_id=1, member_type="beam", member_code=code, floor_level="GF", count=count,
                          source="drawing")
            s.add(m)
            s.flush()
            s.add(BbsMemberFact(member_id=m.id, fact_type="geometry", value_json=geo, source_drawing_id=drawing_id,
                                extractor="llm", confidence=0.95))
            for ft, g in groups:
                s.add(BbsMemberFact(member_id=m.id, fact_type=ft, value_json=g, source_drawing_id=drawing_id,
                                    extractor="llm", confidence=0.95))
            s.flush()
            service.refresh_status(s, m)
            s.commit()
            return m.id

    # ── access ──

    def test_module_required(self):
        self.as_user(2, [])
        self.assertEqual(self.client.get("/api/bbs/catalog").status_code, 403)

    def test_unknown_and_archived_projects(self):
        self.assertEqual(self.client.get("/api/bbs/projects/99/result").status_code, 404)
        self.assertEqual(self.client.post("/api/bbs/projects/2/bbs-xlsx").status_code, 409)

    def test_removed_settings_api_is_gone(self):
        for path in ("/api/bbs/projects/1/settings", "/api/bbs/consultants", "/api/bbs/projects/1/runs",
                     "/api/bbs/projects/1/members", "/api/bbs/projects/1/availability"):
            self.assertIn(self.client.get(path).status_code, (404, 405), path)

    # ── members ──

    def test_fact_correction(self):
        mid = self.beam("B30")
        m = self.client.get(f"/api/bbs/members/{mid}").json()
        self.assertEqual(m["status"], "ready")
        top = next(f for f in m["facts"] if f["fact_type"] == "rebar_top")
        r = self.client.patch(f"/api/bbs/member-facts/{top['id']}",
                              json={"value": {**top["value"], "nos": 3}, "reason_code": "misread"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([f["value"]["nos"] for f in r.json()["facts"] if f["fact_type"] == "rebar_top"], [3])
        r = self.client.patch(f"/api/bbs/member-facts/{top['id']}", json={"value": {"nos": 3}, "reason_code": "misread"})
        self.assertEqual(r.status_code, 404)  # superseded

    def test_conflict_between_drawings_is_resolved_and_logged(self):
        mid = self.beam("B12")
        with self.Session() as s:
            s.add(BbsMemberFact(member_id=mid, fact_type="geometry", value_json={**GEO, "depth": 600},
                                source_drawing_id=2, extractor="llm", confidence=0.95))
            s.flush()
            service.refresh_status(s, s.get(BbsMember, mid))
            s.commit()
        d = self.client.get(f"/api/bbs/members/{mid}").json()
        self.assertEqual(d["status"], "conflict")
        deep = next(f for f in d["facts"] if f["fact_type"] == "geometry" and f["value"]["depth"] == 600)
        r = self.client.post(f"/api/bbs/members/{mid}/resolve-conflict",
                             json={"fact_id": deep["id"], "reason_code": "drawing_revised"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["status"], r.json()["spec"]["geometry"]["depth"]), ("ready", 600))
        with self.Session() as s:
            c = s.query(BbsCorrection).filter_by(target_type="fact").order_by(BbsCorrection.id.desc()).first()
            self.assertEqual((c.reason_code, len(c.before_json)), ("drawing_revised", 2))

    # ── the project's BBS: issue and export ──

    def test_project_bbs_issue_and_excel(self):
        self.beam("B1")
        crowded = self.beam("B2", groups=[("rebar_top", {"role": "top", "dia": 25, "nos": 6}),
                                          *GROUPS[1:]])
        res = self.client.get("/api/bbs/projects/1/result").json()
        self.assertGreater(res["totals"]["weight_kg"], 0)
        # each member uses the specs of its drawing: M30 from drawing 1's notes
        self.assertIn(("Concrete grade", "M30", "drawing"), {(x["item"], x["value"], x["source"]) for x in res["specs"]})
        check = next(i for i in res["attention"] if i["member_id"] == crowded)
        self.assertIn("6 bars of 25 mm", check["text"])

        # a draft exports, marked DRAFT with the rows to check
        r = self.client.post("/api/bbs/projects/1/bbs-xlsx")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("DRAFT", r.headers["content-disposition"])
        draft = load_workbook(BytesIO(r.content))
        self.assertEqual(draft.sheetnames[:2], ["Summary", "Specs & Assumptions"])
        self.assertIn("To Check", draft.sheetnames)
        self.assertIn("DRAFT – NOT APPROVED", draft["BBS"]["A4"].value)

        # issuing needs approval rights, and every check answered
        self.assertEqual(self.client.post("/api/bbs/projects/1/issue").status_code, 403)
        self.as_user(2, [MODULE_BBS, MODULE_BBS_APPROVE])
        self.assertEqual(self.client.post("/api/bbs/projects/1/issue").status_code, 409)
        self.client.post(f"/api/bbs/members/{crowded}/confirm", json=check["action"])
        r = self.client.post("/api/bbs/projects/1/issue")
        self.assertEqual(r.status_code, 200, r.text)
        issued = r.json()["issued"]
        self.assertEqual((issued["revision"], issued["approved_by"]), (1, "Engineer E"))

        # the issued Excel: approver, revision and engine version on every sheet; totals add up
        r = self.client.get(f"/api/bbs/runs/{issued['run_id']}/export")
        wb = load_workbook(BytesIO(r.content))
        for ws in wb.worksheets:
            head = " ".join(str(ws.cell(row=i, column=1).value or "") for i in range(1, 6))
            self.assertNotIn("DRAFT", head, ws.title)
            self.assertIn("Approved by Engineer E", head, ws.title)
            self.assertIn("Engine 1.1.0", head, ws.title)
        with self.Session() as s:
            run = service.run_dict(s, service.get_run(s, issued["run_id"]))
        bbs = wb["BBS"]
        grand = next(r for r in range(8, bbs.max_row + 1) if bbs.cell(row=r, column=4).value == "GRAND TOTAL (kg)")
        self.assertAlmostEqual(bbs.cell(row=grand, column=21).value, run["totals"]["total_kg"], 1)
        self.assertEqual(len([r for r in range(8, grand) if bbs.cell(row=r, column=3).value]), len(run["bars"]))
        # issuing again makes revision 2 and supersedes revision 1
        r = self.client.post("/api/bbs/projects/1/issue")
        self.assertEqual(r.json()["issued"]["revision"], 2)
        with self.Session() as s:
            self.assertEqual(service.get_run(s, issued["run_id"]).status, "superseded")

    def test_catalog(self):
        c = self.client.get("/api/bbs/catalog").json()
        self.assertIn("pedestal", [t["type"] for t in c["member_types"]])
        self.assertEqual({s["key"] for s in c["shapes"]},
                         {"straight", "l_bar", "u_bar", "crank", "link", "bent", "ring", "chair"})
        self.assertIn("misread", [r["code"] for r in c["reason_codes"]])


if __name__ == "__main__":
    unittest.main()
