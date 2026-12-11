"""BBS drawing upload → convert → read (a stand-in for Claude) → members → the drawing's BBS, with
generated DXFs (no company drawings in the repo) and a stand-in for ODA File Converter.

Run: python -m unittest discover -s tests
"""
import io
import os
import shutil
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import json
import re
from types import SimpleNamespace

import ezdxf
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401
from app.db import database
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser, BbsMember, BbsRequirement, Drawing, DrawingRevision, Project
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.bbs import convert, drawings, llm, service, tasks
from app.services.modules import MODULE_BBS


def beam_dxf(depth=450, mark="B-12", top="2-12# Cont.", bottom="3-16# Cont.") -> bytes:
    """One beam elevation: 230 columns each side, 4000 clear span, callouts and a stirrup zone."""
    doc = ezdxf.new(setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (4460, 0), (4460, depth), (0, depth)], close=True,
                       dxfattribs={"layer": "BEAM COVER"})
    for x in (0, 4230):
        msp.add_lwpolyline([(x, -1000), (x + 230, -1000), (x + 230, 0), (x, 0)], close=True,
                           dxfattribs={"layer": "COLUMN"})
    msp.add_text(f"{mark}(230X{depth})", dxfattribs={"layer": "TEXT", "insert": (2000, -200), "height": 60})
    msp.add_text(top, dxfattribs={"layer": "TEXT", "insert": (2000, depth + 150), "height": 60})
    msp.add_text(bottom, dxfattribs={"layer": "TEXT", "insert": (2000, -400), "height": 60})
    dim = msp.add_linear_dim(base=(0, depth + 250), p1=(280, depth), p2=(4180, depth), text="#8@150c/c",
                             dimstyle="EZDXF", dxfattribs={"layer": "RING"})
    dim.render()
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode()


def fake_claude(system, content, schema, max_tokens, model_id=None):
    """Reads a beam the way Claude would: the mark "B-12(230X450)" and the callouts around it."""
    sent = json.loads(content[-1]["text"])
    members = []
    for i in sent["items"]:
        m = re.match(r"(B-\d+)\((\d+)X(\d+)\)", i.get("t") or "")
        if not m:
            continue
        h = i["h"]
        g = lambda role, dia, vals: {"role": role, "dia": dia, "values": [{"field": k, "value": v} for k, v in vals.items()],
                                     "shape": "none", "end_left": "none", "end_right": "none", "params": [],
                                     "alternate_cranked": False, "description": role, "assumed_basis": "",
                                     "source_handles": [h], "confidence": 0.95}
        members.append({"member_type": "beam", "member_code": m.group(1), "floor_level": "", "count": 1,
                        "geometry": [{"key": "width", "value_mm": int(m.group(2)), "basis": ""},
                                     {"key": "depth", "value_mm": int(m.group(3)), "basis": ""},
                                     {"key": "clear_span", "value_mm": 4000, "basis": ""},
                                     {"key": "support_left", "value_mm": 230, "basis": ""},
                                     {"key": "support_right", "value_mm": 230, "basis": ""}],
                        "groups": [g("top", 12, {"nos": 2}), g("bottom", 16, {"nos": 3}),
                                   g("stirrup", 8, {"spacing_mm": 150})],
                        "missing": [], "source_handles": [h], "confidence": 0.95})
    answer = {"sheet_type": "beam_elevation", "sheet_title": "Beams", "floor_level": "",
              "notes": {"concrete_grade": "", "concrete_grade_by_member": [], "steel_grade": "", "covers": [],
                        "lap_table": [], "other": [], "source_handles": []},
              "members": members, "assumptions": []}
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(answer))], stop_reason="end_turn",
                           usage=SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0),
                           model="claude-opus-5-5")


