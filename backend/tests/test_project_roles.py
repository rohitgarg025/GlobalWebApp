"""Per-project roles: a user sees and changes only the projects they are a member of,
with what their project role allows, and only in modules their global role has."""

import json
import shutil
import tempfile
import unittest
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser, PmHindrance, Project, ProjectMember, QsFloor
from app.main_api import app
from app.services import auth_service
from app.services.modules import ALL_MODULES, MODULE_HINDRANCE_REGISTER, MODULE_QUANTITY_SHEET
from app.services.rate_limit import reset_rate_limits

ADMIN, GUEST, SITE = 1, 2, 3  # global role ids
P1, P2 = 1, 2

# user id -> (email, global role)
USERS = {
    1: ("admin@example.com", ADMIN),
    2: ("newcomer@example.com", SITE),  # signed up, no projects yet
    3: ("viewer@example.com", SITE),
    4: ("editor@example.com", SITE),
    5: ("padmin@example.com", SITE),
    6: ("owner@example.com", SITE),
    7: ("nomodule@example.com", GUEST),  # editor on P1, but no hindrance module
}
MEMBERS = [  # (project, user, role)
    (P1, 3, "viewer"), (P1, 4, "editor"), (P1, 5, "admin"), (P1, 6, "owner"), (P1, 7, "editor"),
    (P2, 4, "viewer"),
]


class ProjectRoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        engine = create_engine(f"sqlite:///{cls.tmp}/test.db", connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _fk_on(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")

        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)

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
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        reset_rate_limits()
        with self.Session() as s:
            for model in (PmHindrance, QsFloor, ProjectMember, Project, AuthUser, AuthRole):
                s.query(model).delete()
            s.add_all([
                AuthRole(id=ADMIN, name="admin", modules=json.dumps(ALL_MODULES), is_system=True),
                AuthRole(id=GUEST, name="guest", modules=json.dumps(["report_transformer"]), is_system=True),
                AuthRole(id=SITE, name="site", is_system=False,
                         modules=json.dumps([MODULE_HINDRANCE_REGISTER, MODULE_QUANTITY_SHEET])),
            ])
            s.flush()
            s.add_all([AuthUser(id=i, email=e, display_name=e.split("@")[0], role_id=r)
                       for i, (e, r) in USERS.items()])
            s.add_all([Project(id=P1, name="Tower A"), Project(id=P2, name="Mall B")])
            s.flush()
            s.add_all([ProjectMember(project_id=p, user_id=u, role=r) for p, u, r in MEMBERS])
            s.add_all([
                PmHindrance(id=11, project_id=P1, raised_on=date(2026, 12, 1), type="Other", description="rain"),
                PmHindrance(id=12, project_id=P1, raised_on=date(2026, 12, 1), type="Other", description="crane"),
                PmHindrance(id=21, project_id=P2, raised_on=date(2026, 12, 1), type="Other", description="power"),
            ])
            s.commit()

    def h(self, user_id):
        """Authorization header with a real session token for the user."""
        with self.Session() as s:
            token = auth_service.issue_session(s, s.get(AuthUser, user_id))["token"]
        return {"Authorization": f"Bearer {token}"}

    def denied(self, res):
        self.assertEqual(res.status_code, 403, res.text)
        return res.json()["detail"]

    # signup and the project list -------------------------------------------------

    def test_new_user_sees_no_projects(self):
        res = self.client.get("/api/projects", headers=self.h(2))
        self.assertEqual(res.json(), [])
        me = self.client.get("/api/auth/me", headers=self.h(2)).json()
        self.assertEqual(me["projects"], [])

    def test_new_user_cannot_open_a_project_by_id(self):
        res = self.client.get(f"/api/hindrance-register/projects/{P1}/hindrances", headers=self.h(2))
        self.assertEqual(self.denied(res)["code"], "PROJECT_ACCESS_DENIED")

    def test_member_sees_only_their_projects_with_role(self):
        res = self.client.get("/api/projects", headers=self.h(4)).json()
        self.assertEqual({(p["id"], p["my_role"]) for p in res}, {(P1, "editor"), (P2, "viewer")})
        res = self.client.get("/api/projects", headers=self.h(3)).json()
        self.assertEqual([(p["id"], p["my_role"]) for p in res], [(P1, "viewer")])
        me = self.client.get("/api/auth/me", headers=self.h(3)).json()
        self.assertEqual(me["projects"], [{"id": P1, "name": "Tower A", "role": "viewer"}])

    def test_global_admin_sees_every_project_as_owner(self):
        res = self.client.get("/api/projects", headers=self.h(1)).json()
        self.assertEqual({(p["id"], p["my_role"]) for p in res}, {(P1, "owner"), (P2, "owner")})

    def test_quantity_sheet_project_list_is_filtered(self):
        res = self.client.get("/api/quantity-sheet/projects", headers=self.h(3)).json()
        self.assertEqual([p["id"] for p in res], [P1])

    def test_quantity_sheet_query_project_id_is_checked(self):
        res = self.client.get(f"/api/quantity-sheet/overruns?project_id={P2}", headers=self.h(3))
        self.denied(res)

    # role levels ---------------------------------------------------------------

    def test_viewer_reads_but_cannot_write(self):
        res = self.client.get(f"/api/hindrance-register/projects/{P1}/hindrances", headers=self.h(3))
        self.assertEqual(res.status_code, 200, res.text)
        res = self.client.delete("/api/hindrance-register/hindrances/11", headers=self.h(3))
        self.assertIn("viewer", self.denied(res)["message"])

    def test_editor_writes(self):
        res = self.client.delete("/api/hindrance-register/hindrances/11", headers=self.h(4))
        self.assertEqual(res.status_code, 204, res.text)

    def test_record_ids_resolve_to_their_project(self):
        # user 4 edits P1 but only views P2: hindrance 21 is on P2
        res = self.client.delete("/api/hindrance-register/hindrances/21", headers=self.h(4))
        self.denied(res)
        # user 3 has no role on P2 at all
        res = self.client.delete("/api/hindrance-register/hindrances/21", headers=self.h(3))
        self.assertEqual(self.denied(res)["code"], "PROJECT_ACCESS_DENIED")

    # hindrances across all projects ------------------------------------------------

    ALL = "/api/hindrance-register/hindrances"

    def test_all_projects_list_covers_only_member_projects_with_role(self):
        res = self.client.get(self.ALL, headers=self.h(4))
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual({(i["id"], i["project_name"], i["my_role"]) for i in body["items"]},
                         {(11, "Tower A", "editor"), (12, "Tower A", "editor"), (21, "Mall B", "viewer")})
        self.assertEqual(body["total"], 3)
        ids = [i["id"] for i in self.client.get(self.ALL, headers=self.h(3)).json()["items"]]
        self.assertEqual(sorted(ids), [11, 12])

    def test_all_projects_list_for_admin_and_newcomer(self):
        items = self.client.get(self.ALL, headers=self.h(1)).json()["items"]
        self.assertEqual({(i["id"], i["my_role"]) for i in items}, {(11, "owner"), (12, "owner"), (21, "owner")})
        body = self.client.get(self.ALL, headers=self.h(2)).json()
        self.assertEqual((body["items"], body["total"]), ([], 0))

    def test_all_projects_list_ignores_projects_the_user_cannot_see(self):
        res = self.client.get(f"{self.ALL}?project_ids={P2}", headers=self.h(3))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["items"], [])
        items = self.client.get(f"{self.ALL}?project_ids={P2}", headers=self.h(4)).json()["items"]
        self.assertEqual([i["id"] for i in items], [21])

    def test_all_projects_list_filters_and_sorts_open_first(self):
        with self.Session() as s:
            s.get(PmHindrance, 12).status = "closed"
            s.add(PmHindrance(id=13, project_id=P1, raised_on=date(2026, 12, 5), type="drawing",
                              description="slab drawing awaited", status="open"))
            s.commit()
        body = self.client.get(self.ALL, headers=self.h(1)).json()
        self.assertEqual([i["id"] for i in body["items"]], [13, 21, 11, 12])
        self.assertEqual(body["counts"], {"open": 3, "closed": 1})
        body = self.client.get(f"{self.ALL}?status=closed", headers=self.h(1)).json()
        self.assertEqual(([i["id"] for i in body["items"]], body["counts"]["open"]), ([12], 3))
        items = self.client.get(f"{self.ALL}?type=drawing", headers=self.h(1)).json()["items"]
        self.assertEqual([i["id"] for i in items], [13])
        items = self.client.get(f"{self.ALL}?q=mall", headers=self.h(1)).json()["items"]
        self.assertEqual([i["id"] for i in items], [21])
        items = self.client.get(f"{self.ALL}?from=2026-12-02", headers=self.h(1)).json()["items"]
        self.assertEqual([i["id"] for i in items], [13])
        body = self.client.get(f"{self.ALL}?page=2&page_size=3", headers=self.h(1)).json()
        self.assertEqual(([i["id"] for i in body["items"]], body["total"]), ([12], 4))

    def test_all_projects_list_skips_archived_projects(self):
        with self.Session() as s:
            s.get(Project, P2).status = "archived"
            s.commit()
        items = self.client.get(self.ALL, headers=self.h(1)).json()["items"]
        self.assertNotIn(21, [i["id"] for i in items])

    def test_all_projects_list_needs_the_module(self):
        res = self.client.get(self.ALL, headers=self.h(7))
        self.assertEqual(res.status_code, 403)

    def test_bad_project_ids_are_rejected(self):
        res = self.client.get(f"{self.ALL}?project_ids=abc", headers=self.h(1))
        self.assertEqual(res.status_code, 422)

    def test_module_is_still_required(self):
        # user 7 is an editor on P1, but their global role lacks the hindrance module
        res = self.client.get(f"/api/hindrance-register/projects/{P1}/hindrances", headers=self.h(7))
        self.assertEqual(res.status_code, 403)
        self.assertIn(MODULE_HINDRANCE_REGISTER, str(res.json()["detail"]))

    def test_floors_need_project_admin(self):
        body = {"name": "GF"}
        res = self.client.post(f"/api/projects/{P1}/floors", json=body, headers=self.h(4))
        self.denied(res)
        res = self.client.post(f"/api/projects/{P1}/floors", json=body, headers=self.h(5))
        self.assertEqual(res.status_code, 201, res.text)

    def test_floor_height_and_area(self):
        body = {"name": "1F", "floor_height_m": 3.15, "built_up_area_sqm": 1250}
        res = self.client.post(f"/api/projects/{P1}/floors", json=body, headers=self.h(5))
        self.assertEqual(res.status_code, 201, res.text)
        floor = res.json()
        self.assertEqual(floor["floor_height_m"], 3.15)
        self.assertEqual(floor["built_up_area_sqm"], 1250)
        url = f"/api/projects/floors/{floor['id']}"
        # editors may not change floors
        self.denied(self.client.patch(url, json={"floor_height_m": 3.3}, headers=self.h(4)))
        res = self.client.patch(url, json={"floor_height_m": 3.3, "built_up_area_sqm": None},
                                headers=self.h(5))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["floor_height_m"], 3.3)
        self.assertIsNone(res.json()["built_up_area_sqm"])
        self.assertEqual(res.json()["name"], "1F")
        res = self.client.patch(url, json={"floor_height_m": -1}, headers=self.h(5))
        self.assertEqual(res.status_code, 422)

    # members ---------------------------------------------------------------------

    def test_any_member_lists_members_owners_first(self):
        res = self.client.get(f"/api/projects/{P1}/members", headers=self.h(3))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()[0]["role"], "owner")
        self.denied(self.client.get(f"/api/projects/{P2}/members", headers=self.h(3)))

    def test_project_admin_adds_viewer_by_email(self):
        res = self.client.post(f"/api/projects/{P1}/members", headers=self.h(5),
                               json={"email": " NewComer@Example.com ", "role": "viewer"})
        self.assertEqual(res.status_code, 201, res.text)
        projects = self.client.get("/api/projects", headers=self.h(2)).json()
        self.assertEqual([(p["id"], p["my_role"]) for p in projects], [(P1, "viewer")])

    def test_editor_cannot_add_members(self):
        res = self.client.post(f"/api/projects/{P1}/members", headers=self.h(4),
                               json={"email": "newcomer@example.com", "role": "viewer"})
        self.denied(res)

    def test_project_admin_cannot_grant_admin_but_owner_can(self):
        body = {"email": "newcomer@example.com", "role": "admin"}
        self.denied(self.client.post(f"/api/projects/{P1}/members", headers=self.h(5), json=body))
        res = self.client.post(f"/api/projects/{P1}/members", headers=self.h(6), json=body)
        self.assertEqual(res.status_code, 201, res.text)

    def test_unknown_email_and_duplicates(self):
        res = self.client.post(f"/api/projects/{P1}/members", headers=self.h(6),
                               json={"email": "nobody@example.com", "role": "viewer"})
        self.assertEqual(res.status_code, 404)
        res = self.client.post(f"/api/projects/{P1}/members", headers=self.h(6),
                               json={"email": "viewer@example.com", "role": "viewer"})
        self.assertEqual(res.status_code, 409)

    def test_bad_role_is_rejected(self):
        res = self.client.post(f"/api/projects/{P1}/members", headers=self.h(6),
                               json={"email": "newcomer@example.com", "role": "superuser"})
        self.assertEqual(res.status_code, 422)

    def test_change_and_remove_member(self):
        res = self.client.put(f"/api/projects/{P1}/members/3", headers=self.h(5), json={"role": "editor"})
        self.assertEqual(res.json()["role"], "editor")
        res = self.client.delete(f"/api/projects/{P1}/members/3", headers=self.h(5))
        self.assertEqual(res.status_code, 204)
        self.denied(self.client.get(f"/api/hindrance-register/projects/{P1}/hindrances", headers=self.h(3)))

    def test_project_admin_cannot_demote_owner(self):
        res = self.client.put(f"/api/projects/{P1}/members/6", headers=self.h(5), json={"role": "viewer"})
        self.denied(res)

    def test_nobody_changes_their_own_role(self):
        res = self.client.put(f"/api/projects/{P1}/members/6", headers=self.h(6), json={"role": "viewer"})
        self.assertEqual(res.status_code, 422)

    def test_last_owner_stays(self):
        res = self.client.delete(f"/api/projects/{P1}/members/6", headers=self.h(1))
        self.assertEqual(res.status_code, 422)
        self.assertIn("at least one owner", res.json()["detail"])

    def test_creator_owns_new_project(self):
        res = self.client.post("/api/projects", headers=self.h(1), json={"name": "Villa C"})
        self.assertEqual(res.status_code, 201, res.text)
        with self.Session() as s:
            m = s.query(ProjectMember).filter_by(project_id=res.json()["id"]).one()
            self.assertEqual((m.user_id, m.role), (1, "owner"))

    def test_only_global_admins_create_projects(self):
        res = self.client.post("/api/projects", headers=self.h(6), json={"name": "Villa D"})
        self.assertEqual(res.status_code, 403)


