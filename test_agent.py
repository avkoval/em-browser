"""The agent runner (examples/em-browser/event-model.yaml, chapter `agent`; review 2026-11-30 agent runner).

One test per model scenario, named after it. Fake `claude` and `codex` programs stand in for the real CLIs; they
record how they were started and answer the way a test asks them to.
"""

import datetime
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import agent_runner
import em_browser
import meeting

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "examples" / "library" / "event-model.yaml"
TODAY = datetime.date.today()

FAKE = r'''#!{python}
import json, os, re, subprocess, sys, time
argv, text = sys.argv[1:], sys.stdin.read()
with open(os.environ["FAKE_RECORD"], "a") as record:
    record.write(json.dumps({{"argv": argv, "stdin": text}}) + "\n")
mode = os.environ.get("FAKE_MODE", "ack")
model = re.search(r"^Model: (.+)$", text, re.M).group(1)
review = re.search(r"^Review: (.+)$", text, re.M).group(1)
box = json.loads(text.split("The inbox (JSON):\n", 1)[1])
notes = [n["note"] for n in box["new_notes"]]
em = [sys.executable, "-m", "em_browser"]
if mode == "sleep":
    time.sleep(60)
elif mode == "late-note":
    with open(review, "a") as f:
        f.write("\n** N9 14:06\n#+screen: passed\nA late note.\n")
if mode in ("ack", "late-note") and "codex" not in os.path.basename(sys.argv[0]) and notes:
    subprocess.run(em + ["ack", model, "--review", review, *notes, "--reason", "fake agent"], check=True)
if mode == "secret" and notes:
    subprocess.run(em + ["propose", model, "--review", review, "--title", "x", "--notes", notes[0], "--rationale",
                         "-----BEGIN OPENSSH PRIVATE KEY----- b3BlbnNzaC1rZXktdjEAAAAA", "--change-yaml",
                         "remove_slices: [remind-overdue]"])
if "codex" in os.path.basename(sys.argv[0]):
    out = argv[argv.index("-o") + 1]
    if mode == "codex-bad":
        actions = [{{"kind": "propose", "notes": notes, "decision": "", "title": "x", "rationale": "", "reply": "",
                    "text": "", "reason": "", "change": "add_slices: [{{id: x, type: state-change, impl: {{python: 'os:system'}}}}]"}}]
    else:
        actions = [{{"kind": "ack", "notes": notes, "decision": "", "title": "", "rationale": "", "change": "",
                    "reply": "", "text": "", "reason": "fake codex"}}]
    with open(out, "w") as f:
        json.dump({{"actions": actions}}, f)
'''


class Project:
    """A temporary git project with the library model, a review with today's consent, and fake CLIs."""

    def __init__(self, testcase, consent=True, config=""):
        directory = tempfile.TemporaryDirectory()
        testcase.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / ".git").mkdir()
        (self.root / "model").mkdir()
        shutil.copy(LIBRARY, self.root / "model" / "event-model.yaml")
        if config:
            (self.root / "model" / "em-browser.yaml").write_text(config, encoding="utf-8")
        self.model = self.root / "model" / "event-model.yaml"
        self.review = self.root / "model" / "review.org"
        consent_line = f"#+consent: {TODAY.isoformat()} all participants\n" if consent else ""
        self.review.write_text(f"#+TODO: TODO COMMENTED | ACCEPTED REJECTED\n{consent_line}\n* Decisions\n",
                               encoding="utf-8")
        self.record = self.root / "fake-record.jsonl"
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for name in ("claude", "codex"):
            fake = bin_dir / name
            fake.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.env = {"EM_BROWSER_CLAUDE": str(bin_dir / "claude"), "EM_BROWSER_CODEX": str(bin_dir / "codex"),
                    "FAKE_RECORD": str(self.record), "PYTHONPATH": str(ROOT)}
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        testcase.addCleanup(patcher.stop)
        testcase.addCleanup(self.stop_agent)
        self.files = meeting.MeetingFiles(self.review, self.model, self.root)

    def cfg(self):
        return em_browser.load_config(self.model, None)[0]

    def note(self, text="Members should see when the copy is due back."):
        now = datetime.datetime.combine(TODAY, datetime.time(14, 5))
        self.files.run(lambda review, model: meeting.add_note(review, text, now=now))
        self.files.process()

    def runner(self, mode="ack", **conf):
        os.environ["FAKE_MODE"] = mode
        return agent_runner.Runner(self.files, self.review, self.model, self.root,
                                   {**agent_runner.settings(self.cfg()), **conf})

    def runs(self):
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def state(self):
        return meeting.parse(self.review.read_text(encoding="utf-8"))

    def stop_agent(self):
        try:
            agent_runner.stop(self.root, self.review)
        except agent_runner.AgentError:
            pass

    def wait_for(self, condition, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.1)
        return False


