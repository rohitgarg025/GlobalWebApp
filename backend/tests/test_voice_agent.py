"""Voice Assistant: deadline parsing, the built-in task rules, task cleaning, and the API against
a throwaway database. Claude is replaced with a fake, so no API key is needed.

Run: python -m unittest discover -s tests
"""
import io
import json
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
from app.services.voice import extract as ex
from app.services.voice import service as svc
from app.services.voice.config import settings
from app.services.voice.dates import resolve_deadline
from app.services.voice.extract_rules import extract_rules

THU = date(2026, 12, 10)


class DeadlineTests(unittest.TestCase):
    def test_spoken_deadlines(self):
        cases = {
            "by Friday": (date(2026, 12, 11), False),
            "next Friday": (date(2026, 12, 18), True),
            "Monday": (date(2026, 12, 14), False),
            "today": (THU, False),
            "EOD": (THU, False),
            "tomorrow": (date(2026, 12, 11), False),
            "kal tak": (date(2026, 12, 11), True),
            "parso": (date(2026, 12, 12), False),
            "end of month": (date(2026, 12, 31), False),
            "next week": (date(2026, 12, 18), True),
            "in 3 days": (date(2026, 12, 13), False),
            "in two weeks": (date(2026, 12, 24), True),
            "15th December": (date(2026, 12, 15), False),
            "Jan 5": (date(2027, 1, 5), False),
            "20/12": (date(2026, 12, 20), False),
            "2027-02-01": (date(2027, 2, 1), False),
            "sometime soon": (None, False),
        }
        for said, expected in cases.items():
            with self.subTest(said=said):
                self.assertEqual(resolve_deadline(said, THU), expected)

    def test_same_weekday_flagged(self):
        fri = date(2026, 12, 11)
        self.assertEqual(resolve_deadline("by Friday", fri), (fri, True))


NAMES = {"rahul", "priya", "ankit", "neha"}

# How Chrome returns dictation: lower case, a full stop at each pause (added by the app), no commas
BROWSER = ("okay so quick update. the login api is done i finished it yesterday. rahul is working on the "
           "payment gateway he's about 60% done. he will finish it by friday but he's waiting on the sandbox "
           "keys from finance. priya you're taking the dashboard redesign target is end of month. we discussed "
           "two options either the existing chart library which is faster or the new one which looks better but "
           "needs two more weeks. we decided to stay with the existing library. the push notifications nobody "
           "has picked that up yet it's urgent. ankit kal tak release notes bana dena. should we support the old "
           "android version")


