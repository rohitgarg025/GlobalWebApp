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
            s.add_all([Project(id=1, name="Tower A"), Project(id=2, name="Tower B")])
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
        def send(system, content, schema, max_tokens):
            self.calls.append({"system": system, "content": content, "schema": schema})
            return FakeMessage(data, stop)
        llm._send = send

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
        self.assertIn("Read, don't calculate", call["system"])
        self.assertEqual(call["content"][0]["type"], "image")
        sent = json.loads(call["content"][1]["text"])
        self.assertIn(h["bars"], {i["h"] for i in sent["items"]})
        self.assertIn("16Φ@200 C/C BOTTOM BOTH WAYS", {i["t"] for i in sent["items"]})
        # member linked with code normalised; the wrong-role group was rejected and reported
        members = self.client.get("/api/bbs/projects/1/members").json()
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
        # general notes → suggested settings an admin can apply
        note = next(w for w in d["warnings"] if w["code"] == "notes")
        self.assertEqual(note["suggested_settings"]["steel_grade"], "Fe550D")
        self.assertEqual(note["suggested_settings"]["lap_rule"]["table"], {"M30": 50})
        r = self.client.post(f"/api/bbs/drawings/{d['id']}/apply-notes")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settings"]["concrete_grade"], "M30")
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
        self.assertIn("cited nothing on the sheet", warns)

    def test_falls_back_to_rules_when_claude_fails(self):
        data, h = pedestal_sheet("fails")

        def send(*a):
            raise llm.LlmError("Claude isn't configured on the server (ANTHROPIC_API_KEY is not set).")
        llm._send = send
        d = self.upload(2, "c.dxf", data)
        self.assertEqual(d["status"], "done")
        self.assertIn("Not read by Claude", " ".join(w["message"] for w in d["warnings"]))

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
