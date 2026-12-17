"""The agent runner (chapter `agent`; review 2026-11-30 agent runner): em-browser starts the meeting agent itself.

A background process watches the agent inbox. When items arrive it runs the agent once for that batch (D1): Claude
Code headless (``claude -p``) with the meeting agent's locked-down permissions, answering through em-browser's
meeting commands (D3); or Codex read-only (``codex exec --sandbox read-only``), answering with JSON actions that
em-browser checks and applies itself (D8). The run uses the user's own CLI login; em-browser holds no keys (D2).
Limits per run and per hour (D5); a pid file, a status file and ``.em-browser/agent.log`` like the server (D6).
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import meeting
import server_control

COMMANDS = ("inbox", "propose", "revise", "ack", "ask", "flag", "summarise")
DEFAULTS = {"cli": "claude", "model": None, "run_seconds": 180, "run_budget_usd": 0.5, "runs_per_hour": 30,
            "reads_outside_project": None}
# The meeting agent's permissions for Claude Code (meeting review D12); docs/meeting-agent-settings.json is this.
SETTINGS = {"permissions": {"defaultMode": "dontAsk", "allow": [f"Bash(em-browser {c} *)" for c in COMMANDS],
                            "deny": ["Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "mcp__*"]}}
INSTRUCTIONS = Path(__file__).resolve().parent / "em_browser_ui" / "agent" / "instructions.md"
_TEXT = {"type": "string"}
_LIST = {"type": "array", "items": {"type": "string"}}
# Codex answers in this form (--output-schema): every field present, empty when an action does not use it.
ACTION_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["actions"],
    "properties": {"actions": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["kind", "notes", "decision", "title", "rationale", "change", "reply", "text", "reason",
                     "summary"],
        "properties": {"kind": {"type": "string", "enum": ["propose", "revise", "ask", "ack", "flag", "summarise"]},
                       "notes": _LIST, "decision": _TEXT, "title": _TEXT, "rationale": _TEXT,
                       "change": _TEXT, "reply": _TEXT, "text": _TEXT, "reason": _TEXT, "summary": _TEXT}}}}}


class AgentError(ValueError):
    def __init__(self, category: str, message: str):
        super().__init__(f"{category}: {message}")
        self.category = category


def settings(cfg: dict) -> dict:
    return {**DEFAULTS, **(cfg.get("agent") or {})}


AGENTS = ("claude", "codex")
NAMES = {"claude": "Claude Code (claude)", "codex": "Codex (codex)"}
LABELS = {"claude": "Claude Code", "codex": "Codex"}


def in_force(cfg: dict) -> dict:
    """resolve-agent-in-force: the agent settings with the agent that runs and the agents the project allows (review
    2026-12-16, allowed agents, D1-D3). ``agent.allowed`` lists the agents that may see the project; without it both
    may. The agent in force is ``agent.cli`` when allowed, else the first allowed one; nothing falls back to Claude.
    Raises AgentError: ``invalid`` for an unknown name in ``allowed``, ``forbidden`` for a ``cli`` it does not allow."""
    conf = settings(cfg)
    explicit = (cfg.get("agent") or {}).get("cli")
    allowed = conf.get("allowed")
    if allowed is None:
        allowed = list(AGENTS)
    elif not isinstance(allowed, list) or not allowed or not all(isinstance(a, str) for a in allowed):
        raise AgentError("invalid", "agent.allowed is a list of agents: claude, codex")
    unknown = [a for a in allowed if a not in AGENTS]
    if unknown:
        raise AgentError("invalid", f"agent.allowed lists claude and codex only, not {', '.join(unknown)}")
    if explicit and explicit in AGENTS and explicit not in allowed:
        raise AgentError("forbidden", f"agent cli {explicit} is not allowed in this project "
                                      f"(agent.allowed: {', '.join(allowed)})")
    cli = explicit or ("claude" if "claude" in allowed else allowed[0])
    restricted = set(allowed) != set(AGENTS)
    label = NAMES.get(cli, cli)
    if cli == "codex" and conf.get("profile"):
        label += f", profile {conf['profile']}"
    if conf.get("model"):
        label += f", model {conf['model']}"
    said = f"this project allows only {' and '.join(LABELS[a] for a in allowed)}" if restricted else ""
    return {**conf, "cli": cli, "allowed": allowed, "restricted": restricted, "label": label, "said": said}


def agent_line(cfg: dict) -> str:
    """The agent in force in one line, for the start line, the Meeting panel and --status (D4)."""
    try:
        conf = in_force(cfg)
    except AgentError as exc:
        return f"agent: error: {str(exc).split(': ', 1)[1]}"
    return f"agent: {conf['label']}" + (f" ({conf['said']})" if conf["said"] else "")


def executable(cli: str) -> str | None:
    return os.environ.get(f"EM_BROWSER_{cli.upper()}") or shutil.which(cli)


def files_of(root: Path, review: Path) -> dict:
    folder = server_control.state_dir(root)
    stem = review.stem
    return {"pid": folder / f"agent-{stem}.pid", "status": folder / f"agent-{stem}.status.json",
            "log": folder / "agent.log"}


def check_can_start(conf: dict, state: dict, today: datetime.date, box: dict | None = None) -> str:
    """D7 and D8/Q4: the chosen CLI exists, today's consent is recorded, Codex only with the reads accepted.

    After a meeting, an inbox holding only what the analysis sent needs no consent line for today (meeting analysis
    review 2026-12-16, D8): those notes went to the agent under their own meeting's consent.
    """
    cli = conf["cli"]
    if cli not in ("claude", "codex"):
        raise AgentError("invalid", f"agent cli is claude or codex, not {cli}")
    only = conf.get("restricted") and "claude" not in conf.get("allowed", AGENTS)
    instead = "; this project allows only Codex, so Claude is not used instead" if only else ""
    exe = executable(cli)
    if not exe:
        raise AgentError("not-found", "Claude Code (claude) not found; install it or start the agent yourself "
                                      "(AGENTS.md, meeting mode)" if cli == "claude" else
                         "Codex CLI (codex) not found" + (instead or "; install it or choose agent: {cli: claude}"))
    if cli == "codex" and conf.get("reads_outside_project") != "allowed":
        raise AgentError("invalid", "Codex can read files outside the project and `codex exec` cannot limit that; "
                                    "set agent: {cli: codex, reads_outside_project: allowed} in em-browser.yaml to "
                                    "accept it (agent runner review, D9 and Q4)" + instead)
    import analysis
    after_meeting = box is not None and items_of(box) and analysis.only_analysis_items(box)
    if not meeting.today_consent(state, today) and not after_meeting:
        raise AgentError("consent missing", "record that the participants were told before starting the agent")
    return exe


# --- one run --------------------------------------------------------------------------------------------------------

def items_of(box: dict) -> list[str]:
    """The inbox as item ids: notes, commented and failed proposals, answered questions, summary requests."""
    return ([n["note"] for n in box["new_notes"]] + [p["decision"] for p in box["commented_proposals"]]
            + [p["decision"] for p in box["failed_proposals"]] + [q["question"] for q in box["answered_questions"]]
            + [s["summary"] for s in box.get("summary_requests") or []])


def prompt(box: dict, model: Path, review: Path, cli: str) -> str:
    how = (f"Answer with em-browser's commands, for example:\n"
           f"  em-browser propose {model} --review {review} --title '…' --notes N3 --rationale '…' --change-yaml '…'\n"
           f"  em-browser ack {model} --review {review} N4 --reason '…'\n"
           f"  em-browser summarise {model} --review {review} S1 --text '…'\n"
           f"(also revise, ask, flag; see the instructions). Run `em-browser <command> --help` for the options."
           if cli == "claude" else
           "Answer with the actions JSON only (one action per item; the change is YAML text).")
    import diagrams        # a proposed diagram must be in a format that renders here (diagrams review D12)
    formats = ", ".join(diagrams.available()) or "none"
    return (f"Model: {model}\nReview: {review}\nDiagram formats that render here: {formats}\n\n{how}\n\n"
            f"The inbox (JSON):\n"
            f"{json.dumps(box, ensure_ascii=False, indent=2, default=str)}\n")


def command(conf: dict, exe: str, root: Path, schema: Path | None = None, out: Path | None = None) -> list[str]:
    model = ["--model", conf["model"]] if conf.get("model") else []
    if conf["cli"] == "claude":
        return [exe, "-p", "--permission-mode", "dontAsk", "--setting-sources", "project",
                "--settings", json.dumps(SETTINGS), "--strict-mcp-config", "--mcp-config", '{"mcpServers": {}}',
                "--no-session-persistence", "--max-budget-usd", f"{float(conf['run_budget_usd']):.2f}",
                "--append-system-prompt", INSTRUCTIONS.read_text(encoding="utf-8"), *model]
    profile = ["--profile", conf["profile"]] if conf.get("profile") else []      # an in-house model (allowed agents, D2)
    return [exe, "exec", "--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check", "-C", str(root),
            "--output-schema", str(schema), "-o", str(out), *profile, *model, "-"]


def apply_actions(files: meeting.MeetingFiles, actions: list[dict]) -> list[str]:
    """D8: Codex's answer, applied with the same checks as the commands; returns why actions were refused."""
    refused = []
    for n, a in enumerate(actions, 1):
        kind = a.get("kind")
        try:
            if kind == "propose":
                files.run(lambda review, model: meeting.submit_proposal(
                    review, model, title=a.get("title", ""), rationale=a.get("rationale", ""),
                    based_on=a.get("notes") or [], change=a.get("change", "")))
            elif kind == "revise":
                files.run(lambda review, model: meeting.revise_proposal(review, model, a.get("decision", ""),
                                                                        change=a.get("change", ""),
                                                                        reply=a.get("reply", "")))
            elif kind == "ask":
                files.run(lambda review, model: meeting.ask_question(review, a.get("text", ""), a.get("notes") or []))
            elif kind == "ack":
                files.run(lambda review, model: meeting.acknowledge(review, a.get("notes") or [], a.get("reason", "")))
            elif kind == "flag":
                files.run(lambda review, model: meeting.flag_note(review, (a.get("notes") or [""])[0],
                                                                  a.get("reason", "")))
            elif kind == "summarise":
                import analysis
                files.run(lambda review, model: analysis.write_summary(review, a.get("summary", ""), a.get("text", ""),
                                                                       now=datetime.datetime.now()))
            else:
                raise meeting.MeetingError("invalid", f"unknown action {kind}")
        except meeting.MeetingError as exc:
            refused.append(f"action {n} refused: {str(exc).split(': ', 1)[1]}")
    return refused