class _Base(unittest.TestCase):
    """Throwaway database, file stores and an engineer with the BBS module."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._env = {k: os.environ.get(k) for k in ("BBS_DIR", "DRAWINGS_DIR", "BBS_LLM_MONTHLY_BUDGET_USD")}
        os.environ["BBS_LLM_MONTHLY_BUDGET_USD"] = "100"
        cls._send, llm._send = llm._send, fake_claude
        os.environ["BBS_DIR"] = str(Path(cls.tmp) / "files")
        os.environ["DRAWINGS_DIR"] = str(Path(cls.tmp) / "register")
        engine = create_engine(f"sqlite:///{cls.tmp}/test.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)
        cls._session_local, database.SessionLocal = database.SessionLocal, cls.Session
        cls._eager, tasks.EAGER = tasks.EAGER, True

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        with cls.Session() as s:
            # role 1 is the global admin role, so project access checks pass; the module is faked below
            s.add(AuthRole(id=1, name="admin", modules="[]", is_system=True))
            s.add_all([Project(id=1, name="Tower A"), Project(id=2, name="Tower B")])
            s.add_all([BbsRequirement(member_type="beam", fact_type=f, required=True, typical_sheet_types_json=[],
                                      description=f)
                       for f in ("geometry", "rebar_top", "rebar_bottom", "stirrups")])
            s.commit()
        user = AuthUser(id=1, email="eng@example.com", display_name="Eng", role_id=1)
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_BBS]
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        database.SessionLocal = cls._session_local
        tasks.EAGER = cls._eager
        llm._send = cls._send
        for k, v in cls._env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def upload(self, *files, floor="GF"):
        return self.client.post("/api/bbs/projects/1/drawings", data={"floor_level": floor},
                                files=[("files", f) for f in files])

    def members(self, project_id=1):
        with self.Session() as s:
            return {m.member_code: service.member_dict(s, m)
                    for m in s.query(BbsMember).filter_by(project_id=project_id)}



class DrawingTests(_Base):
    def test_1_drawing_in_bbs_out(self):
        data = beam_dxf()
        r = self.upload(("first-floor.dxf", data))
        self.assertEqual(r.status_code, 201, r.text)
        (d,) = r.json()
        self.assertEqual((d["status"], d["reused"], d["task"]["status"]), ("done", False, "done"))
        self.assertEqual(d["members_found"], 1)
        b12 = self.members()["B12"]
        self.assertEqual((b12["status"], b12["floor_level"], b12["source"]), ("ready", "GF", "drawing"))
        # the drawing's BBS was calculated straight away
        self.assertEqual((d["bbs"]["status"], d["bbs"]["members"]), ("draft", 1))
        res = self.client.get(f"/api/bbs/drawings/{d['id']}/result").json()
        self.assertEqual([m["member_code"] for m in res["members"]], ["B12"])
        self.assertGreater(res["totals"]["weight_kg"], 0)
        # same file again: reused, not read (or paid for) twice
        again = self.upload(("copy.dxf", data)).json()[0]
        self.assertEqual((again["reused"], again["id"]), (True, d["id"]))

    def test_2_without_claude_the_drawing_fails_clearly_and_can_be_read_again(self):
        os.environ["BBS_LLM_MONTHLY_BUDGET_USD"] = "0"
        try:
            d = self.upload(("no-claude.dxf", beam_dxf(mark="B-77"))).json()[0]
        finally:
            os.environ["BBS_LLM_MONTHLY_BUDGET_USD"] = "100"
        self.assertEqual(d["status"], "failed")
        self.assertIn("Claude couldn't read this drawing", d["error"])
        self.assertNotIn("B77", self.members())        # no half (beam-only) BBS
        r = self.client.post(f"/api/bbs/drawings/{d['id']}/retry").json()
        self.assertEqual(r["status"], "done")
        self.assertEqual(self.members()["B77"]["status"], "ready")

    def test_rejects_other_files_and_oversize(self):
        r = self.upload(("plan.pdf", b"%PDF-1.4"))
        self.assertEqual(r.status_code, 422)
        old, drawings.MAX_UPLOAD_MB = drawings.MAX_UPLOAD_MB, 0
        try:
            self.assertEqual(self.upload(("big.dwg", b"AC1032" + b"0" * 10)).status_code, 413)
        finally:
            drawings.MAX_UPLOAD_MB = old

    def test_failed_conversion_is_reported_and_retryable(self):
        old = os.environ.pop("ODA_CONVERTER", None)
        saved_which = shutil.which
        try:
            shutil.which = lambda name, *a, **k: None   # no converter installed
            d = self.upload(("broken.dwg", b"AC1032 not really a drawing")).json()[0]
            self.assertEqual(d["status"], "failed")
            self.assertIn("converter", d["error"].lower())
            self.assertEqual(d["task"]["status"], "failed")
            r = self.client.post(f"/api/bbs/drawings/{d['id']}/retry")
            self.assertEqual(r.json()["status"], "failed")
        finally:
            shutil.which = saved_which
            if old:
                os.environ["ODA_CONVERTER"] = old


class RegisterTests(_Base):
    """Pick DWGs already in the project's Drawing Register instead of uploading them again."""

    def _register(self, project_id, number, data, fmt="DWG", rev_no=0, name=None):
        from app.services import drawing_service
        with self.Session() as s:
            d = s.query(Drawing).filter_by(project_id=project_id, number=number).first()
            if d is None:
                d = Drawing(project_id=project_id, number=number, title="Beam details", discipline="Structural")
                s.add(d)
                s.flush()
            name = name or f"{number}.{fmt.lower()}"
            r = DrawingRevision(drawing_id=d.id, rev_no=rev_no, filename=name, fmt=fmt, size_bytes=len(data))
            s.add(r)
            s.commit()
            path = drawing_service.revision_path(r)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            return r.id

    def test_pick_from_register(self):
        # register DWGs are read through the same pipeline (a DXF stands in for the DWG bytes here)
        data = beam_dxf(mark="B-40")
        old = self._register(1, "ST-101", data, rev_no=0, name="ST-101.dxf")
        cur = self._register(1, "ST-101", beam_dxf(mark="B-41"), rev_no=1, name="ST-101-R1.dxf")
        self._register(1, "ST-102", b"%PDF-1.4", fmt="PDF")
        other = self._register(2, "ST-900", data, name="ST-900.dxf")
        listed = self.client.get("/api/bbs/projects/1/register-drawings").json()
        self.assertEqual([(x["number"], x["rev"], x["current"]) for x in listed],
                         [("ST-101", "R1", True), ("ST-101", "R0", False)])   # PDFs are not offered
        r = self.client.post("/api/bbs/projects/1/drawings/from-register",
                             json={"revision_ids": [cur], "floor_level": "sf"})
        self.assertEqual(r.status_code, 201, r.text)
        (d,) = r.json()
        self.assertEqual((d["status"], d["drawing_revision_id"], d["members_found"]), ("done", cur, 1))
        self.assertEqual(self.members()["B41"]["floor_level"], "SF")
        listed = {x["revision_id"]: x for x in self.client.get("/api/bbs/projects/1/register-drawings").json()}
        self.assertTrue(listed[cur]["imported"])
        self.assertFalse(listed[old]["imported"])
        again = self.client.post("/api/bbs/projects/1/drawings/from-register", json={"revision_ids": [cur]})
        self.assertTrue(again.json()[0]["reused"])
        # another project's drawing, or a PDF, can't be taken
        r = self.client.post("/api/bbs/projects/1/drawings/from-register", json={"revision_ids": [other]})
        self.assertEqual(r.status_code, 404)
        pdf_id = self._register(1, "ST-103", b"%PDF-1.4", fmt="PDF")
        r = self.client.post("/api/bbs/projects/1/drawings/from-register", json={"revision_ids": [pdf_id]})
        self.assertEqual(r.status_code, 422)

    def test_deleted_register_drawings_are_not_offered(self):
        # project 2, so the register listing in test_pick_from_register stays as it expects
        from app.services import drawing_service
        r0 = self._register(2, "ST-501", beam_dxf(mark="B-50"), rev_no=0, name="ST-501.dxf")
        r1 = self._register(2, "ST-501", beam_dxf(mark="B-51"), rev_no=1, name="ST-501-R1.dxf")
        gone = self._register(2, "ST-502", beam_dxf(mark="B-52"), name="ST-502.dxf")
        r = self.client.post("/api/bbs/projects/2/drawings/from-register", json={"revision_ids": [r1]})
        self.assertEqual(r.status_code, 201, r.text)
        bbs_drawing = r.json()[0]["id"]

        with self.Session() as s:
            drawing_service.delete_revision(s, r1, "Tester")
            drawing_service.delete_drawing(s, s.get(DrawingRevision, gone).drawing_id, "Tester")
        offered = {x["revision_id"] for x in self.client.get("/api/bbs/projects/2/register-drawings").json()}
        self.assertIn(r0, offered)
        self.assertFalse(offered & {r1, gone})
        for rid in (r1, gone):
            r = self.client.post("/api/bbs/projects/2/drawings/from-register", json={"revision_ids": [rid]})
            self.assertEqual(r.status_code, 404)
        # the BBS drawing read from the deleted revision is kept: it has its own copy of the file
        kept = {d["id"]: d for d in self.client.get("/api/bbs/projects/2/drawings").json()}
        self.assertEqual(kept[bbs_drawing]["drawing_revision_id"], r1)


class ConverterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dwg_version(self):
        p = self.tmp / "a.dwg"
        p.write_bytes(b"AC1032rest")
        self.assertEqual(convert.dwg_version(p), "2018")

    def test_oda_is_used_with_its_cli_arguments(self):
        fake = self.tmp / "ODAFileConverter"
        fake.write_text(textwrap.dedent(f"""\
            #!{sys.executable}
            import sys, pathlib
            src, out, ver, typ, rec, audit, flt = sys.argv[1:8]
            assert (ver, typ, rec, audit, flt) == ("ACAD2018", "DXF", "0", "1", "*.DWG"), sys.argv
            for f in pathlib.Path(src).iterdir():
                (pathlib.Path(out) / (f.stem + ".dxf")).write_text("0\\nEOF\\n")
            """))
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        src = self.tmp / "plan.dwg"
        src.write_bytes(b"AC1032")
        env = {"ODA_CONVERTER": str(fake), "ODA_CONVERTER_VERSION": "27.10", "DISPLAY": ":0"}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            out, name, version = convert.to_dxf(src, self.tmp)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.assertEqual((out.name, name, version), ("plan.dxf", "ODAFileConverter", "27.10"))


if __name__ == "__main__":
    unittest.main()
