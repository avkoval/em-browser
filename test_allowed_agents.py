"""Allowed agents (review 2026-12-16): a project that may use only its own models never reaches Claude.

Model: chapter `agent` (resolve-agent-in-force, start-agent, run-agent-on-inbox, show-agent-status), `server`
(start-review-server) and `voice` (install-agent-skill, report-voice-status). One test per scenario, named after it.
The fake `claude` and `codex` programs of test_agent record every call, so "Claude is never started" is checked on
what actually ran.
"""

import contextlib
import datetime
import io
import os
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import agent_runner
import analysis
import em_browser
import meeting
import voice
from test_agent import ROOT, TODAY, Project

CODEX_ONLY = "agent: {allowed: [codex], reads_outside_project: allowed, profile: inhouse}\n"


def claude_runs(p):
    return [r for r in p.runs() if "-p" in r["argv"]]


class ResolveAgentInForce(unittest.TestCase):
    def test_without_agent_settings_the_agent_is_claude_code_and_both_agents_are_allowed(self):
        conf = agent_runner.in_force({})
        self.assertEqual((conf["cli"], conf["allowed"], conf["restricted"]), ("claude", ["claude", "codex"], False))

    def test_a_project_that_allows_only_codex_runs_codex_and_never_claude(self):
        conf = agent_runner.in_force({"agent": {"allowed": ["codex"], "reads_outside_project": "allowed"}})
        self.assertEqual((conf["cli"], conf["allowed"], conf["restricted"]), ("codex", ["codex"], True))
        self.assertEqual(conf["said"], "this project allows only Codex")

    def test_choosing_an_agent_the_project_does_not_allow_is_refused(self):
        with self.assertRaises(agent_runner.AgentError) as caught:
            agent_runner.in_force({"agent": {"allowed": ["codex"], "cli": "claude"}})
        self.assertEqual(caught.exception.category, "forbidden")
        self.assertIn("agent cli claude is not allowed in this project (agent.allowed: codex)", str(caught.exception))

    def test_an_unknown_agent_in_the_allowed_list_is_refused(self):
        with self.assertRaises(agent_runner.AgentError) as caught:
            agent_runner.in_force({"agent": {"allowed": ["codex", "gemini"]}})
        self.assertEqual(caught.exception.category, "invalid")
        self.assertIn("agent.allowed lists claude and codex only, not gemini", str(caught.exception))

    def test_codex_runs_with_the_projects_profile_for_an_in_house_model(self):
        conf = agent_runner.in_force({"agent": {"allowed": ["codex"], "profile": "inhouse",
                                                "reads_outside_project": "allowed"}})
        argv = agent_runner.command(conf, "codex", Path("/p"), Path("/s.json"), Path("/o.json"))
        self.assertEqual(argv[argv.index("--profile") + 1], "inhouse")
        self.assertEqual(conf["label"], "Codex (codex), profile inhouse")

    def test_choosing_only_codex_without_restricting_the_project_still_allows_claude(self):
        conf = agent_runner.in_force({"agent": {"cli": "codex", "reads_outside_project": "allowed"}})
        self.assertEqual((conf["cli"], conf["allowed"], conf["restricted"]), ("codex", ["claude", "codex"], False))


class StartAgentCodexOnly(unittest.TestCase):
    def test_in_a_project_that_allows_only_codex_a_refused_codex_start_never_falls_back_to_claude(self):
        p = Project(self, config=CODEX_ONLY)
        with mock.patch.dict(os.environ, {"EM_BROWSER_CODEX": ""}), \
                mock.patch("agent_runner.shutil.which", return_value=None):
            with self.assertRaises(agent_runner.AgentError) as caught:
                agent_runner.start(p.model, p.review, p.cfg(), p.root)
        self.assertIn("Codex CLI (codex) not found; this project allows only Codex, so Claude is not used instead",
                      str(caught.exception))
        self.assertIsNone(agent_runner.running(p.root, p.review))
        self.assertEqual(claude_runs(p), [])

    def test_start_listening_in_a_project_that_allows_only_codex_starts_codex(self):
        from test_controls import Voice
        p = Project(self, config=CODEX_ONLY)
        Voice(self, p)
        events = voice.start_listening(p.model, p.review, p.cfg(), p.root)
        self.addCleanup(voice.stop_listening, p.root, p.review)
        started = [e for e in events if e["type"] == "agent/started"]
        self.assertEqual(len(started), 1, events)
        self.assertEqual(agent_runner.running(p.root, p.review)["cli"], "codex")
        self.assertEqual(claude_runs(p), [])


