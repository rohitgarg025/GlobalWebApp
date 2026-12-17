"""Quarterly plan: FY quarter helpers and the Summary Sheet.

Run: python -m unittest discover -s tests
"""
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401
from app.db import database
from app.db.database import make_engine
from app.db.models import AuthRole, AuthUser, Project, ProjectMember, QpPlan, QpPlanMonth, QpPlanValue
from app.services import quarterly_plan_service as svc


class FyHelperTests(unittest.TestCase):
    def test_quarter_months_follow_indian_fy(self):
        self.assertEqual(svc.quarter_months(2026, 1), ["2026-04", "2026-05", "2026-06"])
        self.assertEqual(svc.quarter_months(2026, 3), ["2026-10", "2026-11", "2026-12"])
        self.assertEqual(svc.quarter_months(2026, 4), ["2027-01", "2027-02", "2027-03"])

    def test_fy_quarter_of(self):
        self.assertEqual(svc.fy_quarter_of(date(2026, 12, 17)), (2026, 3))
        self.assertEqual(svc.fy_quarter_of(date(2027, 2, 1)), (2026, 4))
        self.assertEqual(svc.fy_quarter_of(date(2026, 4, 1)), (2026, 1))

    def test_labels(self):
        self.assertEqual(svc.quarter_label(2026, 3), "Q3 FY 2026-27")
        self.assertEqual(svc.month_label("2026-10"), "Oct-26")


class SummaryTests(unittest.TestCase):
    TODAY = date(2026, 12, 17)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._saved = database.engine, database.SessionLocal
        eng = make_engine(f"sqlite:///{Path(self.tmp) / 'qp.db'}")
        database.engine, database.SessionLocal = eng, sessionmaker(bind=eng, autoflush=False)
        database.init_db()
        self.db = database.SessionLocal()
        admin = self.db.query(AuthRole).filter_by(name="admin").one()
        guest = self.db.query(AuthRole).filter_by(name="guest").one()
        self.admin = AuthUser(email="a@x.test", role_id=admin.id)
        self.member = AuthUser(email="m@x.test", role_id=guest.id)
        self.p1, self.p2 = Project(name="Alpha"), Project(name="Beta")
        self.db.add_all([self.admin, self.member, self.p1, self.p2])
        self.db.flush()
        self.db.add(ProjectMember(project_id=self.p1.id, user_id=self.member.id, role="viewer"))
        self._plan(self.p1, 2026, 3, {"2026-10": {"brick_4_5": (750, 700), "brick_9": (1529, 1400)}})
        self._plan(self.p2, 2026, 2, {"2026-07": {"rcc": (100, 80)}})
        self.db.commit()

    def tearDown(self):
        self.db.close()
        database.engine.dispose()
        database.engine, database.SessionLocal = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _plan(self, project, fy, q, months):
        plan = QpPlan(project_id=project.id, fy_year=fy, quarter=q)
        self.db.add(plan)
        self.db.flush()
        for month, vals in months.items():
            m = QpPlanMonth(plan_id=plan.id, month=month)
            self.db.add(m)
            self.db.flush()
            for key, (p, a) in vals.items():
                self.db.add(QpPlanValue(plan_month_id=m.id, item_key=key, planned_qty=p, achieved_qty=a))

    def test_default_is_most_recent_quarter_with_data(self):
        data = svc.summary(self.db, self.admin, None, None, None, today=self.TODAY)
        self.assertEqual(data["selection"]["quarters"], [3])
        self.assertEqual(data["selection"]["fy_years"], [2026])
        self.assertEqual([p["name"] for p in data["projects"]], ["Alpha"])
        self.assertEqual([p["name"] for p in data["missing_projects"]], ["Beta"])

    def test_total_brick_masonry_is_derived(self):
        data = svc.summary(self.db, self.admin, None, [3], [2026], today=self.TODAY)
        oct_ = data["projects"][0]["plans"][0]["months"][0]
        self.assertEqual(oct_["plan"]["brick_total"], 2279)
        self.assertEqual(oct_["achieved"]["brick_total"], 2100)
        self.assertEqual(len(data["projects"][0]["plans"][0]["months"]), 3)

    def test_achievement_uses_closed_months_only(self):
        self._plan(self.p1, 2026, 4, {"2027-01": {"rcc": (100, 50)}, "2027-02": {"rcc": (100, 0)}})
        self.db.commit()
        data = svc.summary(self.db, self.admin, [self.p1.id], [4], [2026], today=date(2027, 2, 10))
        totals = data["projects"][0]["plans"][0]["totals"]
        self.assertEqual(totals["plan"]["rcc"], 200)
        self.assertEqual(totals["due_plan"]["rcc"], 100)  # Feb is still running
        self.assertEqual(totals["due_achieved"]["rcc"], 50)

    def test_multiple_quarters_and_totals(self):
        data = svc.summary(self.db, self.admin, None, [2, 3], [2026], today=self.TODAY)
        self.assertEqual(len(data["projects"]), 2)
        self.assertEqual(data["totals"]["plan"]["rcc"], 100)

    def test_member_sees_only_own_projects(self):
        data = svc.summary(self.db, self.member, [self.p1.id, self.p2.id], [2, 3], [2026], today=self.TODAY)
        self.assertEqual([p["name"] for p in data["projects"]], ["Alpha"])
        opts = svc.filters(self.db, self.member, today=self.TODAY)
        self.assertEqual([p["name"] for p in opts["projects"]], ["Alpha"])

    def test_all_projects_role_sees_every_project_as_viewer(self):
        import json
        from app.services import project_access as pa
        hq = AuthRole(name="head_office", modules=json.dumps(["quarterly_plan", "all_projects"]))
        self.db.add(hq)
        self.db.flush()
        u = AuthUser(email="hq@x.test", role_id=hq.id)
        self.db.add(u)
        self.db.flush()
        self.db.add(ProjectMember(project_id=self.p1.id, user_id=u.id, role="editor"))
        self.db.commit()
        self.assertTrue(pa.has_all_projects(self.db, u))
        self.assertFalse(pa.has_all_projects(self.db, self.member))
        self.assertIsNone(pa.accessible_project_ids(self.db, u))
        self.assertEqual(pa.project_role(self.db, u, self.p1.id), "editor")  # own higher role kept
        self.assertEqual(pa.project_role(self.db, u, self.p2.id), "viewer")
        self.assertEqual({p["name"]: p["role"] for p in pa.user_projects(self.db, u)},
                         {"Alpha": "editor", "Beta": "viewer"})
        data = svc.summary(self.db, u, None, [2, 3], [2026], today=self.TODAY)
        self.assertEqual(len(data["projects"]), 2)

    def test_future_years_are_disabled_and_ignored(self):
        opts = svc.filters(self.db, self.admin, today=self.TODAY)
        self.assertTrue(next(o for o in opts["fy_options"] if o["fy_year"] == 2027)["disabled"])
        data = svc.summary(self.db, self.admin, None, [3], [2027], today=self.TODAY)
        self.assertEqual(data["projects"], [])

    def test_excel_export(self):
        data = svc.summary(self.db, self.admin, None, [2, 3], [2026], today=self.TODAY)
        self.assertTrue(svc.summary_xlsx(data).startswith(b"PK"))


if __name__ == "__main__":
    unittest.main()