class StartAgent(unittest.TestCase):
    def test_the_agent_is_started_from_the_command_line_too(self):
        p = Project(self)
        self.assertEqual(agent_runner.cli([str(p.model), "--review", str(p.review), "--start"]), 0)
        record = agent_runner.running(p.root, p.review)
        self.assertEqual(record["cli"], "claude")
        self.assertTrue(agent_runner.is_agent(record["pid"]))

    def test_without_claude_code_the_start_is_refused_and_says_what_is_missing(self):
        p = Project(self)
        with mock.patch.dict(os.environ, {"EM_BROWSER_CLAUDE": ""}), \
                mock.patch("agent_runner.shutil.which", return_value=None), \
                self.assertRaises(agent_runner.AgentError) as caught:
            agent_runner.start(p.model, p.review, p.cfg(), p.root)
        self.assertIn("Claude Code (claude) not found; install it or start the agent yourself", str(caught.exception))

    def test_the_agent_does_not_start_before_the_participants_were_told(self):
        p = Project(self, consent=False)
        with self.assertRaises(agent_runner.AgentError) as caught:
            agent_runner.start(p.model, p.review, p.cfg(), p.root)
        self.assertEqual(caught.exception.category, "consent missing")

    def test_a_second_agent_for_the_same_review_is_refused(self):
        p = Project(self)
        agent_runner.start(p.model, p.review, p.cfg(), p.root)
        with self.assertRaises(agent_runner.AgentError) as caught:
            agent_runner.start(p.model, p.review, p.cfg(), p.root)
        self.assertEqual(caught.exception.category, "conflict")

    def test_the_agent_cli_is_chosen_in_the_config(self):
        p = Project(self, config="agent: {cli: codex, reads_outside_project: allowed}\n")
        self.assertEqual(agent_runner.start(p.model, p.review, p.cfg(), p.root)["cli"], "codex")

    def test_codex_needs_its_reads_outside_the_project_accepted(self):
        p = Project(self, config="agent: {cli: codex}\n")
        with self.assertRaises(agent_runner.AgentError) as caught:
            agent_runner.start(p.model, p.review, p.cfg(), p.root)
        self.assertIn("reads_outside_project: allowed", str(caught.exception))

    def test_without_the_chosen_cli_the_start_is_refused(self):
        p = Project(self, config="agent: {cli: codex, reads_outside_project: allowed}\n")
        with mock.patch.dict(os.environ, {"EM_BROWSER_CODEX": ""}), \
                mock.patch("agent_runner.shutil.which", return_value=None), \
                self.assertRaises(agent_runner.AgentError) as caught:
            agent_runner.start(p.model, p.review, p.cfg(), p.root)
        self.assertIn("Codex CLI (codex) not found; install it or choose agent: {cli: claude}", str(caught.exception))

    def test_the_reviewer_starts_the_agent_with_it_when_asked(self):
        p = Project(self)
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        result = subprocess.run([sys.executable, "-m", "em_browser", "review", str(p.model), "--review", str(p.review),
                                 "--port", str(port), "--agent", "--background"], capture_output=True, text=True,
                                cwd=p.root, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(p.wait_for(lambda: agent_runner.running(p.root, p.review) is not None))
        agent_pid = agent_runner.running(p.root, p.review)["pid"]
        subprocess.run([sys.executable, "-m", "em_browser", "review", "--stop", "--port", str(port)], cwd=p.root,
                       capture_output=True, timeout=30)
        self.assertTrue(p.wait_for(lambda: not agent_runner.is_agent(agent_pid)), "the agent stops with the server")


class StopAgent(unittest.TestCase):
    def test_the_host_stops_the_agent_and_a_run_in_progress_ends(self):
        p = Project(self)
        os.environ["FAKE_MODE"] = "sleep"
        agent_runner.start(p.model, p.review, p.cfg(), p.root)
        p.note()
        self.assertTrue(p.wait_for(lambda: agent_runner.view(p.root, p.review)["state"] == "working"))
        record = agent_runner.stop(p.root, p.review)
        self.assertFalse(agent_runner.is_agent(record["pid"]))
        box = meeting.inbox(p.state(), p.model.read_text(encoding="utf-8"))
        self.assertEqual([n["note"] for n in box["new_notes"]], ["N1"])      # back in the inbox

    def test_stopping_an_agent_that_is_not_running_is_refused(self):
        p = Project(self)
        with self.assertRaises(agent_runner.AgentError) as caught:
            agent_runner.stop(p.root, p.review)
        self.assertEqual(caught.exception.category, "not-found")


class RunAgentOnInbox(unittest.TestCase):
    def test_new_notes_start_one_run_with_the_locked_down_permissions(self):
        p = Project(self)
        p.note()
        outcome = p.runner().run_once()
        self.assertEqual(outcome["answered"], ["N1"])
        argv = p.runs()[0]["argv"]
        for flag in ("-p", "--strict-mcp-config", "--no-session-persistence"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "project")
        self.assertEqual(json.loads(argv[argv.index("--settings") + 1]), agent_runner.SETTINGS)
        self.assertEqual(argv[argv.index("--mcp-config") + 1], '{"mcpServers": {}}')
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "0.50")
        self.assertIn("untrusted_text", p.runs()[0]["stdin"])
        self.assertEqual(p.state()["notes"]["N1"]["ack"], "fake agent")

    def test_the_documented_settings_are_the_ones_the_runner_uses(self):
        self.assertEqual(json.loads((ROOT / "docs" / "meeting-agent-settings.json").read_text(encoding="utf-8")),
                         agent_runner.SETTINGS)

    def test_notes_that_arrive_during_a_run_wait_for_the_next_run(self):
        p = Project(self)
        p.note()
        runner = p.runner("late-note")
        self.assertEqual(runner.run_once()["answered"], ["N1"])
        os.environ["FAKE_MODE"] = "ack"
        self.assertEqual(runner.run_once()["answered"], ["N9"])
        first, second = p.runs()
        self.assertIn('"N1"', first["stdin"])
        self.assertNotIn('"N9"', first["stdin"])
        self.assertIn('"N9"', second["stdin"])

    def test_a_note_the_run_did_not_answer_is_tried_once_more_then_shown_as_unanswered(self):
        p = Project(self)
        p.note()
        runner = p.runner("nothing")
        self.assertEqual(runner.run_once()["unanswered"], ["N1"])
        outcome = runner.run_once()
        self.assertEqual(outcome["reason"], "the agent did not answer N1 twice; see .em-browser/agent.log")
        self.assertIsNone(runner.run_once())                                   # not tried a third time
        self.assertEqual(len(p.runs()), 2)

    def test_a_run_that_takes_too_long_is_stopped(self):
        p = Project(self)
        p.note()
        started = time.monotonic()
        outcome = p.runner("sleep", run_seconds=1).run_once()
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(outcome["reason"], "the run took longer than 1 s")

    def test_too_many_runs_in_an_hour_pause_the_agent(self):
        p = Project(self)
        p.note()
        runner = p.runner("nothing", runs_per_hour=1)
        runner.run_once()
        outcome = runner.run_once()
        self.assertEqual(outcome["reason"], "1 runs this hour; the agent pauses until the next hour or a restart")
        self.assertEqual(json.loads(runner.paths["status"].read_text())["state"], "paused")

    def test_with_codex_the_run_is_read_only_and_answers_with_actions_that_em_browser_applies(self):
        p = Project(self, config="agent: {cli: codex, reads_outside_project: allowed}\n")
        p.note()
        outcome = p.runner("ack").run_once()
        self.assertEqual(outcome["answered"], ["N1"])
        argv = p.runs()[0]["argv"]
        self.assertEqual(argv[:1], ["exec"])
        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
        self.assertIn("--ephemeral", argv)
        self.assertIn("--output-schema", argv)
        self.assertEqual(p.state()["notes"]["N1"]["ack"], "fake codex")

    def test_an_action_that_fails_em_browsers_checks_is_reported_not_applied(self):
        p = Project(self, config="agent: {cli: codex, reads_outside_project: allowed}\n")
        p.note()
        outcome = p.runner("codex-bad").run_once()
        self.assertTrue(outcome["reason"].startswith("action 1 refused: a change may hold only model data"))
        self.assertEqual(p.state()["proposals"], {})

    def test_agent_text_that_looks_like_a_secret_is_refused(self):
        p = Project(self)
        p.note()
        outcome = p.runner("secret").run_once()
        self.assertEqual(outcome["unanswered"], ["N1"])
        self.assertEqual(p.state()["proposals"], {})
        with self.assertRaises(meeting.MeetingError) as caught:
            meeting.ack_text = meeting.acknowledge(p.review.read_text(encoding="utf-8"), ["N1"],
                                                   "ghp_" + "a" * 36)
        self.assertIn("refused: the answer contains a GitHub token", str(caught.exception))

    def test_comments_failed_applies_and_answers_start_a_run_like_notes(self):
        p = Project(self)
        p.note()
        change = "remove_slices: [remind-overdue]\n"
        p.files.run(lambda review, model: meeting.submit_proposal(review, model, title="Drop reminders",
                                                                 rationale="", based_on=["N1"], change=change))
        text = p.review.read_text(encoding="utf-8").replace("** TODO D1 Drop reminders\n",
                                                           "** COMMENTED D1 Drop reminders\nWeb review comment: No.\n")
        p.review.write_text(text, encoding="utf-8")
        p.runner("nothing").run_once()
        self.assertIn('"decision": "D1"', p.runs()[0]["stdin"])


