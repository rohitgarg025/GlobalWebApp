"""Sub-project master: the same-name default, editing rules, access, and the ERP import."""

import io
import json
import shutil
import tempfile
import unittest

from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy.orm import sessionmaker

from app.db.database import Base, get_db, make_engine
from app.db.models import AuthRole, AuthUser, Project, ProjectMember, SubProject
from app.main_api import app
from app.services import auth_service
from app.services.modules import ALL_MODULES
from app.services.rate_limit import reset_rate_limits

ROOT, VIEWER, PADMIN, OUTSIDER = 1, 2, 3, 4


def sheet(*rows) -> bytes:
    """An ERP-style export: title rows, a header on row 10 with a gap column, and a page footer."""
    wb = Workbook()
    ws = wb.active
    ws["B4"] = "Sub Project Master"
    for c, v in zip("BCDFG", ["Sr", "Project Name", "Sub Project", "Sub Project Code", "Status"]):
        ws[f"{c}10"] = v
    for i, (project, name, code, status) in enumerate(rows, start=1):
        for c, v in zip("BCDFG", [str(i), project, name, code, status]):
            ws[f"{c}{10 + i}"] = v
    ws[f"B{13 + len(rows)}"], ws[f"E{13 + len(rows)}"] = "1", " of 1"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


class SubProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.engine = make_engine(f"sqlite:///{cls.tmp}/test.db")
        Base.metadata.create_all(cls.engine)
        cls.Session = sessionmaker(bind=cls.engine, autoflush=False)

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        cls.engine.dispose()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        reset_rate_limits()
        with self.Session() as s:
            for model in (SubProject, ProjectMember, Project, AuthUser, AuthRole):
                s.query(model).delete()
            s.add_all([AuthRole(id=1, name="admin", modules=json.dumps(ALL_MODULES), is_system=True),
                       AuthRole(id=2, name="site", modules="[]", is_system=False)])
            s.flush()
            s.add_all([AuthUser(id=i, email=f"u{i}@example.com", role_id=1 if i == ROOT else 2)
                       for i in (ROOT, VIEWER, PADMIN, OUTSIDER)])
            s.commit()
        self.campus = self.new_project("Campus")
        with self.Session() as s:
            s.add_all([ProjectMember(project_id=self.campus, user_id=VIEWER, role="viewer"),
                       ProjectMember(project_id=self.campus, user_id=PADMIN, role="admin")])
            s.commit()

    def call(self, method, path, user=ROOT, status=200, **kw):
        with self.Session() as s:
            token = auth_service.issue_session(s, s.get(AuthUser, user))["token"]
        res = self.client.request(method, f"/api{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
        self.assertEqual(res.status_code, status, res.text)
        return res.json() if res.content else None

    def new_project(self, name):
        return self.call("POST", "/projects", status=201, json={"name": name})["id"]

    def add(self, project_id, name, code=None, status=201, user=ROOT):
        return self.call("POST", f"/projects/{project_id}/sub-projects", user, status,
                         json={"name": name, "code": code})

    def subs(self, project_id, archived=False):
        return self.call("GET", f"/projects/{project_id}/sub-projects?include_archived={archived}")

    def names(self, project_id, archived=False):
        return [s["name"] for s in self.subs(project_id, archived)]

    def load(self, step, data, mapping=None, user=ROOT, status=200):
        return self.call("POST", f"/sub-projects/import/{step}", user, status,
                         files={"file": ("m.xlsx", data)}, data={"mapping": json.dumps(mapping or {})})

    # the same-name default ---------------------------------------------------

    def test_new_project_gets_a_sub_project_with_its_name(self):
        [s] = self.subs(self.campus)
        self.assertEqual((s["name"], s["is_whole_project"], s["status"]), ("Campus", True, "active"))

    def test_renaming_the_project_renames_its_same_name_sub_project_only(self):
        self.add(self.campus, "Mess Block")
        self.call("PATCH", f"/projects/{self.campus}", json={"name": "North Campus"})
        self.assertEqual(self.names(self.campus), ["North Campus", "Mess Block"])

    def test_project_can_take_the_name_of_one_of_its_blocks(self):
        self.add(self.campus, "Mess Block")
        self.call("PATCH", f"/projects/{self.campus}", json={"name": "Mess Block"})
        self.assertEqual(self.names(self.campus), ["Mess Block", "Campus"])

    def test_deleting_a_project_removes_its_sub_projects(self):
        self.call("DELETE", f"/projects/{self.campus}", status=204)
        with self.Session() as s:
            self.assertEqual(s.query(SubProject).count(), 0)

    # editing rules -------------------------------------------------------------

    def test_names_are_unique_in_a_project_and_codes_in_the_company(self):
        other = self.new_project("Mall")
        self.add(self.campus, "Mess Block", "MB1")
        self.add(self.campus, " mess  block ", status=400)
        self.add(other, "Mess Block", "mb1", status=400)
        self.add(other, "Mess Block", "MB2")
        self.add(other, "  ", status=422)

    def test_a_project_keeps_one_active_sub_project(self):
        [first] = self.subs(self.campus)
        path = f"/sub-projects/{first['id']}"
        self.call("DELETE", path, status=422)
        self.call("PATCH", path, status=422, json={"status": "archived"})
        self.add(self.campus, "Mess Block")
        self.call("PATCH", path, json={"status": "archived"})
        self.assertEqual(self.names(self.campus), ["Mess Block"])
        self.assertEqual(self.names(self.campus, archived=True), ["Campus", "Mess Block"])
        self.call("DELETE", path, status=204)

    def test_update_touches_only_the_fields_sent(self):
        s = self.add(self.campus, "Mess Block", "MB1")
        path = f"/sub-projects/{s['id']}"
        self.assertEqual(self.call("PATCH", path, json={"name": "Dining Block"})["code"], "MB1")
        self.assertIsNone(self.call("PATCH", path, json={"code": None})["code"])

    # access ------------------------------------------------------------------------

    def test_members_read_project_admins_write_others_see_nothing(self):
        self.new_project("Mall")
        self.assertEqual([s["name"] for s in self.call("GET", "/sub-projects", VIEWER)], ["Campus"])
        self.assertEqual(self.call("GET", "/sub-projects", OUTSIDER), [])
        self.assertEqual(len(self.call("GET", "/sub-projects")), 2)
        self.call("GET", f"/projects/{self.campus}/sub-projects", OUTSIDER, 403)
        self.add(self.campus, "A", user=VIEWER, status=403)
        s = self.add(self.campus, "A", user=PADMIN)
        self.call("PATCH", f"/sub-projects/{s['id']}", VIEWER, 403, json={"name": "B"})
        self.call("DELETE", f"/sub-projects/{s['id']}", VIEWER, 403)
        self.load("preview", sheet(("Campus", "A", "X", "Approved")), user=PADMIN, status=403)
        self.load("commit", sheet(("Campus", "A", "X", "Approved")), user=PADMIN, status=403)

    # import --------------------------------------------------------------------------

    DATA = (("campus ", "Campus", "C0", "Approved"), ("Campus", "Mess Block", "C1", "Approved"),
            ("Plant", "Mixer One", "P1", "Approved"), ("Plant", "Old Mixer", "P2", "Delete"))

    def test_preview_saves_nothing_and_matches_the_import(self):
        data = sheet(*self.DATA)
        before = self.call("GET", "/sub-projects")
        shown = self.load("preview", data)
        self.assertEqual(self.call("GET", "/sub-projects"), before)
        self.assertEqual(shown["counts"], {"create": 2, "update": 1, "archive": 0, "unchanged": 0,
                                           "skip": 1, "conflict": 0})
        self.assertEqual(shown["new_projects"], 1)
        self.assertEqual(self.load("commit", data), shown)
        got = {(s["project_name"], s["name"], s["code"]) for s in self.call("GET", "/sub-projects")}
        # the default sub-project got its code; Plant has only the ERP's own sub-project
        self.assertEqual(got, {("Campus", "Campus", "C0"), ("Campus", "Mess Block", "C1"),
                               ("Plant", "Mixer One", "P1")})

    def test_importing_again_changes_nothing(self):
        self.load("commit", sheet(*self.DATA))
        again = self.load("commit", sheet(*self.DATA))
        self.assertEqual((again["counts"]["unchanged"], again["counts"]["skip"], again["new_projects"]), (3, 1, 0))

    def test_linked_project_keeps_its_app_name_and_is_recognised_next_time(self):
        data = sheet(("Campus ERP Name", "Campus ERP Name", "C0", "Approved"),
                     ("Campus ERP Name", "Hostel", "C1", "Approved"))
        self.load("commit", data, {"Campus ERP Name": self.campus})
        self.assertEqual([(s["name"], s["code"]) for s in self.subs(self.campus)], [("Campus", "C0"), ("Hostel", "C1")])
        again = self.load("preview", data)
        self.assertEqual((again["projects"][0]["project_id"], again["projects"][0]["matched_by"]), (self.campus, "code"))
        self.assertEqual(again["counts"]["unchanged"], 2)

    def test_skipped_project_is_left_out(self):
        self.load("commit", sheet(*self.DATA), {"Plant": "skip"})
        self.assertEqual([p["name"] for p in self.call("GET", "/projects")], ["Campus"])

    def test_erp_rename_and_delete_are_applied(self):
        self.load("commit", sheet(*self.DATA))
        self.load("commit", sheet(("Campus", "Campus", "C0", "Delete"), ("Campus", "Dining Block", "C1", "Approved")))
        self.assertEqual({(s["name"], s["status"]) for s in self.subs(self.campus, archived=True)},
                         {("Campus", "archived"), ("Dining Block", "active")})

    def test_deleted_duplicate_does_not_archive_the_live_one(self):
        rows = (("Campus", "Mess Block", "C1", "Approved"), ("Campus", "Mess Block", "C9", "Delete"))
        self.load("commit", sheet(*rows))
        res = self.load("commit", sheet(*rows))
        self.assertEqual((res["counts"]["archive"], res["counts"]["skip"]), (0, 1))

    def test_last_active_sub_project_is_not_archived(self):
        res = self.load("commit", sheet(("Campus", "Campus", "C0", "Delete")))
        self.assertEqual(res["counts"]["conflict"], 1)
        self.assertEqual(self.names(self.campus), ["Campus"])

    def test_conflicting_rows_are_reported_and_the_rest_imported(self):
        self.add(self.new_project("Mall"), "Food Court", "F1")
        res = self.load("commit", sheet(
            ("Campus", "Taken", "f1", "Approved"), ("Campus", "Hostel", "H1", "Approved"),
            ("Campus", "hostel", "H2", "Approved"), ("Campus", "Library", "H1", "Approved")))
        self.assertEqual([r["action"] for r in res["projects"][0]["rows"]],
                         ["conflict", "create", "conflict", "conflict"])
        self.assertEqual(self.names(self.campus), ["Campus", "Hostel"])

    def test_wrong_files_are_refused(self):
        self.load("preview", b"not excel", status=422)
        self.load("preview", sheet(), status=422)
        wb = io.BytesIO()
        Workbook().save(wb)
        self.load("preview", wb.getvalue(), status=422)
        self.load("preview", sheet(*self.DATA), {"Plant": 999}, status=422)


if __name__ == "__main__":
    unittest.main()
