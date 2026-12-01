"""Claude drawing reader: prompt contents, validation of Claude's answer, linking to members,
caching, cost logging and budget — with a stand-in for the API call (no network).

Run: python -m unittest discover -s tests
"""
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import ezdxf
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401
from app.db import database
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser, BbsLlmCall, Project
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.bbs import ai_reader, llm, tasks
from app.services.modules import MODULE_BBS


def pedestal_sheet(tag: str = "") -> tuple[bytes, dict]:
    """A made-up pedestal detail with general notes; returns DXF bytes and the handles of its texts."""
    doc = ezdxf.new(setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (4000, 0), (3500, -500), (500, -500)], close=True)
    h = {}
    for key, text, at in [("mark", "PEDESTAL P1 (4 NOS)", (0, 600)), ("size", "4000 X 4000", (1500, 300)),
                          ("drop", "DROP 500", (4200, -250)), ("bars", "16Φ@200 C/C BOTTOM BOTH WAYS", (1000, -700)),
                          ("raft", "RAFT 400 THK", (0, 200)),
                          ("notes", "NOTES: CONCRETE M30, STEEL Fe550D, COVER TO RAFT 50, LAP 50d FOR M30", (0, 1500)),
                          ("tag", f"SHEET {tag}", (0, 2000))]:
        h[key] = msp.add_text(text, dxfattribs={"insert": at, "height": 60}).dxf.handle
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode(), h


def answer(h: dict, cite: bool = True) -> dict:
    hs = lambda *k: [h[x] for x in k] if cite else ["XXXX"]
    return {
        "sheet_type": "footing_detail", "sheet_title": "Pedestal P1", "floor_level": "",
        "notes": {"concrete_grade": "M30", "concrete_grade_by_member": [], "steel_grade": "Fe 550D",
                  "covers": [{"member_type": "raft", "cover_mm": 50}], "lap_table": [{"grade": "M-30", "factor_d": 50}],
                  "other": [], "source_handles": [h["notes"]]},
        "members": [{
            "member_type": "pedestal", "member_code": "P-1", "floor_level": "", "count": 4,
            "geometry": [{"key": "size_x", "value_mm": 4000}, {"key": "size_y", "value_mm": 4000},
                         {"key": "raft_depth", "value_mm": 400}, {"key": "drop", "value_mm": 500}],
            "groups": [
                {"role": "bottom_x", "dia": 16, "values": [{"field": "spacing_mm", "value": 200}], "shape": "none",
                 "end_left": "none", "end_right": "none", "params": [], "alternate_cranked": False,
                 "description": "Bottom X",
                 "source_handles": hs("bars"), "confidence": 0.95},
                {"role": "bottom_y", "dia": 16, "values": [{"field": "spacing_mm", "value": 200}], "shape": "none",
                 "end_left": "none", "end_right": "none", "params": [], "alternate_cranked": False,
                 "description": "Bottom Y",
                 "source_handles": hs("bars"), "confidence": 0.95},
                {"role": "stirrup", "dia": 8, "values": [{"field": "spacing_mm", "value": 200}], "shape": "none",
                 "end_left": "none", "end_right": "none", "params": [], "alternate_cranked": False,
                 "description": "wrong role",
                 "source_handles": hs("bars"), "confidence": 0.9},
            ],
            "missing": [{"needs": "top pedestal height", "typical_sheet_types": ["section"]}],
            "source_handles": hs("mark", "size", "drop", "raft"), "confidence": 0.95}],
        "assumptions": ["Slope taken as 45°"],
    }