class RulesTests(unittest.TestCase):
    """The built-in reader (no AI) on how people actually talk through work."""

    def rows(self, text):
        raw = extract_rules(text, NAMES)
        rows = [ex.clean_task(t, text, [], date(2026, 12, 11), "Neha Sharma") for t in raw.tasks]
        return raw, {r["task"]: r for r in rows}

    def test_site_update(self):
        raw, rows = self.rows(ex.SAMPLE_TRANSCRIPT)
        self.assertEqual(list(rows), ["Tower A slab shuttering", "BBS for the fourth floor beams", "MPR for this month",
                                      "Decide on podium", "Lift shaft hindrance", "Client ko mail bhej dena"])
        self.assertEqual((rows["Tower A slab shuttering"]["assignee"], rows["Tower A slab shuttering"]["status"]),
                         ("Neha Sharma", "done"))
        bbs = rows["BBS for the fourth floor beams"]
        self.assertEqual((bbs["assignee"], bbs["deadline"], bbs["progress_pct"], bbs["status"]),
                         ("Rahul", "2026-12-11", 60, "blocked"))
        self.assertIn("revised GFC drawings", bbs["blockers"])
        self.assertEqual(bbs["dependencies"], "Consultant")
        self.assertEqual((rows["MPR for this month"]["assignee"], rows["MPR for this month"]["deadline"]),
                         ("Priya", "2026-12-31"))
        podium = rows["Decide on podium"]["tradeoffs"]
        self.assertIn("faster but costs more", podium)
        self.assertIn("Decided: stay with RMC", podium)
        lift = rows["Lift shaft hindrance"]
        self.assertEqual((lift["assignee"], lift["priority"], lift["status"]), ("Unassigned", "critical", "not started"))
        self.assertEqual((rows["Client ko mail bhej dena"]["assignee"], rows["Client ko mail bhej dena"]["deadline"]),
                         ("Ankit", "2026-12-12"))
        self.assertEqual(raw.decisions, ["We decided to stay with RMC for now"])
        self.assertEqual(raw.open_questions, ["Do we start the fifth floor before the drawings come?"])
        for r in rows.values():  # every row is grounded in what was said
            self.assertNotIn("not clearly in transcript, verify", r["needs_review"], r["task"])

    def test_browser_dictation_without_punctuation_or_capitals(self):
        raw, rows = self.rows(BROWSER)
        self.assertEqual(list(rows), ["Login API", "Payment gateway", "Dashboard redesign", "Push notifications",
                                      "Release notes bana dena"])
        self.assertEqual(rows["Login API"]["assignee"], "Neha Sharma")
        pay = rows["Payment gateway"]
        self.assertEqual((pay["assignee"], pay["progress_pct"], pay["deadline"], pay["status"]),
                         ("Rahul", 60, "2026-12-11", "blocked"))
        self.assertEqual(pay["dependencies"], "Finance")
        dash = rows["Dashboard redesign"]
        self.assertEqual((dash["assignee"], dash["deadline"]), ("Priya", "2026-12-31"))
        self.assertIn("two more weeks", dash["tradeoffs"])
        self.assertEqual(rows["Release notes bana dena"]["assignee"], "Ankit")
        self.assertEqual(raw.open_questions, ["Should we support the old android version?"])
        self.assertEqual(raw.title, "Login API + 4 more")

    def test_hinglish(self):
        _, rows = self.rows("Main aaj shuttering ka kaam khatam kar diya. Rahul ko BBS parso tak bhejna hai. "
                            "Priya, client ko mail bhej dena kal tak. Lift ka hindrance abhi bhi ruka hua hai "
                            "waiting for the consultant.")
        self.assertEqual(rows["Shuttering ka kaam"]["status"], "done")
        self.assertIsNone(rows["Shuttering ka kaam"]["deadline"])          # "aaj" was when, not a deadline
        self.assertEqual((rows["BBS bhejna hai"]["assignee"], rows["BBS bhejna hai"]["deadline"]), ("Rahul", "2026-12-13"))
        self.assertEqual(rows["Lift ka hindrance"]["status"], "blocked")

    def test_two_people_in_one_sentence(self):
        _, rows = self.rows("Rahul is on the column BBS and Priya will do the slab BBS by Monday.")
        self.assertEqual({r["assignee"] for r in rows.values()}, {"Rahul", "Priya"})
        self.assertEqual(rows["Slab BBS"]["deadline"], "2026-12-14")

    def test_lower_case_names_the_app_does_not_know(self):
        raw = extract_rules("suresh is working on the site report. meena you're taking the invoices target is "
                            "friday. vikram kal tak drawings bhej dena. payment is done. testing will finish monday.",
                            known_names=set())
        owners = {t.task: t.assignee for t in raw.tasks}
        self.assertEqual(owners["Site report"], "Suresh")
        self.assertEqual(owners["Invoices"], "Meena")
        self.assertEqual(owners["Drawings bhej dena"], "Vikram")
        self.assertIsNone(owners["Payment"])           # a thing, not a person
        self.assertNotIn("Testing", owners.values())

    def test_assign_without_to(self):
        raw = extract_rules("Hello can you assign diya that she has to create the MPR module by 10th of January.", set())
        self.assertEqual(raw.tasks[0].assignee, "Diya")
        self.assertEqual(raw.tasks[0].deadline_said, "by 10th of January")
        self.assertEqual(raw.tasks[0].task, "Create the MPR module")
        raw = extract_rules("Rahul ko bolo ki usko BBS revise karna hai parso tak.", {"rahul"})
        self.assertEqual((raw.tasks[0].task, raw.tasks[0].assignee), ("BBS revise karna hai", "Rahul"))

    def test_small_talk_makes_no_tasks(self):
        raw = extract_rules("Hi everyone. Good morning. Quick update from my side.", NAMES)
        self.assertEqual(raw.tasks, [])
        self.assertEqual(raw.title, "Voice update")


