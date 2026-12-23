"""Voice Assistant boards: managers and members, hidden and listed boards, requests to join, who
sees which tickets, My tasks and Assigned by me.

Run: python -m unittest discover -s tests
"""
import shutil
import tempfile
from pathlib import Path
import unittest
from datetime import date
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser, Project
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.modules import MODULE_VOICE_AGENT
from app.services.voice import service as svc

THU = date(2026, 12, 10)
A = "/api/voice-agent"
NEHA, RAHUL, PRIYA, DIYA, ADMIN, ENG, DEV = 1, 2, 3, 4, 5, 6, 7


class BoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        engine = create_engine(f"sqlite:///{cls.tmp}/b.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)
        cls._patches = [mock.patch.object(svc, "SessionLocal", cls.Session),
                        mock.patch.object(svc, "today", lambda: THU)]
        for p in cls._patches:
            p.start()

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        with cls.Session() as s:
            s.add_all([AuthRole(id=1, name="Site Manager", modules="[]"), AuthRole(id=2, name="admin", modules="[]"),
                       AuthRole(id=3, name="engineer", modules="[]")])
            s.add_all([
                AuthUser(id=NEHA, email="neha@example.com", display_name="Neha Sharma", role_id=1),
                AuthUser(id=RAHUL, email="rahul.k@example.com", display_name="Rahul Kumar", role_id=1),
                AuthUser(id=PRIYA, email="priya@example.com", display_name="Priya Singh", role_id=1),
                AuthUser(id=DIYA, email="diya@example.com", display_name="Diya Garg", role_id=1),
                AuthUser(id=ADMIN, email="boss@example.com", display_name="Admin Boss", role_id=2),
                AuthUser(id=ENG, email="eng@example.com", display_name="Esha Engineer", role_id=3),
                AuthUser(id=DEV, email="dev@local", display_name="Dev User", role_id=3),
            ])
            s.add(Project(id=7, name="Tower B", status="active"))
            s.commit()
        cls.users = {}
        with cls.Session() as s:
            for u in s.query(AuthUser):
                s.expunge(u)
                cls.users[u.id] = u
        cls.current = cls.users[NEHA]
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: cls.current
        app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_VOICE_AGENT]
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        for p in cls._patches:
            p.stop()
        app.dependency_overrides.clear()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def as_(self, uid):
        type(self).current = self.users[uid]

    def setUp(self):
        self.as_(NEHA)

    def board(self, name, visibility="hidden", members=(), kind="team", **extra):
        r = self.client.post(f"{A}/boards", json={"name": name, "visibility": visibility, "kind": kind,
                                                  "member_ids": list(members), **extra})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def ticket(self, board_id, title="Pour the podium slab", assignee="Rahul Kumar"):
        r = self.client.post(f"{A}/tickets", json={"title": title, "assignee": assignee, "board_id": board_id,
                                                   "deadline": "2026-12-20"})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def board_ids(self):
        return [b["id"] for b in self.client.get(f"{A}/boards").json()]

    # ── creating and seeing boards ─────────────────────────────────────────

    def test_creator_is_manager_and_members_are_added(self):
        b = self.board("Sales", members=[PRIYA])
        self.assertEqual(b["my_role"], "manager")
        self.assertEqual({m["name"]: m["role"] for m in b["members"]},
                         {"Neha Sharma": "manager", "Priya Singh": "member"})
        p = self.board("Tower B site", kind="project", project_id=7)
        self.assertEqual((p["kind"], p["project_name"]), ("project", "Tower B"))
        self.assertEqual(self.client.post(f"{A}/boards", json={"name": " "}).status_code, 409)
        self.assertEqual(self.client.post(f"{A}/boards", json={"name": "x", "project_id": 999}).status_code, 409)

    def test_hidden_boards_are_invisible_listed_ones_show_only_their_name(self):
        hidden = self.board("Hidden HR")
        listed = self.board("Marketing", visibility="listed")
        t = self.ticket(listed["id"], title="Plan the brochure", assignee="Neha Sharma")
        self.as_(DIYA)
        seen = {b["id"]: b for b in self.client.get(f"{A}/boards").json()}
        self.assertNotIn(hidden["id"], seen)
        self.assertIn(listed["id"], seen)
        self.assertFalse(seen[listed["id"]]["is_member"])
        self.assertNotIn("counts", seen[listed["id"]])                      # no content
        self.assertEqual(self.client.get(f"{A}/boards/{hidden['id']}").status_code, 404)
        info = self.client.get(f"{A}/boards/{listed['id']}").json()
        self.assertNotIn("members", info)
        self.assertEqual(self.client.get(f"{A}/tickets", params={"board_id": listed["id"]}).status_code, 403)
        self.assertEqual(self.client.get(f"{A}/tickets/{t['id']}").status_code, 404)

    def test_request_access_then_manager_approves(self):
        b = self.board("Procurement", visibility="listed")
        self.ticket(b["id"], title="Order 16mm steel", assignee="Neha Sharma")
        self.as_(DIYA)
        r = self.client.post(f"{A}/boards/{b['id']}/requests", json={"note": "I handle vendors"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertTrue(r.json()["requested"])
        self.assertEqual(self.client.post(f"{A}/boards/{b['id']}/requests", json={}).status_code, 409)
        self.as_(NEHA)
        mine = next(x for x in self.client.get(f"{A}/boards").json() if x["id"] == b["id"])
        self.assertEqual(mine["pending_requests"], 1)
        req = self.client.get(f"{A}/boards/{b['id']}").json()["requests"][0]
        self.assertEqual((req["name"], req["note"]), ("Diya Garg", "I handle vendors"))
        self.as_(DIYA)  # a member can't approve
        self.assertEqual(self.client.post(f"{A}/boards/{b['id']}/requests/{req['id']}",
                                          json={"approve": True}).status_code, 403)
        self.as_(NEHA)
        r = self.client.post(f"{A}/boards/{b['id']}/requests/{req['id']}", json={"approve": True}).json()
        self.assertIn("Diya Garg", [m["name"] for m in r["members"]])
        self.as_(DIYA)
        got = self.client.get(f"{A}/tickets", params={"board_id": b["id"]}).json()["tickets"]
        self.assertEqual([t["title"] for t in got], ["Order 16mm steel"])

    def test_declined_request_gives_no_access(self):
        b = self.board("Finance", visibility="listed")
        self.as_(PRIYA)
        self.client.post(f"{A}/boards/{b['id']}/requests", json={})
        self.as_(NEHA)
        req = self.client.get(f"{A}/boards/{b['id']}").json()["requests"][0]
        self.client.post(f"{A}/boards/{b['id']}/requests/{req['id']}", json={"approve": False})
        self.as_(PRIYA)
        self.assertEqual(self.client.get(f"{A}/tickets", params={"board_id": b["id"]}).status_code, 403)

    def test_only_managers_and_above_create_boards(self):
        self.as_(ENG)
        r = self.client.post(f"{A}/boards", json={"name": "My own board"})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(self.client.get(f"{A}/settings").json()["can_create_boards"])
        for uid in (NEHA, ADMIN, DEV):   # a "Site Manager", an admin, the dev login
            self.as_(uid)
            self.assertTrue(self.client.get(f"{A}/settings").json()["can_create_boards"])
            self.assertEqual(self.client.post(f"{A}/boards", json={"name": f"Board {uid}"}).status_code, 201)

    def test_member_made_manager_of_a_board_can_run_it(self):
        b = self.board("Handover", members=[ENG])
        self.client.patch(f"{A}/boards/{b['id']}/members/{ENG}", json={"role": "manager"})
        self.as_(ENG)
        r = self.client.post(f"{A}/boards/{b['id']}/members", json={"user_id": DIYA})
        self.assertEqual(r.status_code, 200, r.text)

    # ── members ────────────────────────────────────────────────────────────

    def test_manager_adds_member_and_they_see_the_project(self):
        b = self.board("Tower C", kind="project")
        self.ticket(b["id"], title="Shuttering for column C4", assignee="Neha Sharma")
        self.as_(RAHUL)
        self.assertNotIn(b["id"], self.board_ids())
        self.as_(NEHA)
        self.client.post(f"{A}/boards/{b['id']}/members", json={"user_id": RAHUL})
        self.as_(RAHUL)
        self.assertIn(b["id"], self.board_ids())
        self.assertEqual(len(self.client.get(f"{A}/tickets", params={"board_id": b["id"]}).json()["tickets"]), 1)
        self.assertEqual(self.client.post(f"{A}/boards/{b['id']}/members", json={"user_id": PRIYA}).status_code, 403)

    def test_last_manager_cannot_leave_or_be_demoted(self):
        b = self.board("Design", members=[PRIYA])
        self.assertEqual(self.client.delete(f"{A}/boards/{b['id']}/members/{NEHA}").status_code, 409)
        self.assertEqual(self.client.patch(f"{A}/boards/{b['id']}/members/{NEHA}",
                                           json={"role": "member"}).status_code, 409)
        self.client.patch(f"{A}/boards/{b['id']}/members/{PRIYA}", json={"role": "manager"})
        self.assertEqual(self.client.delete(f"{A}/boards/{b['id']}/members/{NEHA}").json(), {"left": True})
        self.assertNotIn(b["id"], self.board_ids())

    def test_manager_edits_and_deletes_board_tickets_stay_as_direct_tasks(self):
        b = self.board("Temp", members=[RAHUL])
        r = self.client.patch(f"{A}/boards/{b['id']}", json={"visibility": "listed", "name": "Temp works"}).json()
        self.assertEqual((r["name"], r["visibility"]), ("Temp works", "listed"))
        t = self.ticket(b["id"])
        self.as_(RAHUL)
        self.assertEqual(self.client.delete(f"{A}/boards/{b['id']}").status_code, 403)
        self.as_(NEHA)
        self.assertEqual(self.client.delete(f"{A}/boards/{b['id']}").status_code, 204)
        self.as_(RAHUL)  # assignee still has it, now a direct task
        got = self.client.get(f"{A}/tickets/{t['id']}").json()
        self.assertIsNone(got["board_id"])

    # ── tickets: who sees what ─────────────────────────────────────────────

    def test_direct_task_seen_by_assignee_and_reporter_only(self):
        r = self.client.post(f"{A}/tickets", json={"title": "Call the RMC vendor", "assignee": "Priya Singh"})
        t = r.json()
        self.assertIsNone(t["board_id"])
        self.as_(PRIYA)
        self.assertEqual(self.client.get(f"{A}/tickets/{t['id']}").status_code, 200)
        self.as_(DIYA)
        self.assertEqual(self.client.get(f"{A}/tickets/{t['id']}").status_code, 404)
        self.assertNotIn(t["id"], [x["id"] for x in self.client.get(f"{A}/tickets").json()["tickets"]])

    def test_task_given_to_someone_outside_the_board(self):
        """Like WhatsApp: a manager can give a task from a group to someone not in it."""
        b = self.board("Electrical", members=[RAHUL])
        t = self.ticket(b["id"], title="Check DB panel wiring", assignee="Diya Garg")
        self.as_(DIYA)
        mine = self.client.get(f"{A}/tickets", params={"scope": "mine"}).json()["tickets"]
        self.assertIn(t["id"], [x["id"] for x in mine])
        self.assertEqual(next(x for x in mine if x["id"] == t["id"])["board_name"], "Electrical")
        # the board is hidden, so to her it isn't there
        self.assertEqual(self.client.get(f"{A}/tickets", params={"board_id": b["id"]}).status_code, 404)
        # she can update her own task
        r = self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": "50% done"})
        self.assertEqual(r.status_code, 201)

    def test_my_tasks_across_boards_and_assigned_by_me(self):
        a = self.board("Site A", members=[RAHUL])
        b = self.board("Site B", members=[RAHUL])
        t1 = self.ticket(a["id"], title="Level the plinth")
        t2 = self.ticket(b["id"], title="Cure the slab")
        t3 = self.client.post(f"{A}/tickets", json={"title": "Send the RFI", "assignee": "Rahul Kumar"}).json()
        self.client.patch(f"{A}/tickets/{t2['id']}", json={"status": "done"})
        self.as_(RAHUL)
        mine = self.client.get(f"{A}/tickets", params={"scope": "mine"}).json()
        self.assertTrue({t1["id"], t2["id"], t3["id"]} <= {x["id"] for x in mine["tickets"]})
        self.assertGreaterEqual(mine["counts"]["status_done"], 1)
        self.as_(NEHA)
        rep = self.client.get(f"{A}/tickets", params={"scope": "reported"}).json()
        got = {x["id"]: x for x in rep["tickets"]}
        self.assertTrue({t1["id"], t2["id"], t3["id"]} <= set(got))
        self.assertEqual(got[t2["id"]]["status"], "done")
        self.assertEqual(got[t3["id"]]["board_name"], None)

    def test_create_from_voice_on_a_board(self):
        b = self.board("Civil", members=[RAHUL])
        r = self.client.post(f"{A}/turns", data={"text": "Rahul should cast the lintel by Friday", "spoken": "true"})
        self.assertEqual(r.status_code, 201, r.text)
        tid = r.json()["turn"]["id"]
        made = self.client.post(f"{A}/turns/{tid}/tickets", json={"board_id": b["id"]})
        self.assertEqual(made.status_code, 201, made.text)
        self.assertEqual(made.json()["tickets"][0]["board_name"], "Civil")
        # can't drop tickets on a board you're not on
        other = self.board("Private")
        self.as_(RAHUL)
        r = self.client.post(f"{A}/turns", data={"text": "Rahul should paint the gate by Friday"})
        tid = r.json()["turn"]["id"]
        self.assertEqual(self.client.post(f"{A}/turns/{tid}/tickets", json={"board_id": other["id"]}).status_code, 404)

    def test_subtask_lives_on_parents_board(self):
        b = self.board("MEP", members=[PRIYA])
        p = self.ticket(b["id"])
        s = self.client.post(f"{A}/tickets", json={"title": "Sleeve the beams", "parent_id": p["id"]}).json()
        self.assertEqual(s["board_id"], b["id"])

    def test_direct_task_moved_onto_a_board_with_its_subtasks(self):
        b = self.board("Finishing", members=[PRIYA])
        t = self.ticket(None)
        sub = self.client.post(f"{A}/tickets", json={"title": "Order tiles", "parent_id": t["id"]}).json()
        self.assertTrue(self.client.get(f"{A}/tickets/{t['id']}").json()["can_move"])
        r = self.client.patch(f"{A}/tickets/{t['id']}", json={"board_id": b["id"]})
        self.assertEqual(r.status_code, 200, r.text)
        moved = r.json()
        self.assertEqual((moved["board_id"], moved["board_name"]), (b["id"], "Finishing"))
        self.assertEqual(moved["subtasks"][0]["board_id"], b["id"])
        self.assertEqual(moved["updates"][-1]["changes"], [{"field": "board", "from": None, "to": "Finishing"}])
        # now the board's members see it
        self.as_(PRIYA)
        self.assertEqual(self.client.get(f"{A}/tickets/{t['id']}").status_code, 200)
        self.assertIn(t["id"], [x["id"] for x in self.client.get(f"{A}/tickets?scope=board&board_id={b['id']}").json()["tickets"]])
        # a subtask can't be moved on its own
        self.as_(NEHA)
        self.assertEqual(self.client.patch(f"{A}/tickets/{sub['id']}", json={"board_id": None}).status_code, 409)
        # taken off the board again: a direct task
        back = self.client.patch(f"{A}/tickets/{t['id']}", json={"board_id": None}).json()
        self.assertIsNone(back["board_id"])

    def test_cannot_move_to_a_board_you_are_not_on_or_a_task_you_did_not_create(self):
        theirs = self.board("Not mine")          # Neha's board
        self.as_(DIYA)
        t = self.ticket(None, assignee="Neha Sharma")
        r = self.client.patch(f"{A}/tickets/{t['id']}", json={"board_id": theirs["id"]})
        self.assertEqual(r.status_code, 404)    # hidden board: Diya can't see it
        self.as_(NEHA)                           # assignee, not the creator
        self.assertFalse(self.client.get(f"{A}/tickets/{t['id']}").json()["can_move"])
        self.assertEqual(self.client.patch(f"{A}/tickets/{t['id']}", json={"board_id": theirs["id"]}).status_code, 409)

    # ── attachments ────────────────────────────────────────────────────────

    def _files(self, *files):
        return [("files", (name, data, "application/octet-stream")) for name, data in files]

    def test_attach_open_and_remove_files(self):
        from app.services.voice import attachments as att
        with tempfile.TemporaryDirectory() as d, mock.patch.object(att.settings, "files_dir", d):
            b = self.board("Docs", members=[PRIYA])
            t = self.ticket(b["id"])
            r = self.client.post(f"{A}/tickets/{t['id']}/attachments",
                                 files=self._files(("BOQ rev2.xlsx", b"xlsx-bytes"), ("site photo.JPG", b"jpg")))
            self.assertEqual(r.status_code, 201, r.text)
            files = r.json()["attachments"]
            self.assertEqual([f["name"] for f in files], ["BOQ rev2.xlsx", "site photo.JPG"])
            self.assertEqual(r.json()["updates"][-1]["summary"], "Attached BOQ rev2.xlsx, site photo.JPG.")
            # a board member opens it; the card shows the count
            self.as_(PRIYA)
            got = self.client.get(f"{A}/tickets/{t['id']}/attachments/{files[0]['id']}")
            self.assertEqual((got.status_code, got.content), (200, b"xlsx-bytes"))
            self.assertIn("attachment", got.headers["content-disposition"])
            photo = self.client.get(f"{A}/tickets/{t['id']}/attachments/{files[1]['id']}?inline=true")
            self.assertEqual(photo.headers["content-type"], "image/jpeg")
            self.assertIn("inline", photo.headers["content-disposition"])
            listed = self.client.get(f"{A}/tickets?scope=board&board_id={b['id']}").json()["tickets"]
            self.assertEqual(listed[0]["attachments_count"], 2)
            # Priya didn't attach it and can't delete the ticket: she can't remove it
            self.assertFalse(self.client.get(f"{A}/tickets/{t['id']}").json()["attachments"][0]["can_remove"])
            self.assertEqual(self.client.delete(f"{A}/tickets/{t['id']}/attachments/{files[0]['id']}").status_code, 403)
            # someone who can't see the ticket can't open its files
            self.as_(DIYA)
            self.assertEqual(self.client.get(f"{A}/tickets/{t['id']}/attachments/{files[0]['id']}").status_code, 404)
            # the uploader removes one; deleting the ticket removes the rest from disk
            self.as_(NEHA)
            left = self.client.delete(f"{A}/tickets/{t['id']}/attachments/{files[0]['id']}").json()["attachments"]
            self.assertEqual([f["name"] for f in left], ["site photo.JPG"])
            self.assertTrue((Path(d) / str(t["id"])).exists())
            self.assertEqual(self.client.delete(f"{A}/tickets/{t['id']}").status_code, 204)
            self.assertFalse((Path(d) / str(t["id"])).exists())

    def test_only_office_pdf_and_photo_files_under_the_size_limit(self):
        from app.services.voice import attachments as att
        with tempfile.TemporaryDirectory() as d, mock.patch.object(att.settings, "files_dir", d), \
                mock.patch.object(att.settings, "max_file_mb", 1):
            t = self.ticket(None)
            url = f"{A}/tickets/{t['id']}/attachments"
            bad = self.client.post(url, files=self._files(("ok.pdf", b"%PDF"), ("run.exe", b"MZ")))
            self.assertEqual(bad.status_code, 422)
            self.assertIn("Excel, Word, PDF or a photo", bad.json()["detail"])
            big = self.client.post(url, files=self._files(("huge.pdf", b"x" * (1024 * 1024 + 1))))
            self.assertIn("bigger than 1 MB", big.json()["detail"])
            # nothing was saved from the refused uploads
            self.assertEqual(self.client.get(f"{A}/tickets/{t['id']}").json()["attachments"], [])
            sneaky = self.client.post(url, files=self._files(("../../etc/notes.docx", b"doc")))
            self.assertEqual(sneaky.json()["attachments"][0]["name"], "notes.docx")
            self.assertEqual([p.parent for p in Path(d).rglob("*.docx")], [Path(d) / str(t["id"])])

    # ── notifications ──────────────────────────────────────────────────────

    def _inbox(self, uid):
        self.as_(uid)
        r = self.client.get(f"{A}/notifications").json()
        self.as_(NEHA)
        return r

    def test_added_to_board_and_made_manager_are_notified(self):
        b = self.board("Notify one")
        before = self._inbox(PRIYA)["unread"]
        self.assertEqual(self.client.post(f"{A}/boards/{b['id']}/members", json={"user_id": PRIYA}).status_code < 300, True)
        inbox = self._inbox(PRIYA)
        self.assertEqual(inbox["unread"], before + 1)
        self.assertEqual(inbox["items"][0]["kind"], "board_added")
        self.assertEqual(inbox["items"][0]["title"], "Neha Sharma added you to the board Notify one")
        self.assertEqual(inbox["items"][0]["board_id"], b["id"])
        self.client.patch(f"{A}/boards/{b['id']}/members/{PRIYA}", json={"role": "manager"})
        self.assertEqual(self._inbox(PRIYA)["items"][0]["title"], "You're now a manager of the board Notify one")
        # the person who did it hears nothing; read marks clear the badge
        self.assertFalse(any("Notify one" in n["title"] for n in self._inbox(NEHA)["items"]))
        self.as_(PRIYA)
        self.assertEqual(self.client.post(f"{A}/notifications/read", json={}).json()["unread"], 0)
        self.assertEqual(self.client.get(f"{A}/notifications/unread").json()["unread"], 0)

    def test_assigned_and_updates_notify_the_other_side(self):
        b = self.board("Notify two", members=[RAHUL])
        t = self.ticket(b["id"], title="Check the shuttering")   # Neha assigns Rahul
        got = self._inbox(RAHUL)["items"][0]
        self.assertEqual((got["kind"], got["ticket_id"]), ("task_assigned", t["id"]))
        self.assertIn("assigned you T-", got["title"])
        self.assertIn("Board: Notify two", got["body"])
        # Rahul moves it: Neha (who made it) hears, Rahul doesn't
        self.as_(RAHUL)
        self.client.patch(f"{A}/tickets/{t['id']}", json={"status": "in_progress"})
        self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": "half the bay is done"})
        mine = [n for n in self._inbox(NEHA)["items"] if n["ticket_id"] == t["id"]]
        self.assertEqual(mine[-1]["body"], "Status: To do → In progress")
        self.assertIn("half the bay is done", mine[0]["body"])
        self.assertFalse(any(n["kind"] == "task_updated" and n["ticket_id"] == t["id"]
                             for n in self._inbox(RAHUL)["items"]))
        # reassigning tells the new assignee once, as an assignment
        self.client.patch(f"{A}/tickets/{t['id']}", json={"assignee": "Priya Singh", "deadline": "2026-12-24"})
        priya = [n for n in self._inbox(PRIYA)["items"] if n["ticket_id"] == t["id"]]
        self.assertEqual([n["kind"] for n in priya], ["task_assigned"])

    def test_requests_to_join_notify_managers_and_the_answer_notifies_the_asker(self):
        b = self.board("Notify three", visibility="listed")
        self.as_(DIYA)
        self.client.post(f"{A}/boards/{b['id']}/requests", json={"note": "I handle the MEP drawings"})
        req = self._inbox(NEHA)["items"][0]
        self.assertEqual(req["title"], "Diya Garg asked to join the board Notify three")
        self.assertIn("I handle the MEP drawings", req["body"])
        rid = self.client.get(f"{A}/boards/{b['id']}").json()["requests"][0]["id"]
        self.client.post(f"{A}/boards/{b['id']}/requests/{rid}", json={"approve": False})
        self.assertEqual(self._inbox(DIYA)["items"][0]["title"], "Your request to join Notify three was declined")

    def test_emails_go_out_after_commit_only_when_smtp_is_set(self):
        from app.services.voice import notify
        sent = []
        with mock.patch.object(notify, "_send_all", lambda emails: sent.extend(emails)), \
                mock.patch.object(notify.threading, "Thread",
                                  lambda target, args, **k: mock.Mock(start=lambda: target(*args))):
            b = self.board("Mail one")
            with mock.patch.dict("os.environ", {}, clear=False):
                import os
                os.environ.pop("SMTP_HOST", None)
                self.client.post(f"{A}/boards/{b['id']}/members", json={"user_id": PRIYA})
            self.assertEqual(sent, [])            # no SMTP: in the app only
            with mock.patch.dict("os.environ", {"SMTP_HOST": "smtp.example.com"}):
                self.client.post(f"{A}/boards/{b['id']}/members", json={"user_id": RAHUL})
                # a refused change sends nothing
                self.client.post(f"{A}/boards/{b['id']}/members", json={"user_id": 99999})
            self.assertEqual(sent, [("rahul.k@example.com", "Neha Sharma added you to the board Mail one",
                                     "You can now see and work on its tasks.")])

    def test_board_manager_can_delete_members_ticket(self):
        b = self.board("Plumbing", members=[RAHUL])
        self.as_(RAHUL)
        t = self.client.post(f"{A}/tickets", json={"title": "Fix the leak", "board_id": b["id"]}).json()
        self.as_(NEHA)
        self.assertTrue(self.client.get(f"{A}/tickets/{t['id']}").json()["can_delete"])
        self.assertEqual(self.client.delete(f"{A}/tickets/{t['id']}").status_code, 204)

    def test_links_only_to_tickets_you_can_see(self):
        b = self.board("Links")
        mine = self.ticket(b["id"])
        self.as_(DIYA)
        theirs = self.client.post(f"{A}/tickets", json={"title": "Private", "assignee": "Diya Garg"}).json()
        self.as_(NEHA)
        r = self.client.post(f"{A}/tickets/{mine['id']}/links", json={"ticket": theirs["key"], "kind": "relates to"})
        self.assertEqual(r.status_code, 404)

    def test_two_people_with_one_name_are_told_apart_by_email(self):
        with self.Session() as s:
            s.add_all([AuthUser(id=21, email="a.dev@local", display_name="Dev User", role_id=3),
                       AuthUser(id=22, email="b.dev@local", display_name="Dev User", role_id=3)])
            s.commit()
        t = self.client.post(f"{A}/tickets", json={"title": "Check shuttering", "assignee": "Dev User"}).json()
        self.assertIsNone(t["assignee_user_id"])            # two of them: not guessed
        t = self.client.post(f"{A}/tickets", json={"title": "Check shuttering", "assignee": "b.dev@local"}).json()
        self.assertEqual((t["assignee"], t["assignee_user_id"]), ("Dev User", 22))
        self.users[22] = AuthUser(id=22, email="b.dev@local", display_name="Dev User", role_id=3)
        self.as_(22)
        self.assertIn(t["id"], [x["id"] for x in self.client.get(f"{A}/tickets", params={"scope": "mine"}).json()["tickets"]])

    def test_admin_sees_every_board(self):
        h = self.board("Board only Neha knows")
        self.as_(ADMIN)
        self.assertIn(h["id"], self.board_ids())
        self.assertEqual(self.client.get(f"{A}/tickets", params={"board_id": h["id"]}).status_code, 200)

    def test_excel_for_a_board(self):
        from io import BytesIO
        from openpyxl import load_workbook
        b = self.board("Excel board")
        self.ticket(b["id"], title="Only this one")
        r = self.client.get(f"{A}/tickets/export", params={"scope": "board", "board_id": b["id"]})
        rows = list(load_workbook(BytesIO(r.content)).active.values)
        self.assertEqual([x[1] for x in rows[1:]], ["Only this one"])
        self.assertEqual(rows[1][-1], "Excel board")

    def test_team_lists_which_of_my_boards_people_are_on(self):
        b = self.board("Team list", members=[PRIYA])
        team = {u["id"]: u for u in self.client.get(f"{A}/team").json()}
        self.assertIn(b["id"], team[PRIYA]["boards"])
        self.assertNotIn(b["id"], team[DIYA]["boards"])


if __name__ == "__main__":
    unittest.main()