if __name__ == "__main__":
    unittest.main()

    # an admin checks the projects a user (e.g. a project manager) is a member of ----------

    def test_admin_sets_a_users_projects(self):
        res = self.client.get("/api/users/2/projects", headers=self.h(1))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual([(p["name"], p["assigned"]) for p in res.json()["projects"]],
                         [("Mall B", False), ("Tower A", False)])
        res = self.client.put("/api/users/2/projects", json={"project_ids": [P1, P2]}, headers=self.h(1))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual({p["id"]: p["role"] for p in res.json()["projects"]}, {P1: "editor", P2: "editor"})
        # unchecking removes; a project already held keeps its role
        res = self.client.put("/api/users/4/projects", json={"project_ids": [P2]}, headers=self.h(1))
        self.assertEqual({p["id"]: p["role"] for p in res.json()["projects"] if p["assigned"]}, {P2: "viewer"})
        users = {u["id"]: u for u in self.client.get("/api/users", headers=self.h(1)).json()}
        self.assertEqual([p["name"] for p in users[2]["projects"]], ["Mall B", "Tower A"])

    def test_last_owner_cannot_be_unchecked(self):
        res = self.client.put("/api/users/6/projects", json={"project_ids": []}, headers=self.h(1))
        self.assertEqual(res.status_code, 422, res.text)
        self.assertIn("only owner", res.json()["detail"])

    def test_only_admin(self):
        res = self.client.put("/api/users/2/projects", json={"project_ids": [P1]}, headers=self.h(5))
        self.assertEqual(res.status_code, 403, res.text)
