"""BBS module API against a throwaway database.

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
    AuthRole, AuthUser, BbsCorrection, BbsMember, BbsMemberFact, BbsRequirement, Project,
)
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.bbs.calc import BbsSettings, MemberSpec, generate
from app.services.modules import MODULE_BBS, MODULE_BBS_APPROVE

BEAM = {
    "member_type": "beam", "member_code": "b1", "floor_level": "GF", "count": 2,
    "geometry": {"width": 230, "depth": 450, "clear_span": 4000, "support_left": 230, "support_right": 230},
    "groups": [
        {"role": "top", "dia": 12, "nos": 2},
        {"role": "bottom", "dia": 16, "nos": 3},
        {"role": "stirrup", "dia": 8, "spacing_mm": 150, "confinement_spacing_mm": 70},
    ],
}
REQS = [("beam", "geometry"), ("beam", "rebar_top"), ("beam", "rebar_bottom"), ("beam", "stirrups"),
        ("column", "geometry"), ("column", "verticals"), ("column", "ties"), ("column", "footing_link")]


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
            s.add_all([Project(id=1, name="Tower A", code="TA"), Project(id=2, name="Old", status="archived"),
                       Project(id=3, name="Tower C")])
            s.add_all([BbsRequirement(member_type=m, fact_type=f, required=True,
                                      typical_sheet_types_json=["footing_detail"] if f == "footing_link" else [],
                                      description=f) for m, f in REQS])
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

    def member(self, **kw):
        r = self.client.post("/api/bbs/projects/1/members", json={**BEAM, **kw})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    # ── access ──
    def test_module_required(self):
        self.as_user(2, [])
        self.assertEqual(self.client.get("/api/bbs/catalog").status_code, 403)

    def test_unknown_and_archived_projects(self):
        self.assertEqual(self.client.get("/api/bbs/projects/99/members").status_code, 404)
        r = self.client.post("/api/bbs/projects/2/members", json=BEAM)
        self.assertEqual(r.status_code, 409)

    # ── settings ──
    def test_settings_defaults_and_admin_only_update(self):
        r = self.client.get("/api/bbs/projects/3/settings").json()
        self.assertTrue(r["is_default"])
        self.assertEqual(r["settings"]["hooks"]["link_hook_ext_d"], 6)
        body = {"settings": {**r["settings"], "concrete_grade": "M30"}}
        self.assertEqual(self.client.put("/api/bbs/projects/3/settings", json=body).status_code, 403)
        self.as_user(1, [MODULE_BBS])
        bad = self.client.put("/api/bbs/projects/3/settings", json={"settings": {"concrete_grade": "M99"}})
        self.assertEqual(bad.status_code, 422)
        self.assertIn("Concrete grade", bad.json()["detail"])
        r = self.client.put("/api/bbs/projects/3/settings", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settings"]["concrete_grade"], "M30")
        self.assertEqual(r.json()["updated_by"], "Admin A")
        self.assertFalse(r.json()["is_default"])

    # ── members & availability ──
    def test_member_status_and_availability(self):
        ready = self.member(member_code="B10")
        self.assertEqual((ready["member_code"], ready["status"]), ("B10", "ready"))
        self.assertEqual(len(ready["facts"]), 4)
        dup = self.client.post("/api/bbs/projects/1/members", json={**BEAM, "member_code": "b10"})
        self.assertEqual(dup.status_code, 409)
        partial = self.member(member_code="B11", groups=BEAM["groups"][:2])
        self.assertEqual(partial["status"], "partial")
        self.assertEqual([m["fact_type"] for m in partial["missing"]], ["stirrups"])
        col = self.client.post("/api/bbs/projects/1/members", json={
            "member_type": "column", "member_code": "C1", "floor_level": "GF",
            "geometry": {"width": 300, "depth": 450, "height": 3000},
            "groups": [{"role": "vertical", "dia": 16, "nos": 6}, {"role": "tie", "dia": 8, "spacing_mm": 150}]})
        self.assertEqual(col.json()["status"], "ready")   # footing link isn't asked of manual members
        av = self.client.get("/api/bbs/projects/1/availability").json()
        beams = next(r for r in av["rows"] if r["member_type"] == "beam" and r["floor_level"] == "GF")
        self.assertGreaterEqual(beams["partial"], 1)
        stirrups = next(x for x in beams["missing"] if x["fact_type"] == "stirrups")
        self.assertIn("B11", stirrups["members"])

    def test_bad_member_input(self):
        r = self.client.post("/api/bbs/projects/1/members", json={**BEAM, "member_code": "B90",
                                                                   "geometry": {"width": 230}})
        self.assertEqual(r.status_code, 422)
        self.assertIn("clear_span", r.json()["detail"])
        r = self.client.post("/api/bbs/projects/1/members", json={
            **BEAM, "member_code": "B91", "groups": [{"role": "tie", "dia": 8}]})
        self.assertEqual(r.status_code, 422)

    # ── runs, flags, approval, revisions, export ──
    def test_full_run_lifecycle(self):
        m = self.member(member_code="B20", groups=BEAM["groups"] + [{"role": "side_face", "dia": 12, "nos": 2}])
        crowded = self.member(member_code="B21", groups=[{"role": "bottom", "dia": 25, "nos": 5},
                                                          *BEAM["groups"][::2]])
        partial = self.member(member_code="B22", groups=BEAM["groups"][:1])
        r = self.client.post("/api/bbs/projects/1/runs", json={"member_ids": [m["id"], partial["id"]]})
        self.assertEqual(r.status_code, 409)
        self.assertIn("B22", r.json()["detail"])

        r = self.client.post("/api/bbs/projects/1/runs", json={"member_ids": [m["id"], crowded["id"]],
                                                                "title": "GF beams"})
        self.assertEqual(r.status_code, 201, r.text)
        run = r.json()
        self.assertEqual((run["status"], run["revision"], run["engine_version"]), ("draft", 1, "1.1.0"))
        self.assertEqual(run["open_flags"], 1)
        b20 = [b for b in run["bars"] if b["member_code"] == "B20"]
        expected = generate([MemberSpec(**{**BEAM, "member_code": "B20"})], BbsSettings())
        self.assertEqual([b["cut_length_mm"] for b in b20[:3]], [r.cut_length_mm for r in expected[:3]])
        top_kg = expected[0].weight_kg
        self.assertTrue(b20[0]["sketch_svg"].startswith("<svg"))
        self.assertTrue(b20[0]["trace"])

        # approval: needs the permission and no open flags
        self.assertEqual(self.client.post(f"/api/bbs/runs/{run['id']}/approve").status_code, 403)
        self.as_user(2, [MODULE_BBS, MODULE_BBS_APPROVE])
        r = self.client.post(f"/api/bbs/runs/{run['id']}/approve")
        self.assertEqual(r.status_code, 409)
        self.assertIn("Resolve the 1 flagged", r.json()["detail"])
        flagged = next(b for b in run["bars"] if b["open_flags"])
        r = self.client.post(f"/api/bbs/bars/{flagged['id']}/resolve-flag",
                             json={"code": "bars_fit", "reason_code": "detailing_practice",
                                   "note": "two layers per section"})
        self.assertEqual(r.json()["open_flags"], 0)
        # a draft exports too, marked DRAFT on every sheet
        r = self.client.get(f"/api/bbs/runs/{run['id']}/export")
        self.assertEqual(r.status_code, 200)
        self.assertIn("DRAFT", r.headers["content-disposition"])
        draft_wb = load_workbook(BytesIO(r.content))
        self.assertIn("To Check", draft_wb.sheetnames)
        self.assertIn("DRAFT – NOT APPROVED", draft_wb["BBS"]["A4"].value)
        r = self.client.post(f"/api/bbs/runs/{run['id']}/approve")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["status"], r.json()["approved_by"]), ("approved", "Engineer E"))

        # locked
        bar = b20[0]
        r = self.client.patch(f"/api/bbs/bars/{bar['id']}", json={"changes": {"nos_per_member": 3},
                                                                   "reason_code": "misread"})
        self.assertEqual(r.status_code, 409)

        # export carries approver, date, engine version and revision
        r = self.client.get(f"/api/bbs/runs/{run['id']}/export?format=xlsx")
        self.assertEqual(r.status_code, 200)
        wb = load_workbook(BytesIO(r.content))
        self.assertEqual(wb.sheetnames, ["Summary", "BBS", "Inputs", "Notes & Checks", "Shape Codes"])
        for ws in wb.worksheets:
            head = " ".join(str(ws.cell(row=i, column=1).value or "") for i in range(1, 6))
            self.assertNotIn("DRAFT", head, ws.title)
            self.assertIn("R1", head, ws.title)
            self.assertIn("Approved by Engineer E", head, ws.title)
            self.assertIn("Engine 1.1.0", head, ws.title)
            self.assertIn("approved by Engineer E", ws.oddFooter.center.text)
        run_now = self.client.get(f"/api/bbs/runs/{run['id']}").json()
        bbs = wb["BBS"]
        grand = next(r for r in range(8, bbs.max_row + 1) if bbs.cell(row=r, column=4).value == "GRAND TOTAL (kg)")
        self.assertAlmostEqual(bbs.cell(row=grand, column=21).value, run_now["totals"]["total_kg"], 1)
        rows = [r for r in range(8, grand) if bbs.cell(row=r, column=3).value]
        self.assertEqual(len(rows), len(run_now["bars"]))
        self.assertEqual(bbs.cell(row=7, column=18).value, "Cutting\nlength (mm)")
        summary = wb["Summary"]
        total_row = next(r for r in range(6, 30) if summary.cell(row=r, column=1).value == "TOTAL")
        self.assertAlmostEqual(summary.cell(row=total_row, column=9).value, run_now["totals"]["total_kg"], 1)
        notes = wb["Notes & Checks"]
        self.assertIn("two layers per section", str(notes.cell(row=5, column=4).value))

        # revision 2: edit, correction logged, approve → R1 superseded
        r = self.client.post(f"/api/bbs/runs/{run['id']}/revise")
        self.assertEqual(r.status_code, 201, r.text)
        rev2 = r.json()
        self.assertEqual((rev2["revision"], rev2["status"], rev2["parent_run_id"]), (2, "draft", run["id"]))
        self.assertEqual(self.client.post(f"/api/bbs/runs/{run['id']}/revise").status_code, 409)
        bar2 = next(b for b in rev2["bars"] if b["bar_mark"] == bar["bar_mark"])
        bad = self.client.patch(f"/api/bbs/bars/{bar2['id']}", json={"changes": {"nos_per_member": 3},
                                                                      "reason_code": "because"})
        self.assertEqual(bad.status_code, 422)
        r = self.client.patch(f"/api/bbs/bars/{bar2['id']}", json={"changes": {"nos_per_member": 3},
                                                                    "reason_code": "drawing_revised"})
        self.assertEqual(r.status_code, 200, r.text)
        edited = next(b for b in r.json()["bars"] if b["id"] == bar2["id"])
        # 3 bars per member instead of 2: weight × 1.5
        self.assertEqual((edited["nos"], edited["overridden"]), (6, True))
        self.assertAlmostEqual(edited["weight_kg"], top_kg * 1.5, delta=0.02)
        self.assertAlmostEqual(r.json()["totals"]["total_kg"],
                               rev2["totals"]["total_kg"] + edited["weight_kg"] - top_kg, 2)
        with self.Session() as s:
            c = s.query(BbsCorrection).filter_by(target_type="bar", target_id=bar2["id"]).one()
            self.assertEqual((c.before_json, c.after_json, c.user_id), ({"nos_per_member": 2},
                                                                         {"nos_per_member": 3}, 2))
        self.assertEqual(self.client.post(f"/api/bbs/runs/{rev2['id']}/approve").status_code, 200)
        r1 = self.client.get(f"/api/bbs/runs/{run['id']}").json()
        self.assertEqual(r1["status"], "superseded")
        self.assertEqual([x["revision"] for x in r1["revisions"]], [1, 2])
        self.assertEqual(self.client.delete(f"/api/bbs/runs/{run['id']}").status_code, 409)
        # a member in a run can't be deleted
        self.assertEqual(self.client.delete(f"/api/bbs/members/{m['id']}").status_code, 409)

    def test_conflict_blocks_until_resolved_and_is_logged_for_the_consultant(self):
        self.as_user(1, [MODULE_BBS])
        cons = self.client.post("/api/bbs/consultants", json={"name": "Acme Structures"}).json()
        self.client.put("/api/bbs/projects/1/settings", json={"settings": {}, "consultant_id": cons["id"]})
        geo = BEAM["geometry"]
        with self.Session() as s:
            m = BbsMember(project_id=1, member_type="beam", member_code="B12", floor_level="FF", source="drawing")
            s.add(m)
            s.flush()
            s.add_all([
                BbsMemberFact(member_id=m.id, fact_type="geometry", value_json=geo, extractor="rule", confidence=0.95),
                BbsMemberFact(member_id=m.id, fact_type="geometry", value_json={**geo, "depth": 600},
                              extractor="rule", confidence=0.95),
                *[BbsMemberFact(member_id=m.id, fact_type=ft, value_json=g, extractor="rule", confidence=0.95)
                  for ft, g in zip(("rebar_top", "rebar_bottom", "stirrups"), BEAM["groups"])],
            ])
            s.commit()
            from app.services.bbs.service import refresh_status
            refresh_status(s, m)
            s.commit()
            mid = m.id
        d = self.client.get(f"/api/bbs/members/{mid}").json()
        self.assertEqual(d["status"], "conflict")
        r = self.client.post("/api/bbs/projects/1/runs", json={"member_ids": [mid]})
        self.assertEqual(r.status_code, 409)
        deep = next(f for f in d["facts"] if f["fact_type"] == "geometry" and f["value"]["depth"] == 600)
        r = self.client.post(f"/api/bbs/members/{mid}/resolve-conflict",
                             json={"fact_id": deep["id"], "reason_code": "drawing_revised"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "ready")
        self.assertEqual(r.json()["spec"]["geometry"]["depth"], 600)
        with self.Session() as s:
            c = s.query(BbsCorrection).filter_by(target_type="fact").order_by(BbsCorrection.id.desc()).first()
            self.assertEqual(c.consultant_id, cons["id"])
            self.assertEqual(len(c.before_json), 2)
        r = self.client.post("/api/bbs/projects/1/runs", json={"member_ids": [mid]})
        self.assertEqual(r.status_code, 201)
        self.client.put("/api/bbs/projects/1/settings", json={"settings": {}})

    def test_fact_correction(self):
        m = self.member(member_code="B30")
        top = next(f for f in m["facts"] if f["fact_type"] == "rebar_top")
        r = self.client.patch(f"/api/bbs/member-facts/{top['id']}",
                              json={"value": {**top["value"], "nos": 3}, "reason_code": "misread"})
        self.assertEqual(r.status_code, 200, r.text)
        tops = [f for f in r.json()["facts"] if f["fact_type"] == "rebar_top"]
        self.assertEqual([f["value"]["nos"] for f in tops], [3])
        r = self.client.patch(f"/api/bbs/member-facts/{top['id']}",
                              json={"value": {"nos": 3}, "reason_code": "misread"})
        self.assertEqual(r.status_code, 404)  # superseded

    def test_catalog(self):
        c = self.client.get("/api/bbs/catalog").json()
        self.assertIn("beam", [t["type"] for t in c["member_types"]])
        self.assertEqual({s["key"] for s in c["shapes"]}, {"straight", "l_bar", "u_bar", "crank", "link", "bent", "ring", "chair"})
        self.assertIn("misread", [r["code"] for r in c["reason_codes"]])


if __name__ == "__main__":
    unittest.main()
