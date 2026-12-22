"""Create PQS: who may change what, totals feeding the Summary Sheet, and the version check.

Run: python -m unittest tests.test_qp_pqs
"""
import json
import shutil
import tempfile
import unittest
from unittest import mock
from datetime import date
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401
from app.db import database
from app.db.database import make_engine
from app.db.models import AuthRole, AuthUser, Project, ProjectMember, QpPlanValue
from app.services import qp_pqs_service as pqs
from app.services import quarterly_plan_service as qp


class PeriodTests(unittest.TestCase):
    def test_default_moves_to_next_quarter_in_its_last_month(self):
        self.assertEqual(pqs.default_period(date(2026, 11, 5)), (2026, 3))
        self.assertEqual(pqs.default_period(date(2026, 12, 18)), (2026, 4))
        self.assertEqual(pqs.default_period(date(2027, 3, 2)), (2027, 1))

    def test_period_info(self):
        info = pqs.period_info(2026, 3)
        self.assertEqual(info["title"], "Planned Quantity Sheet for Oct. Nov. & Dec.- 2026")
        self.assertEqual([m["name"] for m in info["months"]], ["October", "November", "December"])

    def test_items_leave_out_derived(self):
        keys = [o["key"] for o in pqs.item_options()]
        self.assertIn("brick_9", keys)
        self.assertNotIn("brick_total", keys)


TODAY = date(2026, 9, 1)  # before Q3 (Oct-Dec 2026) starts: its plan is open, no achieved month yet


class SheetTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(pqs, "_today", return_value=TODAY)
        patch.start()
        self.addCleanup(patch.stop)
        self.tmp = tempfile.mkdtemp()
        self._saved = database.engine, database.SessionLocal
        eng = make_engine(f"sqlite:///{Path(self.tmp) / 'pqs.db'}")
        database.engine, database.SessionLocal = eng, sessionmaker(bind=eng, autoflush=False)
        database.init_db()
        self.db = database.SessionLocal()
        guest = self.db.query(AuthRole).filter_by(name="guest").one()
        hq_role = self.db.query(AuthRole).filter_by(name="Head office").one()
        pm_role = self.db.query(AuthRole).filter_by(name="Project Manager").one()
        admin_role = self.db.query(AuthRole).filter_by(name="admin").one()
        self.hq = AuthUser(email="hq@x.test", role_id=hq_role.id)
        self.pm = AuthUser(email="pm@x.test", role_id=pm_role.id)
        self.viewer = AuthUser(email="v@x.test", role_id=guest.id)
        self.admin = AuthUser(email="a@x.test", role_id=admin_role.id)
        self.project = Project(name="JWC Commercial-4th")
        self.db.add_all([self.hq, self.pm, self.viewer, self.admin, self.project])
        self.db.flush()
        self.db.add(ProjectMember(project_id=self.project.id, user_id=self.pm.id, role="editor"))
        self.db.add(ProjectMember(project_id=self.project.id, user_id=self.viewer.id, role="viewer"))
        # head office stays on the work items even as a project editor
        self.db.add(ProjectMember(project_id=self.project.id, user_id=self.hq.id, role="editor"))
        self.db.commit()
        self.pid = self.project.id

    def tearDown(self):
        self.db.close()
        database.engine.dispose()
        database.engine, database.SessionLocal = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _save(self, user, body):
        return pqs.save_sheet(self.db, user, self.pid, 2026, 3, body)

    def _setup_blocks(self):
        return self._save(self.hq, {"version": None, "blocks": [{"item_key": "brick_9"}, {"item_key": "rcc"}]})

    def test_permissions(self):
        s = pqs.get_sheet(self.db, self.hq, self.pid, 2026, 3)
        self.assertTrue(s["permissions"]["edit_high"])
        self.assertFalse(s["permissions"]["edit_low"])
        s = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
        self.assertEqual(s["permissions"], {"edit_high": False, "edit_plan": True,
                                            "edit_achieved": [False, False, False], "edit_extras": True,
                                            "edit_low": True, "set_deadlines": False})
        s = pqs.get_sheet(self.db, self.admin, self.pid, 2026, 3)
        self.assertEqual(s["permissions"], {"edit_high": True, "edit_plan": True,
                                            "edit_achieved": [True, True, True], "edit_extras": True,
                                            "edit_low": True, "set_deadlines": True})
        with self.assertRaises(HTTPException) as e:
            self._save(self.viewer, {"version": None, "blocks": []})
        self.assertEqual(e.exception.status_code, 403)

    def test_head_office_sets_blocks_project_team_fills_rows(self):
        s = self._setup_blocks()
        self.assertEqual([b["item_key"] for b in s["blocks"]], ["brick_9", "rcc"])
        brick = s["blocks"][0]
        s = self._save(self.pm, {
            "version": s["version"],
            "total_area": 731361,
            "blocks": [
                # a block the project team tries to add is ignored
                {"item_key": "pcc", "rows": [{"description": "nope"}]},
                {"id": brick["id"], "item_key": "brick_9", "rows": [
                    {"description": "New lift 13 & 14 south side.", "plan": [1800, None, None],
                     "finish_date": "2026-10-10", "remarks": "wip"},
                    {"description": "Area services packing smoke shaft", "plan": [750]},
                    {"description": "South side fire stair balcony", "plan": [406.73]},
                ]},
            ],
        })
        self.assertEqual(s["total_area"], 731361)
        self.assertEqual([b["item_key"] for b in s["blocks"]], ["brick_9", "rcc"])
        self.assertEqual(len(s["blocks"][0]["rows"]), 3)
        self.assertEqual(s["blocks"][0]["rows"][0]["finish_date"], "2026-10-10")

        # head office reorders / removes blocks without touching the team's rows
        s = self._save(self.hq, {"version": s["version"], "blocks": [
            {"id": s["blocks"][0]["id"], "item_key": "brick_9", "rows": []},
        ]})
        self.assertEqual(len(s["blocks"]), 1)
        self.assertEqual(len(s["blocks"][0]["rows"]), 3)

    def test_totals_feed_summary(self):
        s = self._setup_blocks()
        b = s["blocks"]
        s = self._save(self.pm, {"version": s["version"], "blocks": [
            {"id": b[0]["id"], "rows": [{"description": "x", "plan": [1800, 100]},
                                        {"description": "y", "plan": [750]}]},
            {"id": b[1]["id"], "rows": [{"description": "z", "plan": [None, None, 40]}]},
        ]})
        with self._at(date(2026, 10, 20)):  # October achieved is open
            s["blocks"][0]["rows"][0]["achieved"] = [1500, None, None]
            self._save(self.pm, {"version": s["version"], "blocks": s["blocks"]})
        admin = self.db.query(AuthUser).filter_by(email="hq@x.test").one()
        data = qp.summary(self.db, admin, [self.pid], [3], [2026], today=date(2026, 12, 18))
        months = data["projects"][0]["plans"][0]["months"]
        self.assertEqual(months[0]["plan"]["brick_9"], 2550)
        self.assertEqual(months[0]["achieved"]["brick_9"], 1500)
        self.assertEqual(months[1]["plan"]["brick_9"], 100)
        self.assertEqual(months[2]["plan"]["rcc"], 40)
        self.assertEqual(months[0]["plan"]["brick_total"], 2550)

    def test_removed_block_is_cleared_from_summary(self):
        s = self._setup_blocks()
        b = s["blocks"]
        s = self._save(self.pm, {"version": s["version"], "blocks": [
            {"id": b[1]["id"], "rows": [{"description": "z", "plan": [40]}]},
        ]})
        self.assertEqual(self.db.query(QpPlanValue).filter_by(item_key="rcc").count(), 1)
        self._save(self.hq, {"version": s["version"], "blocks": [{"id": b[0]["id"], "item_key": "brick_9"}]})
        self.assertEqual(self.db.query(QpPlanValue).filter_by(item_key="rcc").count(), 0)

    def test_stale_version_is_refused(self):
        s = self._setup_blocks()
        self._save(self.pm, {"version": s["version"], "total_area": 1})
        with self.assertRaises(HTTPException) as e:
            self._save(self.pm, {"version": s["version"], "total_area": 2})
        self.assertEqual(e.exception.status_code, 409)

    def test_default_roles_are_seeded(self):
        hq = self.db.query(AuthRole).filter_by(name="Head office").one()
        pm = self.db.query(AuthRole).filter_by(name="Project Manager").one()
        self.assertTrue(hq.is_system and pm.is_system)
        self.assertEqual(set(json.loads(hq.modules)), {"quarterly_plan", "all_projects"})
        self.assertEqual(json.loads(pm.modules), ["quarterly_plan"])

    def test_existing_plan_data_opens_as_a_sheet(self):
        from app.db.models import QpPlan, QpPlanMonth
        plan = QpPlan(project_id=self.pid, fy_year=2026, quarter=3)
        self.db.add(plan)
        self.db.flush()
        m = QpPlanMonth(plan_id=plan.id, month="2026-11")
        self.db.add(m)
        self.db.flush()
        self.db.add(QpPlanValue(plan_month_id=m.id, item_key="rcc", planned_qty=40, achieved_qty=35))
        self.db.add(QpPlanValue(plan_month_id=m.id, item_key="brick_total", planned_qty=99))  # derived: skipped
        self.db.commit()
        s = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
        self.assertTrue(s["exists"])
        self.assertEqual([b["item_key"] for b in s["blocks"]], ["rcc"])
        row = s["blocks"][0]["rows"][0]
        self.assertEqual((row["description"], row["plan"], row["achieved"]),
                         (pqs.IMPORTED_ROW, [None, 40, None], [None, 35, None]))
        # opening it again doesn't import twice, and it can be updated
        s = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
        self.assertEqual(len(s["blocks"][0]["rows"]), 1)
        s["blocks"][0]["rows"][0]["plan"] = [10, 40, 5]
        s = self._save(self.pm, {"version": s["version"], "blocks": s["blocks"]})
        self.assertEqual(s["blocks"][0]["rows"][0]["plan"], [10, 40, 5])

    def test_sheet_date_is_kept_on_later_saves(self):
        from app.db.models import QpPqsSheet
        s = self._setup_blocks()
        self.assertEqual(s["sheet_date"], TODAY.isoformat())
        # pretend it was first saved on 25 Sep; a later save keeps that date
        self.db.query(QpPqsSheet).update({"created_on": date(2026, 9, 25)})
        self.db.commit()
        s = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
        s = self._save(self.pm, {"version": s["version"], "total_area": 731361})
        self.assertEqual(s["sheet_date"], "2026-09-25")
        # a quarter never saved shows today
        self.assertEqual(pqs.get_sheet(self.db, self.pm, self.pid, 2026, 4)["sheet_date"], TODAY.isoformat())

    # the planning lock ------------------------------------------------------------------

    def _planned(self):
        """Head office sets one work item, the project manager plans one row of it."""
        s = self._setup_blocks()
        return self._save(self.pm, {"version": s["version"], "blocks": [
            {"id": s["blocks"][0]["id"], "rows": [{"description": "Tower A", "plan": [10, 20, 30]}]}]})

    def _at(self, day):
        return mock.patch.object(pqs, "_today", return_value=day)

    def _try(self, user, s, blocks, status=403):
        with self.assertRaises(HTTPException) as e:
            self._save(user, {"version": s["version"], "blocks": blocks})
        self.db.rollback()
        self.assertEqual(e.exception.status_code, status)

    def test_default_deadlines(self):
        d = pqs.default_deadlines(2026, 3)  # Oct-Dec 2026
        self.assertEqual(d["plan"], date(2026, 9, 30))
        self.assertEqual(d["achieved"], [date(2026, 11, 7), date(2026, 12, 7), date(2027, 1, 7)])
        d = pqs.default_deadlines(2026, 4)  # Jan-Mar 2027
        self.assertEqual(d["plan"], date(2026, 12, 31))
        self.assertEqual(d["achieved"], [date(2027, 2, 7), date(2027, 3, 7), date(2027, 4, 7)])
        s = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
        self.assertEqual(s["deadlines"], {"plan": "2026-09-30",
                                          "achieved": ["2026-11-07", "2026-12-07", "2027-01-07"]})
        self.assertEqual(s["deadline_set"], {"plan": False, "achieved": [False, False, False]})

    def test_only_head_office_and_admin_set_deadlines(self):
        s = self._planned()
        self.assertFalse(s["permissions"]["set_deadlines"])
        body = {"plan": "2026-09-20", "achieved": [None, "2026-12-15", None]}
        s = self._save(self.pm, {"version": s["version"], "deadlines": body, "blocks": s["blocks"]})
        self.assertEqual(s["deadlines"]["plan"], "2026-09-30")  # ignored
        for user in (self.hq, self.admin):
            s = pqs.get_sheet(self.db, user, self.pid, 2026, 3)
            self.assertTrue(s["permissions"]["set_deadlines"])
            s = self._save(user, {"version": s["version"], "deadlines": body, "blocks": s["blocks"]})
            self.assertEqual(s["deadlines"], {"plan": "2026-09-20",
                                              "achieved": ["2026-11-07", "2026-12-15", "2027-01-07"]})
            self.assertEqual(s["deadline_set"], {"plan": True, "achieved": [False, True, False]})
        # back to the default, and an achieved deadline can't come before its month starts
        s = self._save(self.hq, {"version": s["version"], "deadlines": {"plan": None}, "blocks": s["blocks"]})
        self.assertEqual(s["deadlines"]["plan"], "2026-09-30")
        with self.assertRaises(HTTPException) as e:
            self._save(self.hq, {"version": s["version"], "deadlines": {"achieved": ["2026-09-30"]}})
        self.assertEqual(e.exception.status_code, 400)

    def test_planned_quantities_close_after_their_deadline(self):
        s = self._planned()
        bid = s["blocks"][0]["id"]
        with self._at(date(2026, 9, 30)):  # the deadline day is still open
            s = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
            self.assertFalse(s["plan_locked"])
            row = s["blocks"][0]["rows"][0]
            s = self._save(self.pm, {"version": s["version"], "blocks": [{"id": bid, "rows": [
                {**row, "plan": [11, 20, 30]}]}]})
        with self._at(date(2026, 10, 1)):
            s = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
            self.assertTrue(s["plan_locked"])
            self.assertEqual({k: s["permissions"][k] for k in ("edit_plan", "edit_high", "edit_achieved")},
                             {"edit_plan": False, "edit_high": False, "edit_achieved": [True, False, False]})
            row = s["blocks"][0]["rows"][0]
            for rows in ([{**row, "plan": [12, 20, 30]}], [{**row, "description": "Tower B"}],
                         [row, {"description": "new", "plan": [1]}], []):
                self._try(self.pm, s, [{"id": bid, "rows": rows}])
            # head office can't change the work items...
            h = pqs.get_sheet(self.db, self.hq, self.pid, 2026, 3)
            self._try(self.hq, h, h["blocks"] + [{"item_key": "pcc"}])
            # ...but can give the team more time, even into the quarter
            h = self._save(self.hq, {"version": h["version"], "deadlines": {"plan": "2026-10-10"},
                                     "blocks": h["blocks"]})
            self.assertFalse(h["plan_locked"])
            s = self._save(self.pm, {"version": h["version"], "blocks": [{"id": bid, "rows": [
                {**row, "plan": [12, 20, 30]}, {"description": "new", "plan": [1]}]}]})
            self.assertEqual(len(s["blocks"][0]["rows"]), 2)

    def test_each_achieved_month_has_its_own_window(self):
        s = self._planned()
        bid = s["blocks"][0]["id"]

        def put(day, ach, ok=True):
            with self._at(day):
                cur = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
                row = cur["blocks"][0]["rows"][0]
                blocks = [{"id": bid, "rows": [{**row, "achieved": ach}]}]
                if ok:
                    return self._save(self.pm, {"version": cur["version"], "blocks": blocks})
                self._try(self.pm, cur, blocks)

        put(date(2026, 9, 30), [1, None, None], ok=False)  # October hasn't started
        put(date(2026, 10, 5), [1, None, None])
        put(date(2026, 10, 5), [1, 2, None], ok=False)  # November hasn't started
        put(date(2026, 11, 7), [3, 2, None])  # October's deadline day, November open
        put(date(2026, 11, 8), [4, 2, None], ok=False)  # October closed
        s = put(date(2026, 11, 8), [3, 5, None])  # November still open
        self.assertEqual(s["blocks"][0]["rows"][0]["achieved"], [3, 5, None])
        # head office reopens October
        h = pqs.get_sheet(self.db, self.hq, self.pid, 2026, 3)
        self._save(self.hq, {"version": h["version"], "deadlines": {"achieved": ["2026-11-20", None, None]},
                             "blocks": h["blocks"]})
        put(date(2026, 11, 8), [4, 5, None])

    def test_dates_and_remarks_close_after_the_last_achieved_deadline(self):
        s = self._planned()
        bid = s["blocks"][0]["id"]
        for day, ok in ((date(2027, 1, 7), True), (date(2027, 1, 8), False)):
            with self._at(day):
                cur = pqs.get_sheet(self.db, self.pm, self.pid, 2026, 3)
                self.assertEqual(cur["permissions"]["edit_extras"], ok)
                row = cur["blocks"][0]["rows"][0]
                blocks = [{"id": bid, "rows": [{**row, "remarks": f"note {day}"}]}]
                if ok:
                    self._save(self.pm, {"version": cur["version"], "blocks": blocks})
                else:
                    self._try(self.pm, cur, blocks)
                    self.assertFalse(cur["permissions"]["edit_low"])  # nothing left to edit

    def test_admin_works_past_the_lock(self):
        s = self._planned()
        with self._at(date(2027, 6, 1)):  # every deadline passed
            s = pqs.get_sheet(self.db, self.admin, self.pid, 2026, 3)
            self.assertTrue(s["plan_locked"])
            self.assertTrue(s["permissions"]["edit_plan"] and s["permissions"]["edit_high"])
            row = s["blocks"][0]["rows"][0]
            s = self._save(self.admin, {"version": s["version"], "blocks": [
                {"id": s["blocks"][0]["id"], "item_key": "brick_9", "rows": [
                    {**row, "plan": [1, 2, 3], "achieved": [4, 5, 6], "remarks": "late"}]},
                {"id": s["blocks"][1]["id"], "item_key": "rcc", "rows": []}]})
            row = s["blocks"][0]["rows"][0]
            self.assertEqual((row["plan"], row["achieved"], row["remarks"]), ([1, 2, 3], [4, 5, 6], "late"))

    def test_validation(self):
        with self.assertRaises(HTTPException):
            self._save(self.hq, {"version": None, "blocks": [{"item_key": "rcc"}, {"item_key": "rcc"}]})
        self.db.rollback()
        with self.assertRaises(HTTPException):
            self._save(self.hq, {"version": None, "blocks": [{"item_key": "brick_total"}]})
        self.db.rollback()
        s = self._setup_blocks()
        bid = s["blocks"][0]["id"]
        for bad in ({"description": ""}, {"description": "x", "plan": [-1]},
                    {"description": "x", "start_date": "2026-10-10", "finish_date": "2026-10-01"}):
            with self.assertRaises(HTTPException):
                self._save(self.pm, {"version": s["version"], "blocks": [{"id": bid, "rows": [bad]}]})
            self.db.rollback()


if __name__ == "__main__":
    unittest.main()
