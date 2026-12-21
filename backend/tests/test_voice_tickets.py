"""Voice Assistant tickets: follow-up questions for missing owners and deadlines, answers by voice
or tap, creating tickets, the shared list, and updates by voice or text. Uses the built-in rules
(no API key); Claude's answers are faked where its path is tested.

Run: python -m unittest discover -s tests
"""
import shutil
import tempfile
import unittest
from datetime import date
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db.database import Base, get_db
from app.db.models import AuthUser
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.modules import MODULE_VOICE_AGENT
from app.services.voice import service as svc
from app.services.voice import tickets as tk
from app.services.voice.config import settings

THU = date(2026, 12, 10)
A = "/api/voice-agent"

# Two tasks: the first has an owner but no deadline, the second neither.
SPEECH = ("Rahul is doing the BBS for the fourth floor beams. "
          "The lift shaft hindrance, nobody has picked it up yet, it's urgent.")


class TicketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        engine = create_engine(f"sqlite:///{cls.tmp}/t.db", connect_args={"check_same_thread": False})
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
            s.add_all([
                AuthUser(id=1, email="neha@example.com", display_name="Neha Sharma", role_id=1),
                AuthUser(id=2, email="rahul.k@example.com", display_name="Rahul Kumar", role_id=1),
                AuthUser(id=3, email="priya@example.com", display_name="Priya Singh", role_id=1),
                AuthUser(id=4, email="diya@example.com", display_name="Diya Garg", role_id=1),
            ])
            s.commit()
        cls.user = AuthUser(id=1, email="neha@example.com", display_name="Neha Sharma", role_id=1)
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: cls.user
        cls.modules = [MODULE_VOICE_AGENT]
        app.dependency_overrides[get_current_user_modules] = lambda: cls.modules
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        for p in cls._patches:
            p.stop()
        app.dependency_overrides.clear()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.user.id, self.user.display_name = 1, "Neha Sharma"
        self.modules[:] = [MODULE_VOICE_AGENT]

    def as_user(self, uid, name):
        self.user.id, self.user.display_name = uid, name

    def speak(self, text=SPEECH):
        tid = self.client.post(f"{A}/turns", data={"text": text, "spoken": "true"}).json()["turn"]["id"]
        turn = self.client.get(f"{A}/turns/{tid}").json()
        self.assertEqual(turn["status"], "done", turn)
        return tid, turn["result"]["tasks"]

    # ── follow-up questions ──────────────────────────────────────────────────

    def test_missing_owner_and_deadline_are_asked_for(self):
        tid, tasks = self.speak()
        self.assertEqual([t["task"] for t in tasks], ["BBS for the fourth floor beams", "Lift shaft hindrance"])
        self.assertEqual(tasks[0]["assignee"], "Rahul Kumar")       # matched to the app user
        self.assertEqual(tasks[0]["assignee_user_id"], 2)
        self.assertEqual(tasks[0]["questions"], ["deadline"])
        self.assertEqual(tasks[1]["questions"], ["assignee", "deadline"])
        r = self.client.post(f"{A}/turns/{tid}/tickets")
        self.assertEqual(r.status_code, 409)
        self.assertIn("by when", r.json()["detail"])

    def test_spoken_answers_fill_the_gaps_in_order(self):
        tid, _ = self.speak()
        r = self.client.post(f"{A}/turns/{tid}/answer", json={"text": "by Friday", "spoken": True})
        tasks = r.json()["result"]["tasks"]
        self.assertEqual(tasks[0]["deadline"], "2026-12-11")      # the first task waiting for a date
        self.assertEqual(tasks[0]["questions"], [])
        self.assertEqual(tasks[1]["questions"], ["assignee", "deadline"])
        r = self.client.post(f"{A}/turns/{tid}/answer", json={"text": "Diya ko de do, Monday tak", "spoken": True})
        t = r.json()["result"]["tasks"][1]
        self.assertEqual((t["assignee"], t["assignee_user_id"], t["deadline"]), ("Diya Garg", 4, "2026-12-14"))
        self.assertEqual(t["questions"], [])
        self.assertNotIn("no owner", t["needs_review"])

    def test_one_answer_for_everything(self):
        tid, _ = self.speak("Prepare the MPR for tower A. Send the revised drawings to the client.")
        r = self.client.post(f"{A}/turns/{tid}/answer", json={"text": "all of them to Priya by Monday"})
        tasks = r.json()["result"]["tasks"]
        self.assertTrue(all(t["assignee"] == "Priya Singh" and t["deadline"] == "2026-12-14" for t in tasks))

    def test_anyone_can_be_assigned_and_me_means_the_speaker(self):
        tid, _ = self.speak("Order the shuttering plywood. Check the site drainage.")
        tasks = self.client.post(f"{A}/turns/{tid}/answer", json={"text": "Suresh, by tomorrow"}).json()["result"]["tasks"]
        self.assertEqual((tasks[0]["assignee"], tasks[0].get("assignee_user_id")), ("Suresh", None))  # no login
        tasks = self.client.post(f"{A}/turns/{tid}/answer", json={"text": "I'll do it by Monday"}).json()["result"]["tasks"]
        self.assertEqual((tasks[1]["assignee"], tasks[1]["assignee_user_id"]), ("Neha Sharma", 1))

    def test_unclear_answer_says_so(self):
        tid, _ = self.speak()
        r = self.client.post(f"{A}/turns/{tid}/answer", json={"text": "hmm let me think"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("Rahul, by Friday", r.json()["detail"])

    def test_claude_reads_answers_when_on(self):
        tid, _ = self.speak()
        fake = [tk._Fill(task_number=2, assignee="Diya", deadline_said="10th of January"),
                tk._Fill(task_number=1, deadline_said="kal")]
        with mock.patch.object(settings, "extractor", "claude"), \
             mock.patch.object(tk, "_claude_fills", lambda *a, **k: fake):
            tasks = self.client.post(f"{A}/turns/{tid}/answer",
                                     json={"text": "lift wala Diya ko, 10 Jan tak, BBS kal"}).json()["result"]["tasks"]
        self.assertEqual(tasks[0]["deadline"], "2026-12-11")
        self.assertEqual((tasks[1]["assignee"], tasks[1]["deadline"]), ("Diya Garg", "2027-01-10"))

    # ── taps and creating tickets ────────────────────────────────────────────

    def test_taps_then_create(self):
        tid, _ = self.speak()
        self.client.patch(f"{A}/turns/{tid}/tasks/0", json={"deadline": "2026-12-18"})
        r = self.client.patch(f"{A}/turns/{tid}/tasks/1", json={"assignee": "priya", "deadline": "2026-12-12",
                                                                "title": "Resolve the lift shaft hindrance"})
        t = r.json()["result"]["tasks"][1]
        self.assertEqual((t["assignee"], t["assignee_user_id"], t["questions"]), ("Priya Singh", 3, []))
        self.assertEqual(self.client.patch(f"{A}/turns/{tid}/tasks/0", json={"deadline": "18/12"}).status_code, 409)
        r = self.client.post(f"{A}/turns/{tid}/tickets")
        self.assertEqual(r.status_code, 201, r.text)
        made = r.json()["tickets"]
        self.assertEqual([m["title"] for m in made], ["BBS for the fourth floor beams", "Resolve the lift shaft hindrance"])
        self.assertTrue(made[0]["key"].startswith("T-"))
        self.assertEqual((made[1]["assignee"], made[1]["priority"], made[1]["status"]), ("Priya Singh", "critical", "todo"))
        self.assertTrue(all(t.get("ticket_id") for t in r.json()["turn"]["result"]["tasks"]))
        self.assertEqual(self.client.post(f"{A}/turns/{tid}/tickets").status_code, 409)       # nothing new
        self.assertEqual(self.client.patch(f"{A}/turns/{tid}/tasks/0", json={"title": "x"}).status_code, 409)
        history = self.client.get(f"{A}/tickets/{made[0]['id']}").json()["updates"]
        self.assertIn("Created from a voice update, assigned to Rahul Kumar, due 18 Dec", history[0]["summary"])

    def test_skipped_tasks_are_left_out(self):
        tid, _ = self.speak()
        self.client.patch(f"{A}/turns/{tid}/tasks/1", json={"skip": True})
        self.client.patch(f"{A}/turns/{tid}/tasks/0", json={"deadline": "2026-12-18"})
        made = self.client.post(f"{A}/turns/{tid}/tickets").json()["tickets"]
        self.assertEqual(len(made), 1)

    def _ticket(self, title="Fix the drainage", assignee="Rahul", deadline="2026-12-18"):
        tid, _ = self.speak(f"{title}.")
        self.client.patch(f"{A}/turns/{tid}/tasks/0", json={"assignee": assignee, "deadline": deadline})
        return self.client.post(f"{A}/turns/{tid}/tickets").json()["tickets"][0]

    # ── the list ─────────────────────────────────────────────────────────────

    def test_list_views_and_order(self):
        late = self._ticket("Submit the overdue BOQ", "Rahul", "2026-12-01")
        soon = self._ticket("Check the column shuttering", "Neha", "2026-12-11")
        later = self._ticket("Book the crane", "Suresh", "2026-12-30")
        res = self.client.get(f"{A}/tickets?view=open").json()
        ids = [t["id"] for t in res["tickets"]]
        self.assertLess(ids.index(late["id"]), ids.index(soon["id"]))              # overdue first
        self.assertLess(ids.index(soon["id"]), ids.index(later["id"]))             # then by deadline
        self.assertTrue(next(t for t in res["tickets"] if t["id"] == late["id"])["overdue"])
        mine = [t["id"] for t in self.client.get(f"{A}/tickets?view=mine").json()["tickets"]]
        self.assertIn(soon["id"], mine)
        self.assertNotIn(later["id"], mine)
        overdue = [t["id"] for t in self.client.get(f"{A}/tickets?view=overdue").json()["tickets"]]
        self.assertIn(late["id"], overdue)
        self.assertGreaterEqual(res["counts"]["overdue"], 1)
        found = self.client.get(f"{A}/tickets?view=all&q=crane").json()["tickets"]
        self.assertEqual([t["id"] for t in found], [later["id"]])
        by_key = self.client.get(f"{A}/tickets?view=all&q={later['key']}").json()["tickets"]
        self.assertEqual([t["id"] for t in by_key], [later["id"]])
        self.assertEqual(self.client.get(f"{A}/tickets?view=nonsense").status_code, 422)

    # ── editing and updates ──────────────────────────────────────────────────

    def test_edit_records_history(self):
        t = self._ticket()
        r = self.client.patch(f"{A}/tickets/{t['id']}", json={"status": "done"}).json()
        self.assertEqual((r["status"], r["progress_pct"]), ("done", 100))
        self.assertIsNotNone(r["closed_at"])
        changes = r["updates"][-1]["changes"]
        self.assertIn({"field": "status", "from": "todo", "to": "done"}, changes)
        r = self.client.patch(f"{A}/tickets/{t['id']}", json={"assignee": "diya", "status": "in_progress"}).json()
        self.assertEqual((r["assignee"], r["assignee_user_id"], r["closed_at"]), ("Diya Garg", 4, None))
        self.assertEqual(self.client.patch(f"{A}/tickets/{t['id']}", json={"status": "parked"}).status_code, 409)

    def test_assignee_updates_by_voice(self):
        t = self._ticket()
        self.as_user(2, "Rahul Kumar")
        r = self.client.post(f"{A}/tickets/{t['id']}/updates",
                             json={"text": "70 percent done, waiting for the steel from the vendor", "spoken": True}).json()
        # blocked is a flag on the card, not a column: the ticket moves to In progress
        self.assertEqual((r["progress_pct"], r["status"], r["blocked"]), (70, "in_progress", True))
        self.assertIn("steel", r["blockers"])
        last = r["updates"][-1]
        self.assertEqual((last["author"], last["via"]), ("Rahul Kumar", "voice"))
        self.assertIn({"field": "status", "from": "todo", "to": "in_progress"}, last["changes"])
        r = self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": "Steel aa gaya, kaam chal raha hai"}).json()
        self.assertEqual((r["status"], r["blockers"], r["blocked"]), ("in_progress", None, False))
        r = self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": "Sent it to the PM for approval"}).json()
        self.assertEqual(r["status"], "in_review")
        r = self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": "All done, khatam"}).json()
        self.assertEqual((r["status"], r["progress_pct"]), ("done", 100))

    def test_update_can_move_the_deadline(self):
        t = self._ticket()
        r = self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": "Need more time, will finish by next Friday"}).json()
        self.assertEqual(r["deadline"], "2026-12-18")
        r = self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": "Will finish by Monday"}).json()
        self.assertEqual(r["deadline"], "2026-12-14")
        self.assertIn({"field": "deadline", "from": "2026-12-18", "to": "2026-12-14"}, r["updates"][-1]["changes"])

    def test_plain_comment_changes_nothing(self):
        t = self._ticket()
        r = self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": "Spoke to the site engineer about it"}).json()
        self.assertEqual((r["status"], r["updates"][-1]["changes"]), ("todo", []))
        self.assertEqual(self.client.post(f"{A}/tickets/{t['id']}/updates", json={"text": " "}).status_code, 422)

    def test_claude_reads_updates_when_on(self):
        t = self._ticket()
        read = tk._UpdateRead(summary="Rebar is fixed on half the slab; concrete pour waits for the RMC truck.",
                              status=None, progress_pct=50, blockers="Waiting for the RMC truck")
        with mock.patch.object(settings, "extractor", "claude"), \
             mock.patch.object(tk, "_claude_update", lambda *a, **k: read):
            r = self.client.post(f"{A}/tickets/{t['id']}/updates",
                                 json={"text": "aadha slab ka sariya ho gaya, RMC truck ka wait", "spoken": True}).json()
        self.assertEqual((r["status"], r["progress_pct"], r["blockers"]), ("in_progress", 50, "Waiting for the RMC truck"))
        self.assertEqual(r["updates"][-1]["summary"], read.summary)

    def test_only_the_creator_deletes(self):
        t = self._ticket()
        self.as_user(2, "Rahul Kumar")
        self.assertEqual(self.client.delete(f"{A}/tickets/{t['id']}").status_code, 403)
        self.as_user(1, "Neha Sharma")
        self.assertEqual(self.client.delete(f"{A}/tickets/{t['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"{A}/tickets/{t['id']}").status_code, 404)

    def test_team_list(self):
        names = [p["name"] for p in self.client.get(f"{A}/team").json()]
        self.assertIn("Diya Garg", names)

    def test_two_people_with_one_name_are_not_guessed(self):
        with self.Session() as s:
            s.add(AuthUser(id=9, email="rahul.m@example.com", display_name="Rahul Mehta", role_id=1))
            s.commit()
            try:
                self.assertIsNone(tk.match_user(s, "Rahul"))
                self.assertEqual(tk.match_user(s, "rahul mehta").id, 9)
            finally:
                s.query(AuthUser).filter(AuthUser.id == 9).delete()
                s.commit()

    def test_module_permission(self):
        self.modules[:] = []
        self.assertEqual(self.client.get(f"{A}/tickets").status_code, 403)


    # ── board: subtasks, links, manual create, Excel ──────────────────────────

    def test_subtasks_show_on_the_parent_card(self):
        p = self._ticket()
        r = self.client.post(f"{A}/tickets", json={"title": "Cut and bend 16mm bars", "parent_id": p["id"],
                                                   "assignee": "diya", "deadline": "2026-12-12"})
        self.assertEqual(r.status_code, 201, r.text)
        sub = r.json()
        self.assertEqual((sub["parent_key"], sub["assignee"]), (p["key"], "Diya Garg"))
        self.client.post(f"{A}/tickets", json={"title": "Check bar schedule", "parent_id": p["id"], "status": "done"})
        board = self.client.get(f"{A}/tickets").json()["tickets"]
        card = next(t for t in board if t["id"] == p["id"])
        self.assertEqual((card["subtasks_done"], card["subtasks_total"]), (1, 2))
        self.assertNotIn(sub["id"], [t["id"] for t in board])                  # not its own card...
        found = self.client.get(f"{A}/tickets", params={"q": "16mm"}).json()["tickets"]
        self.assertEqual([t["id"] for t in found], [sub["id"]])                 # ...but searchable
        full = self.client.get(f"{A}/tickets/{p['id']}").json()
        self.assertEqual([s["title"] for s in full["subtasks"]], ["Cut and bend 16mm bars", "Check bar schedule"])
        self.assertEqual(self.client.post(f"{A}/tickets", json={"title": "x", "parent_id": sub["id"]}).status_code, 409)
        self.assertEqual(self.client.post(f"{A}/tickets", json={"title": " "}).status_code, 409)
        # deleting the parent takes its subtasks with it
        self.assertEqual(self.client.delete(f"{A}/tickets/{p['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"{A}/tickets/{sub['id']}").status_code, 404)

    def test_linked_work_items_read_both_ways(self):
        a, b = self._ticket(), self._ticket()
        r = self.client.post(f"{A}/tickets/{a['id']}/links", json={"ticket": b["key"], "kind": "is blocked by"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual([(l["kind"], l["ticket"]["key"]) for l in r.json()["links"]], [("is blocked by", b["key"])])
        other = self.client.get(f"{A}/tickets/{b['id']}").json()
        self.assertEqual([(l["kind"], l["ticket"]["key"]) for l in other["links"]], [("blocks", a["key"])])
        self.assertEqual(self.client.post(f"{A}/tickets/{b['id']}/links",
                                          json={"ticket": a["key"], "kind": "relates to"}).status_code, 409)
        self.assertEqual(self.client.post(f"{A}/tickets/{a['id']}/links",
                                          json={"ticket": "T-99999", "kind": "relates to"}).status_code, 404)
        self.assertEqual(self.client.post(f"{A}/tickets/{a['id']}/links",
                                          json={"ticket": a["key"], "kind": "relates to"}).status_code, 409)
        link_id = other["links"][0]["id"]
        r = self.client.delete(f"{A}/tickets/{b['id']}/links/{link_id}").json()
        self.assertEqual(r["links"], [])

    def test_board_status_columns(self):
        t = self._ticket()
        for s in ("in_progress", "in_review", "done", "todo"):
            self.assertEqual(self.client.patch(f"{A}/tickets/{t['id']}", json={"status": s}).json()["status"], s)
        self.assertEqual(self.client.patch(f"{A}/tickets/{t['id']}", json={"status": "blocked"}).status_code, 409)

    def test_excel_of_all_tickets(self):
        from io import BytesIO
        from openpyxl import load_workbook
        p = self._ticket()
        self.client.post(f"{A}/tickets", json={"title": "Sub one", "parent_id": p["id"]})
        r = self.client.get(f"{A}/tickets/export")
        self.assertEqual(r.status_code, 200)
        self.assertIn("tickets_", r.headers["content-disposition"])
        ws = load_workbook(BytesIO(r.content)).active
        rows = list(ws.values)
        self.assertEqual(rows[0][:4], ("Key", "Title", "Description", "Status"))
        keys = [x[0] for x in rows[1:]]
        i = keys.index(p["key"])
        self.assertEqual((rows[i + 2][1], rows[i + 2][10]), ("Sub one", p["key"]))   # subtask right under it

    def test_the_screens_calls_end_to_end(self):
        """The calls the app makes, in order: speak → tap a field → answer → create → list → open
        → tap-edit → spoken update → finish."""
        tid, _ = self.speak()
        # tap: clear and then set a deadline on draft 1, "Nobody yet" then a typed name on draft 2
        self.client.patch(f"{A}/turns/{tid}/tasks/0", json={"deadline": None})
        r = self.client.patch(f"{A}/turns/{tid}/tasks/1", json={"assignee": ""})
        self.assertEqual(r.json()["result"]["tasks"][1]["assignee"], "Unassigned")
        r = self.client.patch(f"{A}/turns/{tid}/tasks/1", json={"assignee": "Suresh (site)", "deadline": "2026-12-12"})
        self.assertEqual(r.json()["result"]["tasks"][1]["questions"], [])
        self.client.post(f"{A}/turns/{tid}/answer", json={"text": "kal tak", "spoken": True})
        r = self.client.post(f"{A}/turns/{tid}/tickets")
        self.assertEqual(r.status_code, 201, r.text)
        made = r.json()["tickets"]
        self.assertTrue(all(t["ticket_id"] for t in r.json()["turn"]["result"]["tasks"]))
        ids = {t["id"] for t in made}
        listed = self.client.get(f"{A}/tickets", params={"view": "open"}).json()
        self.assertTrue(ids <= {t["id"] for t in listed["tickets"]})
        self.assertIn("overdue", listed["counts"])
        tk_id = made[0]["id"]
        t = self.client.get(f"{A}/tickets/{tk_id}").json()
        self.assertEqual(t["updates"][0]["via"], "system")
        # field taps on the ticket page
        t = self.client.patch(f"{A}/tickets/{tk_id}", json={"priority": None, "blockers": "Waiting for steel"}).json()
        self.assertEqual(t["blockers"], "Waiting for steel")
        t = self.client.patch(f"{A}/tickets/{tk_id}", json={"blockers": None, "status": "in_progress"}).json()
        self.assertEqual((t["blockers"], t["status"]), (None, "in_progress"))
        t = self.client.post(f"{A}/tickets/{tk_id}/updates", json={"text": "half ho gaya", "spoken": True}).json()
        self.assertEqual(t["updates"][-1]["via"], "voice")
        t = self.client.patch(f"{A}/tickets/{tk_id}", json={"progress_pct": 100, "status": "done"}).json()
        self.assertEqual(t["status"], "done")
        self.assertIn(tk_id, {x["id"] for x in self.client.get(f"{A}/tickets", params={"view": "done"}).json()["tickets"]})

if __name__ == "__main__":
    unittest.main()