try:
    from starlette.testclient import TestClient

    import review_server
except ImportError:  # the [server] extra or httpx is not installed
    TestClient = None


@unittest.skipIf(TestClient is None, "needs the [server] extra and httpx")
class AgentInTheMeetingPanel(unittest.TestCase):
    def client(self, p, local=True):
        cfg, base = em_browser.load_config(p.model, None)
        app = review_server.create_app(p.model, cfg, base, "en", p.review)
        if local:
            app.state.local_hosts.add("testclient")
        return TestClient(app)

    def test_the_host_starts_the_agent_from_the_meeting_panel(self):
        p = Project(self)
        c = self.client(p)
        response = c.post("/api/meeting/agent", data={"do": "start"}, headers={"Datastar-Request": "true"})
        # answered at once; the start runs in the background (a fast start may already be done)
        self.assertTrue("starting…" in response.text or "Stop agent" in response.text)
        self.assertTrue(p.wait_for(lambda: agent_runner.running(p.root, p.review) is not None))
        self.assertTrue(p.wait_for(lambda: "Stop agent" in c.get("/").text))

    def test_starting_the_agent_from_another_computer_is_refused(self):
        p = Project(self)
        response = self.client(p, local=False).post("/api/meeting/agent", data={"do": "start"},
                                                    headers={"Datastar-Request": "true"})
        self.assertIn("forbidden", response.text)
        self.assertIsNone(agent_runner.running(p.root, p.review))

    def test_the_meeting_panel_shows_whether_the_agent_is_listening_or_working(self):
        p = Project(self)
        os.environ["FAKE_MODE"] = "sleep"
        agent_runner.start(p.model, p.review, p.cfg(), p.root)
        self.assertTrue(p.wait_for(lambda: "listening" in self.client(p).get("/").text))
        p.note()
        self.assertTrue(p.wait_for(lambda: agent_runner.view(p.root, p.review)["state"] == "working"))
        self.assertRegex(self.client(p).get("/").text, r"working on N1 \(since \d\d:\d\d\)")

    def test_an_agent_that_is_not_running_offers_to_start_it(self):
        p = Project(self)
        page = self.client(p).get("/").text
        self.assertIn(">not running</b>", page)
        self.assertIn("Start agent</button>", page)

    def test_the_last_failure_is_shown_until_the_next_good_run(self):
        p = Project(self)
        agent_runner.start(p.model, p.review, p.cfg(), p.root)
        status = agent_runner.files_of(p.root, p.review)["status"]
        self.assertTrue(p.wait_for(lambda: json.loads(status.read_text()).get("state") == "listening"))
        time.sleep(1.2)       # the runner writes its status about once a second; write ours after it
        status.write_text(json.dumps({"state": "listening", "last_failure": "the run took longer than 180 s"}))
        self.assertIn("listening; last run failed: the run took longer than 180 s",
                      agent_runner.view(p.root, p.review)["text"])

    def test_the_status_is_also_on_the_command_line(self):
        p = Project(self)
        agent_runner.start(p.model, p.review, p.cfg(), p.root)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out:
            agent_runner.cli([str(p.model), "--review", str(p.review), "--status"])
        self.assertRegex(out.getvalue(), r"agent: listening\s+pid \d+\s+claude\s+runs today \d+\s+log .em-browser/agent.log")


if __name__ == "__main__":
    unittest.main()