class Runner:
    """Runs the agent once per batch of inbox items, one run at a time (D1), within the limits of D5."""

    def __init__(self, files: meeting.MeetingFiles, review: Path, model: Path, root: Path, conf: dict,
                 clock=time.time):
        self.files, self.review, self.model, self.root, self.conf, self.clock = files, review, model, root, conf, clock
        self.paths = files_of(root, review)
        self.attempts: dict[str, int] = {}
        self.failed: dict[str, str] = {}
        self.runs: list[float] = []
        self.current: subprocess.Popen | None = None
        self.last_failure: str | None = None
        self.stopping = False

    def status(self, state: str, items=(), since: str | None = None) -> dict:
        record = {"state": state, "items": list(items), "since": since, "last_failure": self.last_failure,
                  "runs_today": sum(1 for t in self.runs if datetime.date.fromtimestamp(t) == datetime.date.today()),
                  "unanswered": self.failed, "pid": os.getpid(), "cli": self.conf["cli"],
                  "log": str(self.paths["log"])}
        self.paths["status"].write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        return record

    def log(self, text: str) -> None:
        server_control.rotate(self.paths["log"])
        with self.paths["log"].open("a", encoding="utf-8") as log:
            log.write(text if text.endswith("\n") else text + "\n")

    def run_once(self) -> dict | None:
        """One step: answer what is waiting, or report listening / paused. Returns what happened, for the tests."""
        self.files.process()
        box = self.files.inbox()
        pending = [i for i in items_of(box) if i not in self.failed]
        if not pending:
            self.status("listening")
            return None
        now = self.clock()
        recent = [t for t in self.runs if now - t < 3600]
        if len(recent) >= int(self.conf["runs_per_hour"]):
            reason = f"{len(recent)} runs this hour; the agent pauses until the next hour or a restart"
            self.status("paused", pending)
            self.last_failure = reason
            return {"type": "agent/run-failed", "reason": reason}
        self.runs.append(now)
        self.status("working", pending, datetime.datetime.now().strftime("%H:%M"))
        outcome = self._run(box, pending)
        self.files.process()
        still = set(items_of(self.files.inbox()))
        unanswered = [i for i in pending if i in still]
        for item in unanswered:
            self.attempts[item] = self.attempts.get(item, 0) + 1
            if self.attempts[item] >= 2:
                self.failed[item] = f"the agent did not answer {item} twice; see .em-browser/agent.log"
        if outcome.get("reason"):
            self.last_failure = outcome["reason"]
        elif [i for i in unanswered if i in self.failed]:
            self.last_failure = self.failed[unanswered[0]]
            outcome = {"type": "agent/run-failed", "notes": unanswered, "reason": self.last_failure}
        else:
            self.last_failure = None
        self.status("listening")
        return {**outcome, "answered": [i for i in pending if i not in still], "unanswered": unanswered}

    def _run(self, box: dict, pending: list[str]) -> dict:
        if self.conf["cli"] not in self.conf.get("allowed", AGENTS):     # the guarantee (allowed agents, D3)
            return {"type": "agent/run-failed", "reason": f"{self.conf['cli']} is not allowed in this project"}
        exe = executable(self.conf["cli"])
        if not exe:
            return {"type": "agent/run-failed", "reason": f"{self.conf['cli']} not found"}
        text = prompt(box, self.model, self.review, self.conf["cli"])
        with tempfile.TemporaryDirectory() as tmp:
            schema, out = Path(tmp) / "actions.schema.json", Path(tmp) / "answer.json"
            if self.conf["cli"] == "codex":
                schema.write_text(json.dumps(ACTION_SCHEMA), encoding="utf-8")
                text = INSTRUCTIONS.read_text(encoding="utf-8") + "\n" + text
            argv = command(self.conf, exe, self.root, schema, out)
            started = self.clock()
            self.log(f"--- {datetime.datetime.now().isoformat(timespec='seconds')} run for {', '.join(pending)}: "
                     f"{' '.join(a if len(a) < 80 else a[:60] + '…' for a in argv)}")
            self.current = subprocess.Popen(argv, cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, text=True, start_new_session=True)
            try:
                output, _ = self.current.communicate(text, timeout=float(self.conf["run_seconds"]))
            except subprocess.TimeoutExpired:
                self._kill()
                output, _ = self.current.communicate()
                self.log(output or "")
                return {"type": "agent/run-failed", "notes": pending,
                        "reason": f"the run took longer than {int(self.conf['run_seconds'])} s"}
            finally:
                code, self.current = (self.current.returncode if self.current else None), None
            self.log(output or "")
            self.log(f"--- exit {code}, {self.clock() - started:.0f} s")
            if self.stopping:
                return {"type": "agent/run-failed", "notes": pending, "reason": "stopped"}
            if self.conf["cli"] == "codex":
                try:
                    actions = json.loads(out.read_text(encoding="utf-8")).get("actions") or []
                except (OSError, ValueError) as exc:
                    return {"type": "agent/run-failed", "notes": pending, "reason": f"no answer from Codex: {exc}"}
                refused = apply_actions(self.files, actions)
                for line in refused:
                    self.log(line)
                if refused:
                    return {"type": "agent/run-failed", "notes": pending, "reason": refused[0]}
            if code not in (0, None):
                return {"type": "agent/run-failed", "notes": pending, "reason": f"the run ended with exit code {code}"}
        return {"type": "agent/run-finished"}

    def _kill(self) -> None:
        if self.current and self.current.poll() is None:
            try:
                os.killpg(self.current.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def stop(self, *_):
        self.stopping = True
        self._kill()

    def loop(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        try:
            while not self.stopping:
                self.run_once()
                for _ in range(10):
                    if self.stopping:
                        break
                    time.sleep(0.1)
        finally:
            self.status("stopped")


# --- start, stop, status ------------------------------------------------------------------------------------------

def is_agent(pid: int) -> bool:
    cmd = server_control.command_line(pid)
    return ("em_browser" in cmd or "em-browser" in cmd) and " agent " in f" {cmd} "


def running(root: Path, review: Path) -> dict | None:
    path = files_of(root, review)["pid"]
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if server_control.alive(record["pid"]) and is_agent(record["pid"]):
        return record
    path.unlink(missing_ok=True)
    return None


def running_elsewhere(root: Path, review: Path) -> list[str]:
    """The review files other agents still work on, after the reviewer switched to ``review`` (review 2026-12-02,
    decision pop-up, D11): ``review-2026-12-02-popup.org``."""
    folder = server_control.state_dir(root)
    names = []
    for pid_file in sorted(folder.glob("agent-*.pid")):
        stem = pid_file.name[len("agent-"):-len(".pid")]
        if stem != review.stem and running(root, review.with_name(f"{stem}.org")):
            names.append(f"{stem}.org")
    return names


def action_name(review: Path) -> str:
    return f"agent-{review.stem}"


def start(model: Path, review: Path, cfg: dict, root: Path, *, today: datetime.date | None = None) -> dict:
    """start-agent: checks (D7, D8/Q4), then a detached ``em-browser agent … --run`` that logs to agent.log. While it
    starts, every page shows "starting…" (agent and voice controls D1)."""
    with server_control.transition(root, action_name(review), "starting"):
        return _start(model, review, cfg, root, today=today)


def _start(model: Path, review: Path, cfg: dict, root: Path, *, today: datetime.date | None = None) -> dict:
    conf = in_force(cfg)
    if running(root, review):
        raise AgentError("conflict", f"an agent is already running for {review.name}")
    check_can_start(conf, meeting.parse(review.read_text(encoding="utf-8")), today or datetime.date.today(),
                    meeting.MeetingFiles(review, model, root).inbox())
    paths = files_of(root, review)
    server_control.rotate(paths["log"])
    argv = [sys.executable, "-m", "em_browser", "agent", str(model), "--review", str(review), "--root", str(root),
            "--run"]
    with paths["log"].open("a", encoding="utf-8") as log:
        log.write(f"--- {datetime.datetime.now().isoformat(timespec='seconds')} agent started ({conf['cli']})\n")
        log.flush()
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True, env={**os.environ, "PYTHONPATH": os.pathsep.join(
                                       p for p in (str(Path(__file__).resolve().parent),
                                                   os.environ.get("PYTHONPATH")) if p)})
    record = {"pid": process.pid, "review": str(review), "model": str(model), "cli": conf["cli"],
              "started": datetime.datetime.now().isoformat(timespec="seconds"), "log": str(paths["log"])}
    paths["pid"].write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    paths["status"].write_text(json.dumps({"state": "listening", "items": [], "pid": process.pid,
                                           "cli": conf["cli"], "log": str(paths["log"])}) + "\n", encoding="utf-8")
    return record


def stop(root: Path, review: Path) -> dict:
    """stop-agent: a run in progress ends; its items stay in the inbox for the next start. While it ends (up to
    10 s), every page shows "stopping…" (agent and voice controls D1)."""
    with server_control.transition(root, action_name(review), "stopping"):
        return _stop(root, review)


def _stop(root: Path, review: Path) -> dict:
    record = running(root, review)
    if not record:
        raise AgentError("not-found", f"no agent is running for {review.name}")
    os.kill(record["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 10
    while server_control.alive(record["pid"]) and time.monotonic() < deadline:
        time.sleep(0.1)
    files_of(root, review)["pid"].unlink(missing_ok=True)
    return record


def view(root: Path, review: Path, cfg: dict | None = None) -> dict:
    """show-agent-status: what the Meeting panel and ``--status`` show; with ``cfg``, also the agent in force and the
    project's restriction (allowed agents, D4)."""
    shown = _shown(root, review)
    if cfg is not None:
        try:
            conf = in_force(cfg)
            shown.update(name=conf["label"], restriction=conf["said"])
        except AgentError as exc:
            shown.update(name=None, restriction="", config_error=str(exc).split(": ", 1)[1])
    return shown


def _shown(root: Path, review: Path) -> dict:
    action = server_control.action_state(root, action_name(review))
    if action and not action.get("error"):          # starting… / stopping…: a spinner, no button (D2)
        return {"state": action["action"], "text": f"{action['action']}…", "buttons": [], "spinner": True}
    shown = _view(root, review)
    if action:
        shown["error"] = action["error"]
    return shown


def _view(root: Path, review: Path) -> dict:
    record = running(root, review)
    if not record:
        return {"state": "not running", "text": "not running", "buttons": ["start"]}
    try:
        status = json.loads(files_of(root, review)["status"].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = {"state": "listening"}
    state = status.get("state", "listening")
    text = {"working": f"working on {', '.join(status.get('items') or [])} (since {status.get('since')})",
            "paused": f"paused: {status.get('last_failure')}"}.get(state, "listening")
    if state == "listening" and status.get("last_failure"):
        text += f"; last run failed: {status['last_failure']}"
    return {"state": state, "text": text, "buttons": ["stop"], "pid": record["pid"], "cli": record.get("cli"),
            "runs_today": status.get("runs_today", 0), "log": str(files_of(root, review)["log"])}


def cli(argv: list[str]) -> int:
    """``em-browser agent MODEL --review R --start|--stop|--status`` (``--run`` is the runner itself)."""
    import argparse

    import em_browser
    ap = argparse.ArgumentParser(prog="em-browser agent", description="the meeting agent, run by em-browser")
    ap.add_argument("model")
    ap.add_argument("--review", help="Org review file (or `review` in em-browser.yaml)")
    ap.add_argument("-c", "--config")
    ap.add_argument("--root", help=em_browser.ROOT_HELP)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--start", action="store_true", help="start the agent in the background")
    group.add_argument("--stop", action="store_true", help="stop it")
    group.add_argument("--status", action="store_true", help="say what it is doing")
    group.add_argument("--run", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    model = Path(a.model).expanduser().resolve()
    try:
        cfg, base = em_browser.load_config(model, a.config, a.root)
        review = em_browser.cli_or_config_path(a.review, cfg.get("review"), base)
        if review is None:
            raise AgentError("invalid", "needs --review or `review` in em-browser.yaml")
        review = em_browser.confine(review, cfg["_root"])
        root = cfg["_root"]
        if a.run:
            files = meeting.MeetingFiles(review, model, root)
            Runner(files, review, model, root, in_force(cfg)).loop()
            return 0
        if a.start:
            record = start(model, review, cfg, root)
            print(f"agent started ({record['cli']}, pid {record['pid']}); log {server_control.rel(Path(record['log']), root)}")
        elif a.stop:
            record = stop(root, review)
            print(f"agent stopped (pid {record['pid']})")
        else:
            v = view(root, review)
            print(agent_line(cfg))
            print(f"agent: {v['text']}" + (f"  pid {v['pid']}  {v['cli']}  runs today {v['runs_today']}  log "
                                            f"{server_control.rel(Path(v['log']), root)}" if v.get("pid") else ""))
        return 0
    except AgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except em_browser.OutsideProject as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