class RunAgentCodexOnly(unittest.TestCase):
    def test_in_a_project_that_allows_only_codex_every_run_is_a_codex_run_and_claude_is_never_started(self):
        p = Project(self, config=CODEX_ONLY)
        p.note()
        p.files.run(lambda review, model: analysis.request_summary(review, {p.review.name: review}, p.review.name,
                                                                   TODAY.isoformat()))
        os.environ["FAKE_MODE"] = "ack"
        runner = agent_runner.Runner(p.files, p.review, p.model, p.root, agent_runner.in_force(p.cfg()))
        runner.run_once()
        runs = p.runs()
        self.assertTrue(runs)
        for run in runs:
            self.assertEqual(run["argv"][:4], ["exec", "--sandbox", "read-only", "--ephemeral"])
            self.assertEqual(run["argv"][run["argv"].index("--profile") + 1], "inhouse")
        self.assertEqual(claude_runs(p), [])
        # even settings that name Claude cannot make a run start it
        runner.conf = {**runner.conf, "cli": "claude"}
        self.assertEqual(runner._run({}, ["N1"])["reason"], "claude is not allowed in this project")
        self.assertEqual(claude_runs(p), [])


class ShowAgentStatusCodexOnly(unittest.TestCase):
    def test_the_meeting_panel_names_the_agent_in_force_and_the_projects_restriction(self):
        from test_controls import client
        p = Project(self, config=CODEX_ONLY)
        shown = agent_runner.view(p.root, p.review, p.cfg())
        self.assertEqual((shown["name"], shown["restriction"]),
                         ("Codex (codex), profile inhouse", "this project allows only Codex"))
        self.assertIn("Codex (codex), profile inhouse · this project allows only Codex", client(p).get("/").text)


class StartReviewServerAgentLine(unittest.TestCase):
    def test_the_start_line_names_the_version_and_the_agent_in_force(self):
        p = Project(self, config=CODEX_ONLY)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = subprocess.Popen([sys.executable, "-m", "em_browser", "review", str(p.model), "--review",
                                   str(p.review), "--port", str(port)], cwd=p.root, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, env={**os.environ, "PYTHONPATH": str(ROOT)})
        lines = []
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not any(l.startswith("em-browser ") and "agent:" in l for l in lines):
                lines.append(server.stdout.readline().rstrip("\n"))
        finally:
            server.terminate()
            server.wait(10)
        self.assertIn(f"em-browser review: http://127.0.0.1:{port}/ (Ctrl+C stops)", lines)
        self.assertIn(f"em-browser {em_browser.__version__} · agent: Codex (codex), profile inhouse "
                      "(this project allows only Codex)", lines)


class InstallAgentSkillCodexOnly(unittest.TestCase):
    def test_in_a_project_that_allows_only_codex_the_skill_is_installed_for_codex_only(self):
        p = Project(self, config=CODEX_ONLY)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(voice.skill_cli(["skill", str(p.model), "--install", "--root", str(p.root)]), 0)
        self.assertTrue((p.root / ".agents" / "skills" / voice.SKILL / "SKILL.md").exists())
        self.assertFalse((p.root / ".claude" / "skills").exists())


class ReportVoiceStatusCodexOnly(unittest.TestCase):
    def test_a_voice_agent_the_project_does_not_allow_is_refused_when_it_reports(self):
        p = Project(self, config=CODEX_ONLY)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = voice.cli(["heard", str(p.model), "--review", str(p.review), "--root", str(p.root),
                              "--status", "listening", "--source", "meeting", "--agent", "claude"])
        self.assertEqual(code, 1)
        self.assertIn("forbidden", err.getvalue())
        self.assertIn("claude is not allowed in this project", err.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):            # Codex may report
            self.assertEqual(voice.cli(["heard", str(p.model), "--review", str(p.review), "--root", str(p.root),
                                        "--status", "listening", "--source", "meeting", "--agent", "codex"]), 0)


if __name__ == "__main__":
    unittest.main()