def framing_drawing(tag: str) -> tuple[bytes, dict]:
    """The case that read nothing on site: beam details far out in model space (survey-style
    coordinates), and a Layout1 with only a title block and a viewport whose window is given relative
    to its view target."""
    doc = ezdxf.new(setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    ox, oy = 4_600_000, -1_350_000
    msp.add_line((ox, oy), (ox + 6000, oy))
    h = {}
    for key, text, at in [("mark", "B-701A{300X600}", (0, 800)), ("top", "3-20# Cont.", (500, 400)),
                          ("extra", "+2-16# Extra", (3000, 400)),
                          ("links", "{\\fTimes New Roman|b0|i0|c0|p18;#8@150C/C}", (2000, -300)),
                          ("tag", f"PART {tag}", (0, 1200))]:
        h[key] = msp.add_text(text, dxfattribs={"insert": (ox + at[0], oy + at[1]), "height": 100}).dxf.handle
    lay = doc.layouts.get("Layout1")
    h["title"] = lay.add_text(f"BASEMENT-1 FLOOR FRAMING PLAN {tag}", dxfattribs={"insert": (300, 20), "height": 5}).dxf.handle
    target = (4_000_000, -1_500_000, 0)
    vp = lay.add_viewport(center=(200, 150), size=(300, 200),
                          view_center_point=(ox + 3000 - target[0], oy + 300 - target[1]), view_height=4000)
    vp.dxf.view_target_point = target
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode(), h


def beam_answer(h: dict, spacing: int = 150) -> dict:
    return {
        "sheet_type": "beam_elevation", "sheet_title": "Beam details", "floor_level": "B1",
        "notes": {"concrete_grade": "", "concrete_grade_by_member": [], "steel_grade": "", "covers": [],
                  "lap_table": [], "other": [], "source_handles": []},
        "members": [{
            "member_type": "beam", "member_code": "B-701A", "floor_level": "B1", "count": 1,
            "geometry": [{"key": "width", "value_mm": 300, "basis": ""}, {"key": "depth", "value_mm": 600, "basis": ""}],
            "groups": [{"role": "stirrup", "dia": 8, "values": [{"field": "spacing_mm", "value": spacing},
                                                                {"field": "legs", "value": 2}],
                        "shape": "none", "end_left": "none", "end_right": "none", "params": [],
                        "alternate_cranked": False, "description": "links", "assumed_basis": "",
                        "source_handles": [h["links"]],
                        "confidence": 0.95}],
            "missing": [], "source_handles": [h["mark"]], "confidence": 0.95}],
        "assumptions": [],
    }


TITLE_ONLY = {"sheet_type": "general_notes", "sheet_title": "Framing plan", "floor_level": "B1",
              "notes": {"concrete_grade": "", "concrete_grade_by_member": [], "steel_grade": "", "covers": [],
                        "lap_table": [], "other": [], "source_handles": []},
              "members": [], "assumptions": []}


class FakeMessage:
    def __init__(self, data, stop="end_turn"):
        self.content = [SimpleNamespace(type="text", text=json.dumps(data))]
        self.stop_reason = stop
        self.usage = SimpleNamespace(input_tokens=20000, output_tokens=5000, cache_read_input_tokens=0)
        self.model = "claude-opus-5-5"


class ReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._env = {k: os.environ.get(k) for k in ("BBS_DIR", "BBS_LLM_MONTHLY_BUDGET_USD")}
        os.environ["BBS_DIR"] = str(Path(cls.tmp) / "files")
        os.environ["BBS_LLM_MONTHLY_BUDGET_USD"] = "100"
        engine = create_engine(f"sqlite:///{cls.tmp}/t.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)
        cls._sl, database.SessionLocal = database.SessionLocal, cls.Session
        cls._eager, tasks.EAGER = tasks.EAGER, True
        cls._send = llm._send

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        with cls.Session() as s:
            s.add(AuthRole(id=1, name="admin", modules="[]", is_system=True))
            s.add(AuthUser(id=1, email="a@example.com", display_name="Admin", role_id=1))
            s.add_all([Project(id=1, name="Tower A"), Project(id=2, name="Tower B"), Project(id=3, name="Tower C"), Project(id=4, name="Tower D"),
                       Project(id=5, name="Tower E"),
                       Project(id=6, name="Tower F"),
                       Project(id=7, name="Tower G"),
                       Project(id=8, name="Tower H")])
            s.commit()
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: AuthUser(id=1, email="a@example.com",
                                                                     display_name="Admin", role_id=1)
        app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_BBS]
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        database.SessionLocal = cls._sl
        tasks.EAGER = cls._eager
        llm._send = cls._send
        for k, v in cls._env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.calls = []

    def fake(self, data, stop="end_turn"):
        def send(system, content, schema, max_tokens, model_id=None):
            self.calls.append({"system": system, "content": content, "schema": schema})
            return FakeMessage(data, stop)
        llm._send = send

    def members(self, project):
        from app.db.models import BbsMember
        from app.services.bbs import service
        with self.Session() as s:
            return [service.member_dict(s, m) for m in s.query(BbsMember).filter_by(project_id=project)]

    def bbs_run(self, run_id):
        from app.services.bbs import service
        with self.Session() as s:
            return service.run_dict(s, service.get_run(s, run_id))

    def upload(self, project, name, data):
        r = self.client.post(f"/api/bbs/projects/{project}/drawings", files=[("files", (name, data))])
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()[0]

    def test_claude_reads_members_and_notes(self):
        data, h = pedestal_sheet()
        self.fake(answer(h))
        d = self.upload(1, "pedestal.dxf", data)
        self.assertEqual(d["status"], "done", d)
        # what Claude was sent: the rules, a rendered image, and every text with its handle
        (call,) = self.calls
        self.assertIn("Don't calculate bars", call["system"])
        self.assertEqual(call["content"][0]["type"], "image")
        sent = json.loads(call["content"][1]["text"])
        self.assertIn(h["bars"], {i["h"] for i in sent["items"]})
        self.assertIn("16Φ@200 C/C BOTTOM BOTH WAYS", {i["t"] for i in sent["items"]})
        # member linked with code normalised; the wrong-role group was rejected and reported
        members = self.members(1)
        (m,) = members
        self.assertEqual((m["member_type"], m["member_code"], m["count"], m["source"]), ("pedestal", "P1", 4, "drawing"))
        self.assertEqual(m["status"], "partial")
        self.assertIn("top pedestal height", m["missing"][0]["needs"])
        full = self.client.get(f"/api/bbs/members/{m['id']}").json()
        roles = [g["role"] for g in full["spec"]["groups"]]
        self.assertEqual(roles, ["bottom_x", "bottom_y"])
        self.assertEqual(full["spec"]["groups"][0]["spacing_mm"], 200)
        fact = next(f for f in full["facts"] if f["fact_type"] != "geometry" and f["fact_type"] != "missing_info")
        self.assertEqual((fact["extractor"], fact["source_handles"]), ("llm", [h["bars"]]))
        warns = " ".join(w["message"] for w in d["warnings"])
        self.assertIn("isn't a pedestal bar group", warns)
        # the drawing's own general notes are its specs: no project settings involved
        res = self.client.get(f"/api/bbs/drawings/{d['id']}/result").json()
        specs = {x["item"]: x for x in res["specs"]}
        self.assertEqual((specs["Concrete grade"]["value"], specs["Concrete grade"]["source"]), ("M30", "drawing"))
        self.assertEqual(specs["Steel grade"]["value"], "Fe550D")
        self.assertEqual(specs["Lap length"]["value"], "M30: 50d")
        self.assertEqual((specs["Clear cover, pedestals"]["source"]), "default")   # notes give the raft cover only
        self.assertIn("IS 456", specs["Clear cover, pedestals"]["basis"])
        # cost is logged per drawing: 20k in × $4 + 5k out × $20 per million
        self.assertEqual(d["claude"]["cost_usd"], 0.18)

    def test_same_sheet_is_not_paid_for_twice(self):
        data, h = pedestal_sheet("twice")
        self.fake(answer(h))
        self.upload(2, "a.dxf", data)
        # the same sheet in another file (e.g. re-saved): Claude's earlier answer is reused
        self.upload(2, "a-copy.dxf", data + b"\n")
        self.assertEqual(len(self.calls), 1)
        with self.Session() as s:
            self.assertEqual(s.query(BbsLlmCall).filter_by(project_id=2, status="ok").count(), 1)
            self.assertEqual(s.query(BbsLlmCall).filter_by(project_id=2, status="cached").count(), 1)

    def test_untraceable_values_are_rejected(self):
        data, h = pedestal_sheet("untraceable")
        self.fake(answer(h, cite=False))
        d = self.upload(2, "b.dxf", data)
        warns = " ".join(w["message"] for w in d["warnings"])
        self.assertIn("neither cited the drawing nor said how it was estimated", warns)

    def test_drawing_fails_clearly_when_claude_fails(self):
        data, h = pedestal_sheet("fails")

        def send(*a):
            raise llm.LlmError("Claude isn't configured on the server (ANTHROPIC_API_KEY is not set).")
        llm._send = send
        d = self.upload(2, "c.dxf", data)
        self.assertEqual(d["status"], "failed")
        self.assertIn("ANTHROPIC_API_KEY", d["error"])
        self.assertIn("Try again", d["error"])

    def test_budget_stops_calls(self):
        with self.Session() as s:
            s.add(BbsLlmCall(cache_key="x", purpose="read_sheet", model="m", prompt_version="p", cost_usd=1000))
            s.commit()
            try:
                with self.assertRaises(llm.LlmError) as e:
                    llm.read_json(s, purpose="t", prompt_version="p", system="s", text="new", image_png=None,
                                  schema={}, project_id=1, drawing_id=None)
                self.assertIn("budget", str(e.exception))
            finally:
                s.query(BbsLlmCall).filter_by(cache_key="x").delete()
                s.commit()

    def fake_by_space(self, model_answer):
        def send(system, content, schema, max_tokens, model_id=None):
            self.calls.append({"system": system, "content": content, "schema": schema})
            sent = json.loads(content[-1]["text"])
            return FakeMessage(model_answer if sent["space"] == "model" else TITLE_ONLY)
        llm._send = send

    def test_model_space_behind_a_viewport_is_read(self):
        data, h = framing_drawing("viewport")
        self.fake_by_space(beam_answer(h))
        d = self.upload(1, "framing.dxf", data)
        self.assertEqual(d["status"], "done", d)
        sent = [json.loads(c["content"][-1]["text"]) for c in self.calls]
        model = [x for x in sent if x["space"] == "model"]
        paper = [x for x in sent if x["space"] == "paper"]
        self.assertEqual(len(model), 1)
        texts = {i["t"] for i in model[0]["items"]}
        self.assertTrue({"3-20# Cont.", "+2-16# Extra", "#8@150C/C"} <= texts, texts)  # MTEXT codes stripped
        self.assertEqual([x["sheet"] for x in paper], ["Layout1"])
        self.assertEqual({i["h"] for i in paper[0]["items"]}, {h["title"]})
        self.assertIn("model space in 1 detail", " ".join(w["message"] for w in d["warnings"] if w["code"] == "read"))
        m = next(m for m in self.members(1) if m["member_code"] == "B701A")
        self.assertEqual((m["member_type"], m["floor_level"]), ("beam", "B1"))

    def test_read_again_replaces_the_earlier_read(self):
        data, h = framing_drawing("again")
        self.fake_by_space(beam_answer(h, 150))
        d = self.upload(3, "again.dxf", data)
        self.fake_by_space(beam_answer(h, 100))  # e.g. a better reading after a fix
        ai_reader.PROMPT_VERSION, old = "read-sheet-test", ai_reader.PROMPT_VERSION
        try:
            r = self.client.post(f"/api/bbs/drawings/{d['id']}/retry")
        finally:
            ai_reader.PROMPT_VERSION = old
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "done")
        m = next(m for m in self.members(3) if m["member_code"] == "B701A")
        self.assertNotEqual(m["status"], "conflict")
        full = self.client.get(f"/api/bbs/members/{m['id']}").json()
        self.assertEqual([g["spacing_mm"] for g in full["spec"]["groups"]], [100])

    def test_notes_first_then_parts_in_parallel_with_the_drawing_context(self):
        doc = ezdxf.new(setup=True)
        doc.header["$INSUNITS"] = 4
        msp = doc.modelspace()
        for k in range(6):   # six beam details far apart: six parts
            msp.add_text(f"B-{k + 1}{{300X600}} 3-20# Cont. ctx", dxfattribs={"insert": (k * 60000, 0), "height": 100})
            msp.add_text("#8@150C/C", dxfattribs={"insert": (k * 60000, -400), "height": 100})
        doc.layouts.get("Layout1").add_text("GENERAL NOTES: CONCRETE M35", dxfattribs={"insert": (10, 10), "height": 3})
        buf = io.StringIO()
        doc.write(buf)
        notes = {"concrete_grade": "M35", "concrete_grade_by_member": [], "steel_grade": "Fe500D", "covers": [],
                 "lap_table": [], "other": [], "source_handles": []}

        def send(system, content, schema, max_tokens, model_id=None):
            sent = json.loads(content[-1]["text"])
            self.calls.append(sent)
            return FakeMessage({**TITLE_ONLY, "notes": notes} if sent["space"] == "paper" else TITLE_ONLY)
        llm._send = send
        os.environ["BBS_LLM_PARALLEL"] = "3"
        try:
            d = self.upload(8, "parallel.dxf", buf.getvalue().encode())
        finally:
            os.environ.pop("BBS_LLM_PARALLEL", None)
        self.assertEqual(d["status"], "done", d)
        self.assertEqual(self.calls[0]["space"], "paper")                       # notes first
        model = [c for c in self.calls if c["space"] == "model"]
        self.assertEqual(len(model), 6)                                         # every part read
        for c in model:
            self.assertEqual(c["drawing_context"]["general_notes"]["concrete_grade"], "M35")

    def test_large_model_space_is_split_into_legible_parts(self):
        doc = ezdxf.new()
        msp = doc.modelspace()
        for k in range(300):   # 10 mm text over 10 m × 3 m: parts at most 3 m (300 text heights) a side
            msp.add_text(f"T{k}", dxfattribs={"insert": ((k * 37) % 10000, (k * 53) % 3000), "height": 10})
        parts, info = ai_reader.plan_parts(doc, 1.0)
        self.assertGreater(len(parts), 1)
        for p in parts:
            self.assertLessEqual(max(p.window[2] - p.window[0], p.window[3] - p.window[1]), 3000 + 1e-6)
        handles = [i["h"] for p in parts for i in p.items]
        self.assertEqual(len(handles), 300)
        self.assertEqual(len(set(handles)), 300)    # every text in exactly one part
        old, old_parts = ai_reader.MAX_ITEMS, ai_reader.MAX_PARTS
        try:   # and a crowded part is halved until it fits
            ai_reader.MAX_ITEMS, ai_reader.MAX_PARTS = 5, 1000
            parts, _ = ai_reader.plan_parts(doc, 1.0)
            self.assertTrue(all(len(p.items) <= 5 for p in parts))
            self.assertEqual(sum(len(p.items) for p in parts), 300)
        finally:
            ai_reader.MAX_ITEMS, ai_reader.MAX_PARTS = old, old_parts

    def test_multiline_texts_are_read(self):
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_mtext("\\pxqc;B-705A\\{230X800\\} \\P 200MM INV.", dxfattribs={"insert": (0, 0), "char_height": 250})
        msp.add_text("3-20# Cont.", dxfattribs={"insert": (0, 1000), "height": 250})
        texts = {i["t"]: i["ht"] for i in ai_reader._items(list(msp), 1.0, "model")}
        self.assertEqual(texts, {"B-705A{230X800} \n 200MM INV.": 250, "3-20# Cont.": 250})

    def test_wrong_units_header_is_caught(self):
        doc = ezdxf.new()
        doc.header["$INSUNITS"] = 1          # says inches, but drawn in mm
        msp = doc.modelspace()
        for k in range(20):
            msp.add_linear_dim(base=(0, 500 + k), p1=(k * 7000, 0), p2=(k * 7000 + 2400 + 100 * k, 0)).render()
            msp.add_text("B-1", dxfattribs={"insert": (k * 7000, 900), "height": 250})
        scale, note = ai_reader.drawing_scale_mm(doc)
        self.assertEqual(scale, 1.0)
        self.assertIn("drawn in mm", note)
        doc.header["$INSUNITS"] = 4          # correct header: nothing to say
        self.assertEqual(ai_reader.drawing_scale_mm(doc), (1.0, None))

    def test_text_codes_are_cleaned(self):
        self.assertEqual(ai_reader._norm("{\\fArial|b0|i0|c0|p18;#8@200C/C\\PB/W}"), "#8@200C/C\nB/W")
        self.assertEqual(ai_reader._norm("%%USECTION AT A-A"), "SECTION AT A-A")
        self.assertEqual(ai_reader._norm("4-16%%c"), "4-16Φ")
        self.assertEqual(ai_reader._norm("B-762A{450X600}"), "B-762A{450X600}")

    def fake_citing(self, make):
        """Claude stand-in that answers each part from what that part contains."""
        def send(system, content, schema, max_tokens, model_id=None):
            self.calls.append({"system": system, "content": content, "schema": schema})
            sent = json.loads(content[-1]["text"])
            return FakeMessage(make(sent) if sent["space"] == "model" else TITLE_ONLY)
        llm._send = send

    def test_estimates_are_used_flagged_and_a_draft_bbs_is_made(self):
        data, h = framing_drawing("estimate")

        def make(sent):
            a = beam_answer(h, 150)
            m = a["members"][0]
            # span and supports aren't dimensioned on the elevation: Claude estimates them from the grid
            m["geometry"] += [{"key": "clear_span", "value_mm": 5770, "basis": "grid 3-4 6000 less 2 x 115"},
                              {"key": "support_left", "value_mm": 230, "basis": "column C-26 size from plan"},
                              {"key": "support_right", "value_mm": 230, "basis": "column C-27 size from plan"}]
            m["groups"] += [
                {"role": "top", "dia": 20, "values": [{"field": "nos", "value": 3}], "shape": "none",
                 "end_left": "bend", "end_right": "bend", "params": [], "alternate_cranked": False,
                 "description": "3-20# Cont.", "assumed_basis": "", "source_handles": [h["top"]], "confidence": 0.95},
                {"role": "bottom", "dia": 16, "values": [{"field": "nos", "value": 3}], "shape": "none",
                 "end_left": "straight", "end_right": "straight", "params": [], "alternate_cranked": False,
                 "description": "bottom", "assumed_basis": "typical beam section on this sheet: 3-16# bottom",
                 "source_handles": [], "confidence": 0.7}]
            for g in m["geometry"]:
                g.setdefault("basis", "")
            return a

        self.fake_citing(make)
        d = self.upload(4, "estimate.dxf", data)
        self.assertEqual(d["status"], "done", d)
        m = next(m for m in self.members(4) if m["member_code"] == "B701A")
        self.assertEqual(m["status"], "ready", m)
        # the draft BBS exists without anyone pressing Generate
        bbs = d["bbs"]
        self.assertIsNotNone(bbs, d)
        self.assertEqual((bbs["status"], bbs["members"]), ("draft", 1))
        self.assertGreater(bbs["weight_kg"], 0)
        run = self.bbs_run(bbs['run_id'])
        self.assertTrue(run["title"].startswith("BBS – estimate"))
        codes = {(b["role"], f["code"]) for b in run["bars"] for f in b["flags"]}
        self.assertIn(("bottom", "assumed"), codes)                 # estimated group
        self.assertIn(("top", "assumed_geometry"), codes)           # every row of a member with an estimated size
        self.assertNotIn(("top", "assumed"), codes)                 # read groups aren't marked estimated
        self.assertGreater(bbs["assumed_rows"], 0)
        # those rows are open flags: the engineer checks them before the BBS can be approved
        self.assertEqual(bbs["flagged_rows"], bbs["assumed_rows"])
        # drawings in, Excel out: one workbook for the project, estimated rows shaded and listed
        from openpyxl import load_workbook
        r = self.client.post("/api/bbs/projects/4/bbs-xlsx")
        self.assertEqual(r.status_code, 200, r.text)
        wb = load_workbook(io.BytesIO(r.content))
        self.assertIn("To Check", wb.sheetnames)
        checks = [c.value for c in wb["To Check"]["E"] if c.value]
        self.assertTrue(any("grid 3-4" in str(v) for v in checks), checks)
        remarks = " ".join(str(c.value or "") for row in wb["BBS"].iter_rows() for c in row)
        self.assertIn("CHECK: Estimated, not read from the drawing", remarks)
        # reading again replaces the draft instead of adding another
        self.fake_citing(make)
        ai_reader.PROMPT_VERSION, old = "read-sheet-test2", ai_reader.PROMPT_VERSION
        try:
            again = self.client.post(f"/api/bbs/drawings/{d['id']}/retry").json()
        finally:
            ai_reader.PROMPT_VERSION = old
        self.assertEqual(again["bbs"]["status"], "draft")
        from app.db.models import BbsRun
        with self.Session() as s:
            drafts = s.query(BbsRun).filter(BbsRun.project_id == 4, BbsRun.title.like("BBS – estimate%")).count()
        self.assertEqual(drafts, 1)

    def test_a_member_seen_in_two_parts_is_merged_not_doubled(self):
        from app.services.bbs import drawings  # noqa: F401
        from app.db.models import BbsDrawing, BbsMember

        with self.Session() as s:
            d = BbsDrawing(project_id=2, filename="merge.dxf", sha256="merge", status="done")
            s.add(d)
            s.flush()
            group = {"role": "stirrup", "dia": 8, "values": [{"field": "spacing_mm", "value": 150}],
                     "shape": "none", "end_left": "none", "end_right": "none", "params": [],
                     "alternate_cranked": False, "description": "links", "assumed_basis": "",
                     "source_handles": ["A1"], "confidence": 0.95}
            base = {"member_type": "beam", "member_code": "B9", "floor_level": "", "count": 1, "missing": [],
                    "source_handles": ["A1"], "confidence": 0.95}
            part1 = {**base, "geometry": [{"key": "width", "value_mm": 300, "basis": ""}], "groups": [group]}
            part2 = {**base, "geometry": [{"key": "depth", "value_mm": 600, "basis": ""}],
                     "groups": [{**group, "description": "8# links @150", "source_handles": ["B1"]}]}
            warnings = []
            ids = ai_reader.link(s, d, [(part1, None, {"A1"}, 0), (part2, None, {"A1", "B1"}, 1)], "", warnings)
            m = s.get(BbsMember, ids[0])
            from app.services.bbs import service
            spec = service.member_spec(m, service._active_facts(s, m.id))
            self.assertEqual(spec.geometry, {"width": 300, "depth": 600})
            self.assertEqual([g.role for g in spec.groups], ["stirrup"])
            self.assertNotEqual(m.status, "conflict")
            s.rollback()

    def test_per_drawing_budget_stops_reading(self):
        data, h = framing_drawing("budget")
        self.fake_by_space(beam_answer(h))
        os.environ["BBS_LLM_DRAWING_BUDGET_USD"] = "0.1"   # one fake call costs USD 0.18
        try:
            d = self.upload(5, "budget.dxf", data)
        finally:
            os.environ.pop("BBS_LLM_DRAWING_BUDGET_USD", None)
        self.assertEqual(len(self.calls), 1)
        info = " ".join(w["message"] for w in d["warnings"] if w["code"] == "read")
        self.assertIn("limit USD 0.1 per drawing", info)
        # nothing complete yet: the download says so instead of giving an empty file
        r = self.client.post("/api/bbs/projects/5/bbs-xlsx")
        self.assertEqual(r.status_code, 409)

    def test_simple_screen_attention_list_and_issue(self):
        from app.services.modules import MODULE_BBS_APPROVE
        data, h = framing_drawing("attention")

        def make(sent):
            a = beam_answer(h, 150)
            m = a["members"][0]
            m["geometry"] += [{"key": "clear_span", "value_mm": 5770, "basis": "grid 3-4 6000 less 2 x 115"},
                              {"key": "support_left", "value_mm": 230, "basis": "column size"},
                              {"key": "support_right", "value_mm": 230, "basis": "column size"}]
            m["groups"].append({"role": "top", "dia": 20, "values": [{"field": "nos", "value": 3}], "shape": "none",
                                "end_left": "bend", "end_right": "bend", "params": [], "alternate_cranked": False,
                                "description": "top", "assumed_basis": "typical section: 3-20 top",
                                "source_handles": [], "confidence": 0.7})
            # a column shown on the plan only: nothing to schedule until its schedule is uploaded
            a["members"].append({"member_type": "column", "member_code": "C-26", "floor_level": "B1", "count": 1,
                                 "geometry": [], "groups": [], "source_handles": [h["mark"]], "confidence": 0.9,
                                 "missing": [{"needs": "column size and bars",
                                              "typical_sheet_types": ["column_schedule"]}]})
            return a

        self.fake_citing(make)
        self.upload(6, "attention.dxf", data)
        ov = self.client.get("/api/bbs/projects/6/result").json()
        self.assertGreater(ov["totals"]["weight_kg"], 0)
        self.assertEqual(ov["totals"]["members_ready"], 1)
        kinds = [i["kind"] for i in ov["attention"]]
        self.assertEqual(kinds.count("estimate"), 4, ov["attention"])   # 3 sizes + 1 bar group
        missing = next(i for i in ov["attention"] if i["kind"] == "missing")
        self.assertEqual(missing["member_codes"], ["C26"])
        self.assertIn("column schedule", missing["where"])
        span = next(i for i in ov["attention"] if i["action"].get("key") == "clear_span")
        self.assertIn("5770", span["text"])
        self.assertEqual(span["detail"], "grid 3-4 6000 less 2 x 115")

        # issuing needs approval rights and an empty list
        app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_BBS, MODULE_BBS_APPROVE]
        try:
            self.assertEqual(self.client.post("/api/bbs/projects/6/issue").status_code, 409)
            # answer every item: the span is corrected on site, the rest confirmed
            for i in ov["attention"]:
                if i["kind"] == "missing":
                    continue
                body = dict(i["action"])
                if body.get("key") == "clear_span":
                    body["value"] = 5800
                r = self.client.post(f"/api/bbs/members/{i['member_id']}/confirm", json=body)
                self.assertEqual(r.status_code, 200, r.text)
            ov = self.client.get("/api/bbs/projects/6/result").json()
            self.assertEqual(ov["to_check"], 0, ov["attention"])
            r = self.client.post("/api/bbs/projects/6/issue")
            self.assertEqual(r.status_code, 200, r.text)
            issued = r.json()["issued"]
            self.assertEqual(issued["revision"], 1)
            run = self.bbs_run(issued['run_id'])
            self.assertEqual(run["status"], "approved")
            top = next(b for b in run["bars"] if b["role"] == "top")
            self.assertEqual(top["params"]["B"], 230 + 5800 + 230 - 2 * 30)   # corrected span, 30 cover each end
            # the confirmed answers survive reading the drawing again
            self.fake_citing(make)
            ai_reader.PROMPT_VERSION, old = "read-sheet-test3", ai_reader.PROMPT_VERSION
            try:
                self.client.post(f"/api/bbs/drawings/{self.client.get('/api/bbs/projects/6/drawings').json()[0]['id']}/retry")
            finally:
                ai_reader.PROMPT_VERSION = old
            ov = self.client.get("/api/bbs/projects/6/result").json()
            left = [i for i in ov["attention"] if i["kind"] != "missing"]
            self.assertEqual([i["action"] for i in left], [{"kind": "fact", "fact_id": left[0]["action"]["fact_id"]}]
                             if left else [], left)
        finally:
            app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_BBS]

    def test_each_drawing_has_its_own_bbs_specs_and_excel(self):
        from openpyxl import load_workbook
        from app.db.models import BbsDrawing
        from app.services.modules import MODULE_BBS_APPROVE
        data, h = framing_drawing("own-specs")

        def make(sent):
            a = beam_answer(h, 150)
            m = a["members"][0]
            m["geometry"] += [{"key": "clear_span", "value_mm": 5770, "basis": "grid 3-4 less columns"},
                              {"key": "support_left", "value_mm": 230, "basis": ""},
                              {"key": "support_right", "value_mm": 230, "basis": ""}]
            return a

        # an earlier drawing of the project carries the general notes (M35, Fe550D, 40 cover to beams)
        with self.Session() as s:
            s.add(BbsDrawing(project_id=8, filename="GA-notes.dwg", sha256="ga-notes", status="done",
                             notes_json={"concrete_grade": "M35", "steel_grade": "Fe 550D",
                                         "covers": [{"member_type": "beam", "cover_mm": 40}]}))
            s.commit()
        self.fake_citing(make)
        d = self.upload(8, "beam-sheet.dxf", data)
        res = self.client.get(f"/api/bbs/drawings/{d['id']}/result").json()
        specs = {x["item"]: x for x in res["specs"]}
        self.assertEqual((specs["Concrete grade"]["value"], specs["Concrete grade"]["source"]), ("M35", "project"))
        self.assertIn("GA-notes.dwg", specs["Concrete grade"]["basis"])
        self.assertEqual(specs["Clear cover, beams"]["value"], "40 mm")
        self.assertEqual(specs["Lap length"]["source"], "default")
        self.assertEqual(res["totals"]["members_ready"], 1)
        self.assertEqual([m["member_code"] for m in res["members"]], ["B701A"])
        self.assertEqual([i["kind"] for i in res["attention"]], ["estimate"])
        # the drawing's Excel: calculated with those specs, which are listed with their source
        r = self.client.post(f"/api/bbs/drawings/{d['id']}/bbs-xlsx")
        self.assertEqual(r.status_code, 200, r.text)
        wb = load_workbook(io.BytesIO(r.content))
        self.assertEqual(wb.sheetnames[:2], ["Summary", "Specs & Assumptions"])
        rows = [[c.value for c in row] for row in wb["Specs & Assumptions"].iter_rows(min_row=6)]
        self.assertIn(["Concrete grade", "M35", "Other drawing of the project",
                       "general notes on GA-notes.dwg"], rows)
        self.assertTrue(any(r[2] == "ASSUMED (IS default)" for r in rows))
        top = next(b for b in self.bbs_run(d['bbs']['run_id'])["bars"]
                   if b["role"] == "stirrup")
        self.assertEqual(top["params"]["A"], 300 - 2 * 40 - 8)          # 40 cover from the notes, not 30
        # issue the drawing's BBS once its assumption is answered
        app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_BBS, MODULE_BBS_APPROVE]
        try:
            self.assertEqual(self.client.post(f"/api/bbs/drawings/{d['id']}/issue").status_code, 409)
            item = res["attention"][0]
            self.client.post(f"/api/bbs/members/{item['member_id']}/confirm", json=item["action"])
            r = self.client.post(f"/api/bbs/drawings/{d['id']}/issue")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["issued"]["revision"], 1)
            issued = self.client.get(f"/api/bbs/runs/{r.json()['issued']['run_id']}/export")
            self.assertIn("Specs & Assumptions", load_workbook(io.BytesIO(issued.content)).sheetnames)
        finally:
            app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_BBS]

    def test_choose_between_drawings(self):
        from app.db.models import BbsDrawing, BbsMember, BbsMemberFact
        from app.services.bbs import service
        with self.Session() as s:
            d1 = BbsDrawing(project_id=7, filename="GA.dwg", sha256="ga", status="done")
            d2 = BbsDrawing(project_id=7, filename="Details.dwg", sha256="det", status="done")
            m = BbsMember(project_id=7, member_type="beam", member_code="B77", floor_level="", source="drawing")
            s.add_all([d1, d2, m])
            s.flush()
            for d, depth in ((d1, 600), (d2, 750)):
                s.add(BbsMemberFact(member_id=m.id, fact_type="geometry", value_json={"width": 300, "depth": depth},
                                    source_drawing_id=d.id, extractor="llm", confidence=0.9))
            s.flush()
            service.refresh_status(s, m)
            s.commit()
            mid = m.id
        ov = self.client.get("/api/bbs/projects/7/result").json()
        item = next(i for i in ov["attention"] if i["kind"] == "conflict" and i["member_id"] == mid)
        self.assertIn("depth", item["text"])
        self.assertEqual(sorted(o["label"] for o in item["options"]), ["600 mm (GA.dwg)", "750 mm (Details.dwg)"])
        pick = next(o for o in item["options"] if o["label"].startswith("750"))
        r = self.client.post(f"/api/bbs/members/{mid}/choose", json=pick["choice"])
        self.assertEqual(r.status_code, 200, r.text)
        m = self.client.get(f"/api/bbs/members/{mid}").json()
        self.assertNotEqual(m["status"], "conflict")
        self.assertEqual(m["spec"]["geometry"]["depth"], 750)

    def test_details_stay_whole_and_nothing_is_lost(self):
        doc = ezdxf.new()
        msp = doc.modelspace()
        # two beam details far apart, each a mark with its callouts around it
        for bx in (0, 200000):
            for k, t in enumerate(["B-9{300X600}", "3-20# Cont.", "2-16# Cont.", "+2-16# Extra", "#8@150C/C"]):
                msp.add_text(t, dxfattribs={"insert": (bx + k * 700, (k % 2) * 900), "height": 100})
            msp.add_lwpolyline([(bx, 450), (bx + 6000, 450)], dxfattribs={"layer": "STEEL"})
        msp.add_lwpolyline([(0, 0), (900000, 0)], dxfattribs={"layer": "GRID"})   # not reinforcement
        parts, info = ai_reader.plan_parts(doc, 1.0, "cluster")
        model = [p for p in parts if p.window]
        self.assertEqual(len(model), 2)                                      # one call per detail
        for p in model:
            texts = {i["t"] for i in p.items if i.get("t")}
            self.assertTrue({"B-9{300X600}", "3-20# Cont.", "#8@150C/C"} <= texts, texts)
            (bar,) = [i for i in p.items if "bar" in i]
            self.assertEqual((bar["bar"]["layer"], bar["bar"]["segs_mm"]), ("STEEL", [6000]))
        handles = [i["h"] for p in model for i in p.items]
        self.assertEqual(len(handles), len(set(handles)))                    # nothing repeated
        self.assertEqual(len(handles), 12)                                   # 10 texts + 2 bars, none lost
        self.assertIn("2 drawn bars", info[0])

    def test_drawn_bar_legs_and_bends(self):
        legs, bends = ai_reader._poly_legs([(0, 600), (0, 0), (4000, 0), (4000, 600), (4030, 620)], 1.0)
        self.assertEqual((legs, bends), ([600, 4000, 600], [90, 90]))       # end chamfer noise dropped

    def test_fast_model_first_and_the_stronger_one_on_doubt(self):
        data, h = framing_drawing("tiered")
        used = []

        def send(system, content, schema, max_tokens, model_id=None):
            sent = json.loads(content[-1]["text"])
            used.append((sent["space"], model_id))
            if sent["space"] == "paper":
                msg = FakeMessage(TITLE_ONLY)
            else:
                a = beam_answer(h)
                a["members"][0]["confidence"] = 0.5 if model_id == "claude-sonnet-5-5" else 0.95
                msg = FakeMessage(a)
            msg.model = model_id      # the API reports the model that answered
            return msg
        llm._send = send
        d = self.upload(5, "tiered.dxf", data)
        self.assertEqual(d["status"], "done", d)
        self.assertEqual(used, [("paper", "claude-sonnet-5-5"), ("model", "claude-sonnet-5-5"),
                                ("model", "claude-opus-5-5")])
        self.assertIn("read again with claude-opus-5-5", " ".join(w["message"] for w in d["warnings"]))
        with self.Session() as s:
            models = [c.model for c in s.query(BbsLlmCall).filter_by(drawing_id=d["id"]).order_by(BbsLlmCall.id)]
        # each call is logged (and priced) with the model that made it
        self.assertEqual(models, ["claude-sonnet-5-5", "claude-sonnet-5-5", "claude-opus-5-5"])
        self.assertEqual(d["read_method"], "cluster")

    def test_method_is_chosen_at_upload_and_kept_by_read_again(self):
        data, h = framing_drawing("standard-method")
        self.fake_by_space(beam_answer(h))
        r = self.client.post("/api/bbs/projects/5/drawings", data={"method": "standard"},
                             files=[("files", ("std.dxf", data))])
        d = r.json()[0]
        self.assertEqual(d["read_method"], "standard")
        self.assertIn("model space in 1 part", " ".join(w["message"] for w in d["warnings"] if w["code"] == "read"))
        self.calls.clear()
        ai_reader.PROMPT_VERSION, old = "read-sheet-test-std", ai_reader.PROMPT_VERSION
        try:
            again = self.client.post(f"/api/bbs/drawings/{d['id']}/retry").json()
        finally:
            ai_reader.PROMPT_VERSION = old
        self.assertEqual(again["read_method"], "standard")
        self.assertTrue(self.calls)

    def test_schema_is_strict_and_covers_engine_vocabulary(self):
        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "object":
                    self.assertFalse(node.get("additionalProperties", True))
                    self.assertEqual(set(node["required"]), set(node["properties"]))
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(ai_reader.OUTPUT_SCHEMA)
        text = json.dumps(ai_reader.OUTPUT_SCHEMA)
        # the API allows at most 16 union / nullable parameters; this schema uses none
        self.assertNotIn("anyOf", text)
        self.assertNotIn('"null"', text)
        self.assertNotIn('"type": [', text)
        self.assertIn("pedestal", ai_reader.SYSTEM)
        self.assertIn("ring", ai_reader.ALL_ROLES)


if __name__ == "__main__":
    unittest.main()
