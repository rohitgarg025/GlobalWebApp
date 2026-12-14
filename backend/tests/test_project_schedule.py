"""Project schedule API: bulk grid saves, link types, progress, revisions, Excel import.

Run: python -m unittest discover -s tests
"""
import shutil
import tempfile
import unittest
from datetime import date, datetime
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser, Project, QsFloor
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.modules import MODULE_PROJECT_SCHEDULE
from app.services.schedule_import import parse_date, parse_duration, parse_predecessors

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        engine = create_engine(f"sqlite:///{cls.tmp}/test.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)
        with cls.Session() as s:
            # role 1 is the global admin role, so project access checks pass; the module is faked below
            s.add(AuthRole(id=1, name="admin", modules="[]", is_system=True))
            s.commit()

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        user = AuthUser(id=1, email="tester@example.com", display_name="Tester", role_id=1)
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_PROJECT_SCHEDULE]
        cls.client = TestClient(app)
        cls.next_project = 1

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        pid = type(self).next_project
        type(self).next_project += 1
        with self.Session() as s:
            s.add(Project(id=pid, name=f"Project {pid}"))
            s.add(QsFloor(id=pid * 10, project_id=pid, name="Ground Floor", display_order=0))
            s.commit()
        self.pid = pid
        self.base = f"/api/project-schedule/projects/{pid}"

    # helpers -------------------------------------------------------------

    def bulk(self, upserts=(), deletes=(), order=None, status=200):
        r = self.client.post(f"{self.base}/schedule/bulk", json={
            "upserts": list(upserts), "deletes": list(deletes), "order": order,
        })
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    @staticmethod
    def by_name(data):
        return {a["name"]: a for a in data["activities"]}

    # bulk save -----------------------------------------------------------

    def test_bulk_creates_tree_and_links_in_one_call(self):
        data = self.bulk([
            {"ref": "t1", "row_type": "group", "name": "Substructure"},
            {"ref": "t2", "name": "Excavation", "parent_ref": "t1", "duration_days": 10,
             "start_date": "2026-01-01", "quantity": 1200, "unit": "cum"},
            {"ref": "t3", "name": "PCC", "parent_ref": "t1", "duration_days": 4,
             "predecessors": [{"ref": "t2"}]},
            {"ref": "t4", "name": "Footing", "parent_ref": "t1", "duration_days": 5,
             "predecessors": [{"ref": "t3", "type": "SS", "lag": 2}]},
        ], order=["t1", "t2", "t3", "t4"])
        rows = self.by_name(data)
        self.assertEqual(set(data["id_map"]), {"t1", "t2", "t3", "t4"})
        self.assertEqual(rows["Excavation"]["unit"], "CUM")
        self.assertEqual(rows["PCC"]["start_date"], "2026-01-11")  # FS: day after finish
        self.assertEqual(rows["Footing"]["start_date"], "2026-01-13")  # SS+2
        self.assertEqual(rows["Footing"]["predecessors"][0]["code"], rows["PCC"]["code"])
        self.assertEqual(rows["Substructure"]["start_date"], "2026-01-01")
        self.assertEqual(rows["Substructure"]["finish_date"], "2026-01-17")
        self.assertEqual(rows["PCC"]["parent_id"], rows["Substructure"]["id"])
        self.assertTrue(rows["Substructure"]["code"].startswith("G"))

    def test_link_types_and_lag(self):
        data = self.bulk([
            {"ref": "a", "name": "A", "duration_days": 10, "start_date": "2026-03-01"},
            {"ref": "ff", "name": "FF", "duration_days": 3, "predecessors": [{"ref": "a", "type": "FF"}]},
            {"ref": "sf", "name": "SF", "duration_days": 2, "predecessors": [{"ref": "a", "type": "SF"}]},
            {"ref": "lag", "name": "LAG", "duration_days": 1, "predecessors": [{"ref": "a", "lag": -2}]},
            {"ref": "two", "name": "TWO", "duration_days": 1,
             "predecessors": [{"ref": "a"}, {"ref": "ff", "lag": 5}]},
            {"ref": "m", "name": "MILESTONE", "duration_days": 0, "predecessors": [{"ref": "a"}]},
            {"ref": "after_m", "name": "AFTER_M", "duration_days": 1, "predecessors": [{"ref": "m"}]},
        ])
        rows = self.by_name(data)
        self.assertEqual(rows["FF"]["finish_date"], "2026-03-10")
        self.assertEqual(rows["SF"]["finish_date"], "2026-02-28")
        self.assertEqual(rows["LAG"]["start_date"], "2026-03-09")
        self.assertEqual(rows["TWO"]["start_date"], "2026-03-16")  # the later of two links
        self.assertEqual(len(rows["TWO"]["predecessors"]), 2)
        self.assertEqual(rows["MILESTONE"]["start_date"], rows["MILESTONE"]["finish_date"])
        self.assertEqual(rows["AFTER_M"]["start_date"], rows["MILESTONE"]["finish_date"])

    def test_relaxed_rows_get_defaults(self):
        data = self.bulk([{"ref": "t1", "name": "Only a name"}])
        row = data["activities"][0]
        self.assertEqual(row["duration_days"], 1)
        self.assertIsNone(row["floor_id"])
        self.assertEqual(row["start_date"], date.today().isoformat())

    def test_errors_point_at_the_row_and_save_nothing(self):
        r = self.client.post(f"{self.base}/schedule/bulk", json={"upserts": [
            {"ref": "t1", "name": "Good", "duration_days": 2},
            {"ref": "t2", "name": "", "duration_days": 2},
        ]})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["detail"]["errors"][0]["ref"], "t2")
        self.assertEqual(self.client.get(f"{self.base}/schedule").json()["activities"], [])

    def test_cycle_names_the_codes(self):
        data = self.bulk([{"ref": "a", "name": "A"}, {"ref": "b", "name": "B", "predecessors": [{"ref": "a"}]}])
        rows = self.by_name(data)
        r = self.client.post(f"{self.base}/schedule/bulk", json={"upserts": [
            {"ref": str(rows["A"]["id"]), "name": "A", "predecessors": [{"ref": str(rows["B"]["id"])}]},
        ]})
        self.assertEqual(r.status_code, 400)
        self.assertIn(rows["A"]["code"], r.json()["detail"])

    def test_indent_turns_row_into_group_and_type_change_rules(self):
        data = self.bulk([{"ref": "a", "name": "Block A"}, {"ref": "b", "name": "Slab"}])
        rows = self.by_name(data)
        a, b = str(rows["Block A"]["id"]), str(rows["Slab"]["id"])
        # Indenting Slab under an activity without also making it a group is refused.
        r = self.client.post(f"{self.base}/schedule/bulk", json={"upserts": [
            {"ref": b, "name": "Slab", "parent_ref": a}]})
        self.assertEqual(r.status_code, 422)
        data = self.bulk([{"ref": a, "name": "Block A", "row_type": "group"},
                          {"ref": b, "name": "Slab", "parent_ref": a}])
        rows = self.by_name(data)
        self.assertEqual(rows["Block A"]["row_type"], "group")
        self.assertTrue(rows["Block A"]["code"].startswith("G"))

    def test_delete_drops_links_and_lifts_children(self):
        data = self.bulk([
            {"ref": "g", "row_type": "group", "name": "G"},
            {"ref": "a", "name": "A", "parent_ref": "g", "start_date": "2026-01-01", "duration_days": 3},
            {"ref": "b", "name": "B", "parent_ref": "g", "predecessors": [{"ref": "a"}]},
        ])
        rows = self.by_name(data)
        data = self.bulk(deletes=[rows["G"]["id"], rows["A"]["id"]])
        rows = self.by_name(data)
        self.assertEqual(list(rows), ["B"])
        self.assertIsNone(rows["B"]["parent_id"])
        self.assertEqual(rows["B"]["predecessors"], [])
        self.assertEqual(rows["B"]["start_date"], "2026-01-04")  # kept where it was

    # progress ------------------------------------------------------------

    def test_progress_by_percent_or_quantity_and_rollup(self):
        data = self.bulk([
            {"ref": "g", "row_type": "group", "name": "G"},
            {"ref": "a", "name": "A", "parent_ref": "g", "start_date": "2026-01-01",
             "duration_days": 10, "quantity": 200},
            {"ref": "b", "name": "B", "parent_ref": "g", "start_date": "2026-01-01",
             "duration_days": 30},
        ])
        rows = self.by_name(data)
        a, b = rows["A"]["id"], rows["B"]["id"]
        r = self.client.post(f"{self.base}/progress", json={"as_of_date": "2026-01-05", "entries": [
            {"activity_id": a, "qty_done": 50},
            {"activity_id": b, "percent_complete": 20},
        ]})
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.by_name(r.json())
        self.assertEqual(rows["A"]["percent_complete"], 25)
        self.assertEqual(rows["B"]["qty_done"], None)
        self.assertEqual(rows["A"]["actual_start"], "2026-01-01")
        self.assertEqual(rows["G"]["percent_complete"], round((10 * 25 + 30 * 20) / 40, 1))
        # Finishing sets actual finish and the bar follows it.
        r = self.client.post(f"{self.base}/progress", json={"as_of_date": "2026-01-08", "entries": [
            {"activity_id": a, "percent_complete": 100}]})
        rows = self.by_name(r.json())
        self.assertEqual(rows["A"]["qty_done"], 200)
        self.assertEqual(rows["A"]["actual_finish"], "2026-01-08")
        self.assertEqual(rows["A"]["finish_date"], "2026-01-08")
        hist = self.client.get(f"/api/project-schedule/activities/{a}/progress").json()
        self.assertEqual([h["percent_complete"] for h in hist], [25, 100])
        # Quantity without a planned quantity is refused.
        r = self.client.post(f"{self.base}/progress", json={"as_of_date": "2026-01-08", "entries": [
            {"activity_id": b, "qty_done": 5}]})
        self.assertEqual(r.status_code, 422)
        # Activities with progress cannot be deleted.
        r = self.client.post(f"{self.base}/schedule/bulk", json={"deletes": [a]})
        self.assertEqual(r.status_code, 409)

    # revisions -----------------------------------------------------------

    def test_baseline_lock_revise_publish_discard(self):
        data = self.bulk([{"ref": "a", "name": "A", "start_date": "2026-01-01", "duration_days": 5}])
        aid = str(data["activities"][0]["id"])
        rev = lambda action, reason=None: self.client.post(  # noqa: E731
            f"{self.base}/schedule/revisions", json={"action": action, "reason": reason})

        data = rev("freeze_baseline").json()
        self.assertTrue(data["state"]["locked"])
        self.assertEqual(data["compare"]["rev_no"], 0)
        self.bulk([{"ref": aid, "name": "A", "duration_days": 9}], status=409)

        self.assertEqual(rev("start_revision").status_code, 200)
        data = self.bulk([{"ref": aid, "name": "A", "duration_days": 9},
                          {"ref": "t1", "name": "New"}])
        self.assertEqual(data["activities"][0]["variance_days"], 4)
        self.assertEqual(rev("publish").status_code, 422)  # reason required
        data = rev("publish", "Client added scope").json()
        self.assertTrue(data["state"]["locked"])
        self.assertEqual(data["state"]["current_rev_no"], 1)

        rev("start_revision")
        self.bulk([{"ref": aid, "name": "A renamed", "duration_days": 20}], deletes=[])
        data = rev("discard").json()
        rows = self.by_name(data)
        self.assertEqual(rows["A"]["duration_days"], 9)
        self.assertIn("New", rows)
        self.assertEqual([r["rev_no"] for r in data["state"]["revisions"]], [0, 1])

        rev0 = data["state"]["revisions"][0]["id"]
        old = self.client.get(f"{self.base}/schedule/revisions/{rev0}").json()
        self.assertEqual([a["name"] for a in old["activities"]], ["A"])
        self.assertEqual(old["activities"][0]["duration_days"], 5)

    # import / export -----------------------------------------------------

    def upload(self, wb, mode="append", preview=False):
        buf = BytesIO()
        wb.save(buf)
        url = f"{self.base}/schedule/import/{'preview' if preview else 'commit'}"
        data = {} if preview else {"mode": mode}
        return self.client.post(url, files={"file": ("s.xlsx", buf.getvalue(), XLSX)}, data=data)

    def test_import_wbs_file(self):
        wb = load_workbook(BytesIO(self.client.get("/api/project-schedule/schedule/import/template").content))
        prev = self.upload(wb, preview=True).json()
        self.assertEqual(prev["total_rows"], 6)
        self.assertEqual(prev["groups"], 2)
        r = self.upload(wb)
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.by_name(r.json())
        self.assertEqual(rows["Excavation"]["parent_id"], rows["Substructure"]["id"])
        self.assertEqual(rows["PCC"]["predecessors"][0]["id"], rows["Excavation"]["id"])
        self.assertEqual(rows["Footing RCC"]["predecessors"][0]["type"], "SS")
        self.assertEqual(rows["Footing RCC"]["predecessors"][0]["lag"], 2)
        self.assertEqual(rows["Ground floor slab"]["floor_name"], "Ground Floor")
        self.assertEqual(rows["Ground floor slab"]["parent_id"], rows["Superstructure"]["id"])

    def test_import_ms_project_outline_level(self):
        wb = Workbook()
        ws = wb.active
        ws.append(["ID", "Task Name", "Duration", "Start", "Finish", "Predecessors", "Outline Level"])
        ws.append([1, "Tower", "25 days", datetime(2026, 2, 2), datetime(2026, 2, 26), None, 1])
        ws.append([2, "Columns", "10 days", "Mon 02/02/26", "Wed 11/02/26", None, 2])
        ws.append([3, "Slab", "2 wks", None, None, "2FS+1 day", 2])
        ws.append([4, "Handover", "0 days", None, None, "3", 1])
        r = self.upload(wb)
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.by_name(r.json())
        self.assertEqual(rows["Tower"]["row_type"], "group")
        self.assertEqual(rows["Columns"]["start_date"], "2026-02-02")
        self.assertEqual(rows["Slab"]["duration_days"], 14)
        self.assertEqual(rows["Slab"]["start_date"], "2026-02-13")
        self.assertEqual(rows["Handover"]["duration_days"], 0)
        self.assertIsNone(rows["Handover"]["parent_id"])

    def test_import_flat_file_with_indent(self):
        wb = Workbook()
        ws = wb.active
        ws.append(["Activity", "Days", "Start Date"])
        ws.append(["Finishes", None, None])
        ws.append(["    Plaster", 6, "05/03/2026"])
        ws.append(["    Paint", "4d", "15-Mar-26"])
        rows = self.by_name(self.upload(wb).json())
        self.assertEqual(rows["Plaster"]["parent_id"], rows["Finishes"]["id"])
        self.assertEqual(rows["Plaster"]["start_date"], "2026-03-05")
        self.assertEqual(rows["Paint"]["start_date"], "2026-03-15")

    def test_export_then_update_import_round_trip(self):
        self.bulk([
            {"ref": "g", "row_type": "group", "name": "Block"},
            {"ref": "a", "name": "Walls", "parent_ref": "g", "start_date": "2026-04-01", "duration_days": 5},
            {"ref": "b", "name": "Roof", "parent_ref": "g", "duration_days": 3,
             "predecessors": [{"ref": "a", "type": "SS", "lag": 2}]},
        ], order=["g", "a", "b"])
        exported = self.client.get(f"{self.base}/schedule/export")
        self.assertEqual(exported.status_code, 200)
        wb = load_workbook(BytesIO(exported.content))
        ws = wb.active
        for row in ws.iter_rows(min_row=6):
            if row[4].value == "Roof":
                row[5].value = 8  # change Days in Excel
        r = self.upload(wb, mode="update")
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.by_name(r.json())
        self.assertEqual(len(rows), 3)  # matched by ID, nothing duplicated
        self.assertEqual(rows["Roof"]["duration_days"], 8)
        self.assertEqual(rows["Roof"]["predecessors"][0]["type"], "SS")
        self.assertEqual(rows["Roof"]["parent_id"], rows["Block"]["id"])

    def test_parsers(self):
        self.assertEqual(parse_predecessors("3FS+2 days, A007ss, 5FF-1"), [
            {"ref": "3", "type": "FS", "lag": 2},
            {"ref": "A007", "type": "SS", "lag": 0},
            {"ref": "5", "type": "FF", "lag": -1},
        ])
        self.assertEqual(parse_duration("2w"), 14)
        self.assertEqual(parse_duration("10 edays"), 10)
        self.assertEqual(parse_date("Tue 03/03/26"), date(2026, 3, 3))
        self.assertEqual(parse_date("15 Jan 2026"), date(2026, 1, 15))
        self.assertEqual(parse_date(46000), date(2025, 12, 9))


if __name__ == "__main__":
    unittest.main()