class BrowserModelTests(unittest.TestCase):
    """The answer of the on-device model in the browser (web/voice_ai.js): all strings, "" = not said."""

    SPEECH = ("Hello can you assigned Diya that asked to create an empier module and uski deadline Hogi 10th of "
              "January, jo apne reports hoti hai unka input leke unko consolidated report mein form karna hai")
    ANSWER = {"engine": "webllm", "title": "MPR module for Diya", "tasks": [{
        "task": "Build an MPR module that consolidates all project reports", "assignee": "Diya",
        "deadline_said": "10th of January", "status": "not started", "progress_pct": "", "priority": "",
        "details": "Take each report as input; one sheet per report", "tradeoffs": "", "blockers": "",
        "dependencies": "", "source_quote": "assigned Diya that asked to create an empier module"}],
        "decisions": [], "open_questions": [""]}

    def test_rephrased_task_is_kept_and_checked(self):
        res = ex.extract(self.SPEECH, [], THU, "Neha", set(), self.ANSWER)
        t = res["tasks"][0]
        self.assertEqual(res["extractor"], "webllm")
        self.assertEqual(t["task"], "Build an MPR module that consolidates all project reports")
        self.assertEqual((t["assignee"], t["deadline"], t["status"]), ("Diya", "2027-01-10", "not started"))
        self.assertEqual(t["details"], "Take each report as input; one sheet per report")
        self.assertIsNone(t["tradeoffs"])                  # "" became "not said"
        self.assertEqual(t["needs_review"], [])            # its quote is really in the speech
        self.assertEqual(res["open_questions"], [])

    def test_made_up_quote_is_flagged(self):
        bad = {**self.ANSWER, "tasks": [{**self.ANSWER["tasks"][0], "source_quote": "Diya will deploy the server"}]}
        t = ex.extract(self.SPEECH, [], THU, "Neha", set(), bad)["tasks"][0]
        self.assertIn("not clearly in transcript, verify", t["needs_review"])

    def test_garbage_falls_back_to_server_rules(self):
        for junk in ({"tasks": "nope"}, {"engine": "webllm"}, None):
            res = ex.extract(self.SPEECH, [], THU, "Neha", {"diya"}, junk)
            self.assertEqual(res["extractor"], "rules")
            self.assertEqual(res["tasks"][0]["assignee"], "Diya")

    def test_odd_values_are_tamed(self):
        raw = ex.parse_client_extraction({"engine": "chrome-ai", "tasks": [
            {"task": "Pour slab", "progress_pct": "about 40%", "assignee": None},
            {"task": "   "}, "not a dict"], "decisions": ["ok", 5], "title": ""})
        self.assertEqual([t.task for t in raw.tasks], ["Pour slab"])
        self.assertEqual((raw.tasks[0].progress_pct, raw.tasks[0].assignee), (40, None))
        self.assertEqual((raw.decisions, raw.title), (["ok"], "Pour slab"))


class ClaudeCallTests(unittest.TestCase):
    """What exactly goes to Claude, with a fake Anthropic client."""

    SPEECH = BrowserModelTests.SPEECH

    def _fake_anthropic(self, parsed=None, error=None):
        calls = {}

        class Messages:
            def parse(self, **kw):
                calls.update(kw)
                if error:
                    raise error
                return mock.Mock(parsed_output=parsed, stop_reason="end_turn",
                                 usage=mock.Mock(input_tokens=900, output_tokens=300))

        fake = mock.Mock(return_value=mock.Mock(messages=Messages()))
        return fake, calls

    def test_request(self):
        import anthropic
        answer = ex.RawExtraction(title="MPR module", tasks=[ex.RawTask(
            task="Build an MPR module that consolidates all project reports", assignee="Diya",
            deadline_said="10th of January", status="not started",
            details="Input: each project report; One sheet per report",
            source_quote="assigned Diya that asked to create an empier module")])
        fake, calls = self._fake_anthropic(parsed=answer)
        with mock.patch.object(anthropic, "Anthropic", fake), mock.patch.object(settings, "extractor", "claude"):
            res = ex.extract(self.SPEECH, [], THU, "Neha Sharma", set(), None, ["Diya Garg", "Rahul Kumar"])
        user = calls["messages"][0]["content"]
        self.assertEqual(calls["model"], settings.model)
        self.assertEqual(calls["output_config"], {"effort": "medium"})
        self.assertIs(calls["output_format"], ex.RawExtraction)
        self.assertEqual(calls["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertIn("Today is 2026-12-10 (Thursday). The speaker is Neha Sharma.", user)
        self.assertIn("Team members (spell names like this): Diya Garg, Rahul Kumar.", user)
        self.assertIn("'empier'", user)                                   # the glossary goes along
        self.assertIn(self.SPEECH, user)
        self.assertIn("One row per deliverable", calls["system"][0]["text"])
        t = res["tasks"][0]
        self.assertEqual((res["extractor"], res["notice"]), ("claude", None))
        self.assertEqual((t["assignee"], t["deadline"], t["needs_review"]), ("Diya", "2027-01-10", []))

    def test_effort_can_be_switched_off(self):
        import anthropic
        fake, calls = self._fake_anthropic(parsed=ex.RawExtraction(title="x"))
        with mock.patch.object(anthropic, "Anthropic", fake), mock.patch.object(settings, "effort", None):
            ex.call_claude("hello", THU, "Neha")
        self.assertNotIn("output_config", calls)

    def test_errors_become_plain_messages(self):
        import anthropic
        import httpx
        resp = httpx.Response(401, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
        fake, _ = self._fake_anthropic(error=anthropic.AuthenticationError("bad key", response=resp, body=None))
        with mock.patch.object(anthropic, "Anthropic", fake):
            with self.assertRaisesRegex(ex.VoiceAIError, "API key is missing or invalid"):
                ex.call_claude("hello", THU, "Neha")

    def test_falls_back_to_browser_answer_then_rules(self):
        def down(*a, **k):
            raise ex.VoiceAIError("Claude API error (529). Try again shortly.")
        with mock.patch.object(settings, "extractor", "claude"), mock.patch.object(ex, "call_claude", down):
            res = ex.extract(self.SPEECH, [], THU, "Neha", set(), BrowserModelTests.ANSWER)
            self.assertEqual(res["extractor"], "webllm")
            self.assertNotIn("529", res["notice"])  # no error codes on screen
            res = ex.extract(self.SPEECH, [], THU, "Neha", {"diya"}, None)
            self.assertEqual(res["extractor"], "rules")

    def test_claude_beats_the_browser_answer(self):
        claude = ex.RawExtraction(title="t", tasks=[ex.RawTask(task="From Claude", source_quote="assigned Diya")])
        with mock.patch.object(settings, "extractor", "claude"), \
             mock.patch.object(ex, "call_claude", lambda *a, **k: claude):
            res = ex.extract(self.SPEECH, [], THU, "Neha", set(), BrowserModelTests.ANSWER)
        self.assertEqual((res["extractor"], res["tasks"][0]["task"]), ("claude", "From Claude"))


class CleaningTests(unittest.TestCase):
    def setUp(self):
        self.raw = ex.RawExtraction.model_validate(ex.SAMPLE_EXTRACTION)
        self.text = ex.SAMPLE_TRANSCRIPT

    def _clean(self, raw):
        return ex.clean_task(raw, self.text, [], THU, "Neha Sharma")

    def test_sample_rows(self):
        rows = {r["task"]: r for r in (self._clean(t) for t in self.raw.tasks)}
        slab = rows["Tower A slab shuttering"]
        self.assertEqual((slab["assignee"], slab["status"], slab["progress_pct"]), ("Neha Sharma", "done", 100))
        bbs = rows["BBS for fourth floor beams"]
        self.assertEqual(bbs["deadline"], "2026-12-11")
        self.assertEqual((bbs["status"], bbs["progress_pct"]), ("in progress", 60))
        self.assertEqual(rows["Monthly progress report"]["deadline"], "2026-12-31")
        lift = rows["Resolve lift shaft hindrance"]
        self.assertEqual((lift["assignee"], lift["priority"]), ("Unassigned", "critical"))
        self.assertIn("no owner", lift["needs_review"])
        self.assertIn("check deadline date", rows["Email the client"]["needs_review"])
        for r in rows.values():
            self.assertFalse(any("transcript" in n for n in r["needs_review"]), r["task"])

    def test_invented_task_is_flagged(self):
        r = self._clean(ex.RawTask(task="Pour fifth floor slab", assignee="Rahul",
                                   source_quote="Rahul will pour the fifth floor slab on Monday"))
        self.assertIn("not clearly in transcript, verify", r["needs_review"])

    def test_wrong_llm_date_loses_to_code(self):
        r = self._clean(ex.RawTask(task="BBS", deadline_said="by Friday", deadline_iso="2026-12-25",
                                   source_quote="will finish it by Friday"))
        self.assertEqual(r["deadline"], "2026-12-11")

    def test_bad_values_are_tamed(self):
        r = self._clean(ex.RawTask(task="x", status="WIP", progress_pct=250, priority="whenever",
                                   assignee="rahul kumar", source_quote="x"))
        self.assertEqual((r["status"], r["progress_pct"], r["priority"], r["assignee"]),
                         ("done", 100, None, "Rahul Kumar"))

    def test_duplicates_merge_later_status_wins(self):
        a = self._clean(ex.RawTask(task="BBS for fourth floor beams", assignee="Rahul", status="in progress",
                                   source_quote="Rahul is doing the BBS for the fourth floor beams"))
        b = self._clean(ex.RawTask(task="BBS for 4th floor beams", status="blocked", deadline_said="by Friday",
                                   source_quote="will finish it by Friday"))
        merged = ex.merge_tasks([a, b])
        self.assertEqual(len(merged), 1)
        self.assertEqual((merged[0]["status"], merged[0]["deadline"]), ("blocked", "2026-12-11"))
        self.assertNotIn("no deadline", merged[0]["needs_review"])


class VoiceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        engine = create_engine(f"sqlite:///{cls.tmp}/test.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)
        cls._patches = [
            mock.patch.object(svc, "SessionLocal", cls.Session),       # background task
            mock.patch.object(svc, "today", lambda: THU),
        ]
        for p in cls._patches:
            p.start()

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        cls.user = AuthUser(id=1, email="neha@example.com", display_name="Neha Sharma", role_id=1)
        with cls.Session() as s:
            s.add_all([AuthUser(id=1, email="neha@example.com", display_name="Neha Sharma", role_id=1),
                       AuthUser(id=2, email="other@example.com", display_name="Other", role_id=1),
                       AuthUser(id=3, email="rahul.k@example.com", display_name="Rahul Kumar", role_id=1),
                       AuthUser(id=4, email="priya@example.com", display_name=None, role_id=1)])
            s.commit()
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
        self.modules[:] = [MODULE_VOICE_AGENT]
        self.user.id = 1

    def _say(self, text=BROWSER, conversation_id=None, **extra):
        data = {"text": text, "spoken": "true", "duration_s": "41.6", **extra}
        if conversation_id:
            data["conversation_id"] = str(conversation_id)
        return self.client.post("/api/voice-agent/turns", data=data)

    def test_voice_note_becomes_task_table(self):
        segs = json.dumps([[0.0, 3.1, "okay so quick update"], [3.5, 8.0, "the login api is done i finished it yesterday"],
                           [8.4, 14.0, "rahul is working on the payment gateway he's about 60% done"]])
        r = self._say(segments=segs)
        self.assertEqual(r.status_code, 201, r.text)
        body = r.json()
        self.assertEqual((body["turn"]["status"], body["turn"]["input_type"], body["turn"]["duration_s"]),
                         ("extracting", "voice", 41.6))
        turn = self.client.get(f"/api/voice-agent/turns/{body['turn']['id']}").json()
        self.assertEqual(turn["status"], "done", turn)
        self.assertEqual(turn["result"]["extractor"], "rules")
        tasks = {t["task"]: t for t in turn["result"]["tasks"]}
        self.assertEqual(tasks["Login API"]["assignee"], "Neha Sharma")
        self.assertEqual(tasks["Payment gateway"]["assignee"], "Rahul Kumar")   # lower-case speech -> the app user
        self.assertEqual(tasks["Payment gateway"]["said_at"], "00:08")
        conv = self.client.get(f"/api/voice-agent/conversations/{body['conversation']['id']}").json()
        self.assertEqual(conv["title"], "Login API + 4 more")

    def test_browser_model_answer_is_used(self):
        tid = self._say(BrowserModelTests.SPEECH, extraction=json.dumps(BrowserModelTests.ANSWER)).json()["turn"]["id"]
        turn = self.client.get(f"/api/voice-agent/turns/{tid}").json()
        self.assertEqual(turn["result"]["extractor"], "webllm")
        self.assertEqual(turn["result"]["tasks"][0]["task"], "Build an MPR module that consolidates all project reports")
        x = self.client.get(f"/api/voice-agent/turns/{tid}/download?format=csv").content.decode("utf-8-sig")
        self.assertTrue(x.startswith("Task,Details,Assigned to"))
        self.assertIn("one sheet per report", x)
        # unusable JSON from the browser: the server reads the tasks itself
        tid = self._say("Rahul will send the drawings by Monday.", extraction="{not json").json()["turn"]["id"]
        self.assertEqual(self.client.get(f"/api/voice-agent/turns/{tid}").json()["result"]["extractor"], "rules")

    def test_people(self):
        self.assertTrue({"Neha", "Rahul", "Priya"} <= set(self.client.get("/api/voice-agent/people").json()))

    def test_known_names_come_from_app_users(self):
        with self.Session() as s:
            self.assertTrue({"neha", "rahul", "priya", "other"} <= svc.known_names(s))

    def test_typed_update_and_follow_up_in_same_conversation(self):
        first = self.client.post("/api/voice-agent/turns", data={"text": ex.SAMPLE_TRANSCRIPT}).json()
        cid = first["conversation"]["id"]
        self.assertEqual(first["turn"]["input_type"], "text")
        self.assertEqual(self._say(conversation_id=cid).status_code, 201)
        conv = self.client.get(f"/api/voice-agent/conversations/{cid}").json()
        self.assertEqual([t["input_type"] for t in conv["turns"]], ["text", "voice"])
        listed = {c["id"]: c for c in self.client.get("/api/voice-agent/conversations").json()}
        self.assertEqual(listed[cid]["turn_count"], 2)

    def test_claude_reader(self):
        with mock.patch.object(settings, "extractor", "claude"), \
             mock.patch.object(ex, "call_claude", lambda *a, **k: ex.RawExtraction.model_validate(ex.SAMPLE_EXTRACTION)):
            tid = self._say(ex.SAMPLE_TRANSCRIPT).json()["turn"]["id"]
        turn = self.client.get(f"/api/voice-agent/turns/{tid}").json()
        self.assertEqual(turn["result"]["extractor"], "claude")
        self.assertEqual(turn["result"]["title"], "Tower A site update")
        self.assertEqual(len(turn["result"]["tasks"]), 6)

    def test_downloads(self):
        tid = self._say(ex.SAMPLE_TRANSCRIPT).json()["turn"]["id"]
        x = self.client.get(f"/api/voice-agent/turns/{tid}/download")
        self.assertEqual(x.status_code, 200)
        self.assertIn('filename="Tower_A_slab_shuttering_5_more_', x.headers["content-disposition"])
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(x.content))
        self.assertEqual(wb.sheetnames, ["Tasks", "Decisions & questions", "Transcript"])
        self.assertEqual(wb["Tasks"].cell(1, 3).value, "Assigned to")
        self.assertEqual(wb["Tasks"].max_row, 1 + 6)
        c = self.client.get(f"/api/voice-agent/turns/{tid}/download?format=csv")
        self.assertTrue(c.content.decode("utf-8-sig").startswith("Task,Details,Assigned to,Deadline"))
        self.assertEqual(self.client.get(f"/api/voice-agent/turns/{tid}/download?format=pdf").status_code, 422)

    def test_claude_down_falls_back_instead_of_failing(self):
        def busy(*a, **k):
            raise ex.VoiceAIError("Claude is busy (rate limited). Try again in a minute.")
        with mock.patch.object(settings, "extractor", "claude"), mock.patch.object(ex, "call_claude", busy):
            tid = self.client.post("/api/voice-agent/turns", data={"text": "Rahul will finish BBS by Friday"}).json()["turn"]["id"]
        t = self.client.get(f"/api/voice-agent/turns/{tid}").json()
        self.assertEqual((t["status"], t["result"]["extractor"]), ("done", "rules"))
        # people get a short, standard notice; the rate-limit detail stays in the server log
        self.assertEqual(t["result"]["notice"],
                         "The AI reader isn't available right now, so a simpler reader was used. Check the tasks before saving.")
        self.assertNotIn("rate limited", str(t))
        self.assertEqual(t["result"]["tasks"][0]["assignee"], "Rahul Kumar")
        self.assertEqual(self.client.get(f"/api/voice-agent/turns/{tid}/download").status_code, 200)

    def test_retry_after_an_unexpected_failure(self):
        with mock.patch.object(ex, "read_tasks", mock.Mock(side_effect=RuntimeError("boom"))):
            tid = self.client.post("/api/voice-agent/turns", data={"text": "Rahul will finish BBS by Friday"}).json()["turn"]["id"]
        failed = self.client.get(f"/api/voice-agent/turns/{tid}").json()
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"], "Task Management isn't working right now. Please try again in a moment.")
        self.assertNotIn("boom", str(failed))
        self.assertEqual(self.client.get(f"/api/voice-agent/turns/{tid}/download").status_code, 409)
        self.assertEqual(self.client.post(f"/api/voice-agent/turns/{tid}/retry").status_code, 200)
        self.assertEqual(self.client.get(f"/api/voice-agent/turns/{tid}").json()["status"], "done")

    def test_settings_say_who_reads(self):
        self.assertEqual(self.client.get("/api/voice-agent/settings").json()["reader"], "rules")
        with mock.patch.object(settings, "extractor", "claude"):
            self.assertEqual(self.client.get("/api/voice-agent/settings").json()["reader"], "claude")

    def test_claude_gets_team_names(self):
        seen = {}

        def fake(transcript, today, speaker, team=None):
            seen["team"] = team
            return ex.RawExtraction.model_validate(ex.SAMPLE_EXTRACTION)
        with mock.patch.object(settings, "extractor", "claude"), mock.patch.object(ex, "call_claude", fake):
            self._say(ex.SAMPLE_TRANSCRIPT)
        self.assertIn("Rahul Kumar", seen["team"])
        self.assertIn("Neha Sharma", seen["team"])

    def test_unexpected_error_does_not_leave_turn_spinning(self):
        with mock.patch.object(ex, "read_tasks", mock.Mock(side_effect=RuntimeError("boom"))):
            tid = self.client.post("/api/voice-agent/turns", data={"text": "hello"}).json()["turn"]["id"]
        self.assertEqual(self.client.get(f"/api/voice-agent/turns/{tid}").json()["status"], "failed")

    def test_validation(self):
        self.assertEqual(self.client.post("/api/voice-agent/turns", data={"text": "  "}).status_code, 422)
        self.assertEqual(self.client.post("/api/voice-agent/turns", data={}).status_code, 422)
        self.assertEqual(self.client.post("/api/voice-agent/turns", data={"text": "x" * 20_001}).status_code, 422)
        self.assertEqual(self.client.post("/api/voice-agent/turns",
                                          data={"text": "x", "conversation_id": "9999"}).status_code, 404)
        # junk segments are ignored, not an error
        self.assertEqual(self._say(segments="not json").status_code, 201)

    def test_rename_and_delete(self):
        cid = self.client.post("/api/voice-agent/turns", data={"text": "x"}).json()["conversation"]["id"]
        r = self.client.patch(f"/api/voice-agent/conversations/{cid}", json={"title": "  Site visit 11 Dec "})
        self.assertEqual(r.json()["title"], "Site visit 11 Dec")
        self.assertEqual(self.client.delete(f"/api/voice-agent/conversations/{cid}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/voice-agent/conversations/{cid}").status_code, 404)

    def test_conversations_are_private(self):
        cid = self.client.post("/api/voice-agent/turns", data={"text": "x"}).json()["conversation"]["id"]
        tid = self.client.get(f"/api/voice-agent/conversations/{cid}").json()["turns"][0]["id"]
        self.user.id = 2
        self.assertEqual(self.client.get(f"/api/voice-agent/conversations/{cid}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/voice-agent/turns/{tid}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/voice-agent/turns/{tid}/download").status_code, 404)
        self.assertNotIn(cid, [c["id"] for c in self.client.get("/api/voice-agent/conversations").json()])

    def test_module_permission(self):
        self.modules[:] = []
        self.assertEqual(self.client.get("/api/voice-agent/conversations").status_code, 403)


if __name__ == "__main__":
    unittest.main()
