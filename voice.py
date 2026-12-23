"""Voice-confirmed changes: an agent hears a change, a human confirms it, em-browser writes it (review 2026-12-02).

An agent session (Claude Code or Codex) follows a voice-to-clip transcript with its ``follow-meeting`` or
``listen-to-me`` skill. em-browser never reads that transcript (D1); it gets the change the agent built, with the
quoted words and their time. ``em-browser heard … --preview`` shows what would change and returns a preview id;
after the human's confirmation, ``--apply PREVIEW-ID`` writes exactly that change (D3, D4): a model change as an
ACCEPTED decision applied to the model (D5), a review change through the review editor (D6), and one line in the
review's ``* Voice log``. Model: examples/em-browser/event-model.yaml, chapter ``voice``.

The domain functions take the Org and YAML text and return the new text plus the events; the file-level part locks,
backs up and writes, as for the meeting commands.
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import json
import re
import sys
from pathlib import Path

import meeting
from meeting import MeetingError

HEARD = re.compile(r"^\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s+(Me|Them)\s*:\s*(.+)$", re.DOTALL)
SOURCES = ("meeting", "listen")
CONFIRMED_BY = ("terminal", "voice", "group")
STATUSES = ("listening", "stopped")
STALE = datetime.timedelta(minutes=10)
LOG = "Voice log"
PREVIEWS_KEPT = 50


def parse_heard(text: str) -> dict:
    """``[12:40] Them: words`` as {at, speaker, words, ref}; the words as the transcript gave them."""
    match = HEARD.match(meeting.sanitize(str(text or "")))
    if not match:
        raise MeetingError("invalid", "heard text must look like '[12:40] Them: words' (Me or Them)")
    return {"at": match.group(1), "speaker": match.group(2), "words": meeting.one_line(match.group(3)),
            "ref": f"[{match.group(1)}] {match.group(2)}"}


def revision(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _diff(before: str, after: str) -> str:
    lines = difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=1)
    return "\n".join(line for line in lines if not line.startswith(("---", "+++")))


def _secrets(**texts) -> None:
    for field, text in texts.items():
        kind = meeting.secret_in(str(text or ""))
        if kind:
            raise MeetingError("secret", f"refused: the text contains {kind} ({field})")


def review_payload(change: dict, heard: dict, *, today: datetime.date) -> tuple[dict, str]:
    """A review change as the review editor's payload, and how the voice log names it (D6)."""
    if change.get("decision") and change.get("comment"):
        comment = f"{meeting.one_line(change['comment'])} (heard {heard['ref']})"
        return ({"decisions": [{"id": change["decision"], "state": "COMMENTED", "comment": comment,
                                "comment_prefix": "Voice comment"}]}, f"{change['decision']} commented")
    if change.get("decision"):
        state = str(change.get("state") or "").upper()
        if state not in meeting.DECISION_STATES:
            raise MeetingError("invalid", f"a decision state is one of {', '.join(meeting.DECISION_STATES)}")
        return {"decisions": [{"id": change["decision"], "state": state}]}, f"{change['decision']} {state}"
    if change.get("question"):
        answer = meeting.one_line(str(change.get("answer") or ""))
        if not answer:
            raise MeetingError("invalid", "an answer needs text")
        return ({"questions": [{"number": change["question"], "answer": f"{answer} (heard {heard['ref']})"}]},
                f"{change['question']} answered")
    if change.get("slice"):
        checked = bool(change.get("checked"))
        return ({"slices": [{"id": change["slice"], "checked": checked}]},
                f"{change['slice']} {'checked' if checked else 'unchecked'}")
    if change.get("approve"):
        return {"approve": today.isoformat()}, "review approved"
    raise MeetingError("invalid", "a review change needs --decision, --question, --slice or --approve")


def _review_text(review: str, payload: dict) -> str:
    from review_editor import ReviewEditError, ReviewEditor
    try:
        return ReviewEditor(Path("review.org")).apply_text(review, payload)
    except ReviewEditError as exc:
        message = str(exc)
        raise MeetingError("not-found" if message.startswith("unknown") else "invalid", message) from None


def review_change(review: str, change: dict, heard: dict, *, today: datetime.date) -> tuple[str, str]:
    """The review text after a heard review change, and how the voice log names it (D3, D6)."""
    if "ask" in change:
        text = meeting.one_line(str(change["ask"] or ""))
        if not text:
            raise MeetingError("invalid", "a question needs text")
        qid = meeting._next(meeting.parse(review)["questions"], "Q")
        words = meeting.escape_lines(meeting.visible(heard["words"]))[0]
        lines = meeting._append_to_section(meeting._lines(review), "Open questions",
                                           [f"** OPEN {qid} {text}", f"#+heard: {heard['ref']}: {words}"])
        return meeting._text(lines), f"{qid} asked"
    payload, what = review_payload(change, heard, today=today)
    return _review_text(review, payload), what


def preview(review: str, model: str, *, change: dict, heard: str, source: str, root: Path, today: datetime.date,
            title: str = "", rationale: str = "", not_ready: str | None = None) -> dict:
    """preview-heard-change: what the change would write, the checks, and a preview id when they pass (D3, D8)."""
    if source not in SOURCES:
        raise MeetingError("invalid", f"source is one of {', '.join(SOURCES)}")
    said = parse_heard(heard)
    kind = "model" if "yaml" in change else "review"
    result = {"kind": kind, "change": {k: v for k, v in change.items() if k != "yaml"}, "heard": said,
              "source": source, "title": meeting.one_line(title), "rationale": rationale.strip(), "diff": "",
              "checks": "passed", "preview_id": None,
              "confirm_by": ["terminal", "voice"] if source == "listen" else ["terminal"]}
    held = meeting.screen(said["words"], root)
    if held:
        return {**result, "checks": "held: " + ", ".join(held)}
    _secrets(title=title, rationale=rationale, change=change.get("yaml"), comment=change.get("comment"),
             answer=change.get("answer"), question=change.get("ask"))
    state = meeting.parse(review)
    if source == "meeting" and not meeting.today_consent(state, today):
        return {**result, "checks": "failed: consent missing"}
    try:
        if kind == "model":
            if not result["title"]:
                raise MeetingError("invalid", "a model change needs a title")
            parsed = meeting.validate_change(change["yaml"], model)
            after = meeting._apply_checked(model, parsed, meeting._touched_hashes(parsed, model))
            result["diff"] = _diff(model, after)
            result["change"] = meeting.change_summary(parsed)
        else:
            if change.get("approve") and not_ready:
                raise MeetingError("invalid", not_ready)
            result["diff"] = _diff(review, review_change(review, change, said, today=today)[0])
    except MeetingError as exc:
        return {**result, "checks": "failed: " + str(exc).split(": ", 1)[1]}
    fingerprint = json.dumps([change, said, source, result["title"], result["rationale"], revision(model),
                              revision(review)], sort_keys=True, ensure_ascii=False)
    result["preview_id"] = "pv-" + hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:12]
    result["model_revision"], result["review_revision"] = revision(model), revision(review)
    result["full_change"] = change
    return result


def _confirmation(record: dict, confirmed_by: str, confirmation: str | None, now: datetime.datetime) -> tuple[str, str]:
    """How the human confirmed, for the decision and for the voice log (D10)."""
    if confirmed_by not in CONFIRMED_BY:
        raise MeetingError("invalid", f"--confirmed-by is one of {', '.join(CONFIRMED_BY)}")
    stamp = now.strftime("%Y-%m-%d %H:%M")
    if confirmed_by == "voice":
        if record["source"] == "meeting":
            raise MeetingError("forbidden", "in a meeting a heard change is confirmed in the terminal")
        said = parse_heard(confirmation or "")
        if said["speaker"] != "Me":
            raise MeetingError("forbidden", "only your own words (Me) confirm by voice")
        spoken = f"{said['ref']}: {said['words']}"
        return f"{stamp} by voice ({spoken})", f" (confirmed by voice [{said['at']}])"
    if confirmed_by == "group":
        return f"{stamp} for the group", ""
    return f"{stamp} in the terminal", ""


def _log(lines: list[str], now: datetime.datetime, heard: dict, what: str) -> list[str]:
    """One line under ``* Voice log``; the lines form one list, without blank lines between them."""
    entry = f"- {now:%H:%M} {heard['ref']}: {what}"
    found = meeting._section(lines, LOG)
    if found is None or not any(line.startswith("- ") for line in lines[found[0] + 1:found[1]]):
        return meeting._append_to_section(lines, LOG, [entry])
    last = max(i for i in range(found[0] + 1, found[1]) if lines[i].startswith("- "))
    return lines[:last + 1] + [entry] + lines[last + 1:]


def apply(review: str, model: str, record: dict, *, confirmed_by: str, confirmation: str | None = None,
          now: datetime.datetime, not_ready: str | None = None) -> tuple[str, str, list[dict]]:
    """apply-heard-model-change / apply-heard-review-change: write exactly the previewed change (D4, D5, D6)."""
    if revision(model) != record["model_revision"]:
        raise MeetingError("conflict", "the model changed since the preview; preview again and ask again")
    if revision(review) != record["review_revision"]:
        raise MeetingError("conflict", "the review changed since the preview; preview again and ask again")
    change, heard = record["full_change"], record["heard"]
    _secrets(title=record.get("title"), rationale=record.get("rationale"), change=change.get("yaml"),
             comment=change.get("comment"), answer=change.get("answer"), question=change.get("ask"))
    confirmed, log_suffix = _confirmation(record, confirmed_by, confirmation, now)
    if record["kind"] == "review":
        if confirmed_by == "group":
            raise MeetingError("invalid", "only a model change can be proposed to the group")
        if change.get("approve") and not_ready:
            raise MeetingError("invalid", not_ready)
        new_review, what = review_change(review, change, heard, today=now.date())
        new_review = meeting._text(_log(meeting._lines(new_review), now, heard, what + log_suffix))
        return new_review, model, [{"type": "voice/review-change-confirmed", "change": record["change"],
                                    "heard": heard["ref"], "confirmed": confirmed,
                                    "voice_log": f"{now:%H:%M} {heard['ref']}: {what}{log_suffix}"}]
    state = meeting.parse(review)
    parsed = meeting.validate_change(change["yaml"], model)
    decision = meeting._next(state["decisions"], "D")
    accepted = confirmed_by != "group"
    block = meeting._proposal_block(decision, record["title"], 1, [], meeting._touched_hashes(parsed, model),
                                    record.get("rationale") or "", change["yaml"],
                                    state="ACCEPTED" if accepted else "TODO")
    keywords = sum(1 for line in block[1:] if meeting.KEYWORD.match(line))
    words = meeting.escape_lines(meeting.visible(heard["words"]))[0]
    block = block[:1 + keywords] + [f"#+heard: {heard['ref']}: {words}", f"#+confirmed: {confirmed}"] + \
        block[1 + keywords:]
    lines = meeting._append_to_section(meeting._lines(review), "Decisions", block)
    what = f"{decision} applied to the model" if accepted else f"{decision} proposed for the group"
    new_review = meeting._text(_log(lines, now, heard, what + log_suffix))
    events = [{"type": "voice/model-change-confirmed", "decision": decision, "state": "ACCEPTED" if accepted else "TODO",
               "heard": heard["ref"], "confirmed": confirmed, "model_changed": accepted,
               "voice_log": f"{now:%H:%M} {heard['ref']}: {what}{log_suffix}"}]
    if accepted:
        new_review, model, applied = meeting.apply_accepted(new_review, model, today=now.date(), now=now)
        events += [e for e in applied if e.get("decision") == decision]
    return new_review, model, events


# --- the voice agent's status and the Meeting panel's Voice section (D13) -----------------------------------------

def status_file(root: Path, review_path: Path) -> Path:
    import server_control
    return server_control.state_dir(root) / f"voice-{Path(review_path).stem}.status.json"


def report_status(status: str, source: str | None, agent: str | None, *, now: datetime.datetime) -> dict:
    """report-voice-status: the agent says it listens (again, at each turn of its loop) or stopped."""
    if status not in STATUSES:
        raise MeetingError("invalid", f"status is one of {', '.join(STATUSES)}")
    if status == "listening" and source not in SOURCES:
        raise MeetingError("invalid", f"--source is one of {', '.join(SOURCES)}")
    agent = re.sub(r"[^A-Za-z0-9._-]", "", str(agent or "agent"))[:30] or "agent"
    return {"type": "voice/status-reported", "status": status, "source": source, "agent": agent,
            "at": now.isoformat(timespec="seconds")}


def voice_log(review: str) -> list[str]:
    lines = meeting._lines(review)
    found = meeting._section(lines, LOG)
    if not found:
        return []
    return [line[2:].strip() for line in lines[found[0] + 1:found[1]] if line.startswith("- ")]


def view(review: str, status: dict | None, *, now: datetime.datetime, labels: dict, installed: bool = False,
         action: dict | None = None) -> dict | None:
    """show-voice-agent: the status line, the last confirmed change, the voice log (newest first) and the Start /
    Stop listening button; None hides it (no voice-to-clip, nothing heard yet)."""
    log = list(reversed(voice_log(review)))
    if not status and not log and not installed:
        return None
    line, stale = None, False
    if status:
        at = datetime.datetime.fromisoformat(status["at"])
        since = datetime.datetime.fromisoformat(status.get("since") or status["at"]).strftime("%H:%M")
        if status["status"] == "stopped":
            line = labels["voice_stopped"].format(at=since)
        elif now - at > STALE:
            line, stale = labels["voice_stale"].format(at=at.strftime("%H:%M")), True
        else:
            key = "voice_meeting" if status.get("source") == "meeting" else "voice_listen"
            line = labels[key].format(agent=status.get("agent") or "agent", at=since)
    last = log[0].split(" ", 1)[0] if log else None
    listening = bool(status and status["status"] == "listening" and not stale)
    buttons = ["stop"] if listening else ["start"] if installed else []
    shown = {"status": line, "stale": stale, "last_change": last, "log": log, "buttons": buttons, "spinner": False}
    if action and not action.get("error"):          # starting… / stopping…: a spinner, no button (D1, D3)
        shown.update(status=f"{action['action']}…", buttons=[], spinner=True)
    elif action:
        shown["error"] = action["error"]
    return shown


def panel(root: Path | None, review_path: Path, lang: str = "en", now: datetime.datetime | None = None) -> dict | None:
    """The Meeting panel's Voice section for this review, from the status file and the review's voice log."""
    from em_browser_ui.labels import LABELS
    status = read_status(status_file(root, review_path)) if root else None
    try:
        review = Path(review_path).read_text(encoding="utf-8")
    except OSError:
        return None
    import server_control
    action = server_control.action_state(root, action_name(review_path)) if root else None
    return view(review, status, now=now or datetime.datetime.now(), labels=LABELS.get(lang, LABELS["en"]),
                installed=bool(voice_to_clip()), action=action)


def read_status(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        datetime.datetime.fromisoformat(data["at"])
        return data if data.get("status") in STATUSES else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


# --- listening from the Meeting panel or the command line (review 2026-12-02, agent and voice controls) -------

SILENCE = {"дякую за перегляд!", "дякую за перегляд.", "thank you.", "thank you!", "thanks for watching!",
           "субтитры сделал dimatorzok", "продолжение следует...", "you", "."}   # Whisper's phrases on silence
SENTENCE_END = re.compile(r"[.!?…]\s*$")
VOICE_DEFAULTS = {"pause_seconds": 20, "max_note_seconds": 120}


def action_name(review: Path) -> str:
    return f"voice-{Path(review).stem}"


def voice_to_clip() -> str | None:
    import os
    import shutil
    return os.environ.get("EM_BROWSER_VOICE_TO_CLIP") or shutil.which("voice-to-clip")


def voice_settings(cfg: dict) -> dict:
    conf = {**VOICE_DEFAULTS, **((cfg or {}).get("voice") or {})}
    return {k: float(conf[k]) for k in VOICE_DEFAULTS}


def recorder_status(exe: str) -> dict | None:
    """``voice-to-clip meeting status`` as {mode, status, cursor}; None when there was never a meeting."""
    import subprocess
    result = subprocess.run([exe, "meeting", "status"], capture_output=True, text=True, timeout=20)
    if result.returncode != 0:
        return None
    fields = dict(re.findall(r"^(\w+):\s+(.*?)\s*$", result.stdout, re.MULTILINE))
    cursor = re.search(r"\(cursor (\d+)\)", result.stdout)
    return {"mode": fields.get("mode", "meeting"), "status": fields.get("status", "stopped"),
            "cursor": int(cursor.group(1)) if cursor else 0}


def tail(exe: str, since: int, wait: float) -> tuple[list[dict], int, str]:
    """New transcript lines through ``voice-to-clip meeting tail --json`` (never voice-to-clip's files, D5)."""
    import subprocess
    result = subprocess.run([exe, "meeting", "tail", "--since", str(since), "--wait", str(int(wait)), "--json"],
                            capture_output=True, text=True, timeout=wait + 30)
    entries, cursor, status = [], since, "stopped"
    for line in result.stdout.splitlines():
        if line.startswith("cursor:"):
            cursor = int(line.split(":", 1)[1])
        elif line.startswith("status:"):
            status = line.split(":", 1)[1].strip()
        elif line.startswith("{"):
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
    return entries, cursor, status


def _clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def note_of(entries: list[dict]) -> tuple[str, str]:
    """A stretch of speech as a note: ``Them: …`` lines (one per change of speaker) and its source."""
    lines: list[list] = []
    for e in entries:
        who = "Me" if e.get("who") == "me" else "Them"
        if lines and lines[-1][0] == who:
            lines[-1][1] += " " + e["text"].strip()
        else:
            lines.append([who, e["text"].strip()])
    text = "\n".join(f"{who}: {words}" for who, words in lines)
    return text, f"voice [{_clock(entries[0]['start'])}]-[{_clock(entries[-1]['end'])}]"


def chunk(pending: list[dict], new: list[dict], *, pause: float, max_seconds: float,
          idle: bool = False) -> tuple[list[list[dict]], list[dict]]:
    """feed-voice-into-meeting: cut the transcript into notes — at a pause, or after ``max_seconds`` of talk at the
    next sentence end; ``idle`` (nothing new for a pause) closes the note in progress. Silence phrases are dropped."""
    notes, current = [], list(pending)
    for e in sorted(new, key=lambda e: e["start"]):
        if meeting.sanitize(e.get("text", "")).strip().lower() in SILENCE:
            continue
        if current and e["start"] - current[-1]["end"] >= pause:
            notes.append(current)
            current = []
        current.append(e)
        if e["end"] - current[0]["start"] >= max_seconds and SENTENCE_END.search(e["text"]):
            notes.append(current)
            current = []
    if idle and current:
        notes.append(current)
        current = []
    return notes, current


def _add_notes(files, notes: list[list[dict]], now: datetime.datetime) -> list[dict]:
    events = []
    for entries in notes:
        text, source = note_of(entries)
        events += files.run(lambda review, model: meeting.add_note(review, text, now=now, source=source))
    if notes:
        events += files.process()       # screened like a pasted note; a held one waits for the host
    return events


def follow(files, exe: str, since: int, conf: dict, *, root: Path, review_path: Path, log=print) -> None:
    """The follower process: read the recording from its cursor, add notes, report listening, end when it stops."""
    pending: list[dict] = []
    started = datetime.datetime.now().replace(microsecond=0)
    while True:
        entries, since, status = tail(exe, since, conf["pause_seconds"])
        notes, pending = chunk(pending, entries, pause=conf["pause_seconds"], max_seconds=conf["max_note_seconds"],
                               idle=not entries or status != "recording")
        try:
            for event in _add_notes(files, notes, datetime.datetime.now().replace(microsecond=0)):
                log(f"voice: {event}")
        except MeetingError as exc:
            log(f"voice: a note was not added: {exc}")
        state = "listening" if status == "recording" else "stopped"
        event = report_status(state, "meeting", "em-browser", now=datetime.datetime.now().replace(microsecond=0))
        event["since"] = started.isoformat(timespec="seconds")
        status_file(root, review_path).write_text(json.dumps(event), encoding="utf-8")
        if status != "recording":
            return


def follower_pid_file(root: Path, review: Path) -> Path:
    import server_control
    return server_control.state_dir(root) / f"voice-{Path(review).stem}.pid"


def follower_running(root: Path, review: Path) -> int | None:
    import server_control
    try:
        pid = int(json.loads(follower_pid_file(root, review).read_text(encoding="utf-8"))["pid"])
    except (OSError, ValueError, KeyError):
        return None
    return pid if server_control.alive(pid) else None


def start_listening(model: Path, review: Path, cfg: dict, root: Path, *, today: datetime.date | None = None,
                    wait_seconds: float = 15) -> list[dict]:
    """start-voice-listening: the same code for the Meeting panel's button and ``em-browser voice --start`` (D6)."""
    import server_control
    with server_control.transition(root, action_name(review), "starting"):
        return _start_listening(model, review, cfg, root, today=today or datetime.date.today(),
                                wait_seconds=wait_seconds)


def _start_listening(model, review, cfg, root, *, today, wait_seconds) -> list[dict]:
    import os
    import subprocess
    import time
    exe = voice_to_clip()
    if not exe:
        raise MeetingError("not-found", "voice-to-clip not found; install it (github.com/avkoval/voice-to-clip)")
    if not meeting.today_consent(meeting.parse(Path(review).read_text(encoding="utf-8")), today):
        raise MeetingError("consent missing", "record that the participants were told before listening")
    events = []
    before = recorder_status(exe)
    if before and before["status"] == "recording":
        since, started = before["cursor"], False     # follow the running one from now on, not started twice
    else:
        subprocess.Popen([exe, "--meeting"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + wait_seconds
        while True:
            now_status = recorder_status(exe)
            if now_status and now_status["status"] == "recording":
                break
            if time.monotonic() > deadline:
                raise MeetingError("not-found", "voice-to-clip did not start recording; see its window")
            time.sleep(0.5)
        since, started = 0, True
    if not follower_running(root, review):
        import server_control
        log = server_control.state_dir(root) / "voice.log"
        server_control.rotate(log)
        argv = [sys.executable, "-m", "em_browser", "voice", str(model), "--review", str(review), "--root", str(root),
                "--follow", "--since", str(since)]
        with log.open("a", encoding="utf-8") as out:
            out.write(f"--- {datetime.datetime.now().isoformat(timespec='seconds')} listening\n")
            out.flush()
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                       start_new_session=True, env={**os.environ, "PYTHONPATH": os.pathsep.join(
                                           p for p in (str(Path(__file__).resolve().parent),
                                                       os.environ.get("PYTHONPATH")) if p)})
        follower_pid_file(root, review).write_text(json.dumps({"pid": process.pid}), encoding="utf-8")
    now = datetime.datetime.now().replace(microsecond=0)
    status = {**report_status("listening", "meeting", "em-browser", now=now), "since": now.isoformat()}
    status_file(root, review).write_text(json.dumps(status), encoding="utf-8")
    events.append({"type": "voice/listening-started", "recorder": "voice-to-clip --meeting" if started
                   else "already recording", "started": started, "cursor": since})
    import agent_runner           # Q2: the notes need the agent runner to become proposals
    if not agent_runner.running(root, review):
        try:
            record = agent_runner.start(model, review, cfg, root, today=today)
            events.append({"type": "agent/started", "pid": record["pid"]})
        except agent_runner.AgentError as exc:
            events.append({"type": "agent/not-started", "reason": str(exc)})
    return events


def stop_listening(root: Path, review: Path, *, wait_seconds: float = 15) -> list[dict]:
    """stop-voice-listening: the microphone off at once, whoever started it; the same code for button and CLI."""
    import server_control
    with server_control.transition(root, action_name(review), "stopping"):
        return _stop_listening(root, review, wait_seconds=wait_seconds)


def _stop_listening(root, review, *, wait_seconds) -> list[dict]:
    import os
    import signal
    import subprocess
    import time
    import server_control
    exe = voice_to_clip()
    status = recorder_status(exe) if exe else None
    follower = follower_running(root, review)
    if not (status and status["status"] == "recording") and not follower:
        return []
    if status and status["status"] == "recording":
        subprocess.run([exe, "meeting", "stop"], capture_output=True, text=True, timeout=20)
    deadline = time.monotonic() + wait_seconds
    while follower and server_control.alive(follower) and time.monotonic() < deadline:
        time.sleep(0.2)      # it reads the last lines, adds the last note, reports stopped
    if follower and server_control.alive(follower):
        os.kill(follower, signal.SIGTERM)
    follower_pid_file(root, review).unlink(missing_ok=True)
    now = datetime.datetime.now().replace(microsecond=0)
    status_file(root, review).write_text(json.dumps(report_status("stopped", None, "em-browser", now=now)),
                                         encoding="utf-8")
    return [{"type": "voice/listening-stopped", "recorder": "voice-to-clip meeting stop"}]


def voice_cli(argv: list[str]) -> int:
    """``em-browser voice MODEL --review R --start|--stop|--status``; ``--follow`` is the follower process itself."""
    import em_browser
    ap = argparse.ArgumentParser(prog="em-browser voice",
                                 description="Start or stop listening to the meeting (voice-to-clip); what is said "
                                             "becomes meeting notes for the agent. The Meeting panel's buttons do the "
                                             "same.")
    ap.add_argument("model", help="path to event-model.yaml")
    ap.add_argument("--review", help="Org review file (or `review` in em-browser.yaml)")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--root", help=em_browser.ROOT_HELP)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--start", action="store_true", help="start listening (and the agent, if it is not running)")
    mode.add_argument("--stop", action="store_true", help="stop listening; the microphone is off at once")
    mode.add_argument("--status", action="store_true", help="what the Meeting panel's Voice section shows")
    mode.add_argument("--follow", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--since", type=int, default=0, help=argparse.SUPPRESS)
    a = ap.parse_args(argv[1:] if argv and argv[0] == "voice" else argv)
    try:
        files = meeting._files(a)
        root = files.root or files.review.parent
        cfg = em_browser.load_config(files.model, a.config, a.root)[0]
        if a.follow:
            exe = voice_to_clip()
            if not exe:
                raise MeetingError("not-found", "voice-to-clip not found")
            follow(files, exe, a.since, voice_settings(cfg), root=root, review_path=files.review,
                   log=lambda message: print(message, flush=True))
            return 0
        if a.status:
            shown = panel(root, files.review)
            print(f"voice: {(shown or {}).get('status') or ('not listening' if voice_to_clip() else 'voice-to-clip not installed')}")
            return 0
        events = (start_listening(files.model, files.review, cfg, root) if a.start
                  else stop_listening(root, files.review))
    except em_browser.OutsideProject as exc:
        print(f"error: outside project: {exc}", file=sys.stderr)
        return 2
    except MeetingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("\n".join(f"{e['type']}: {', '.join(f'{k}={v}' for k, v in e.items() if k != 'type')}" for e in events)
          or "nothing was recording")
    return 0


# --- the agent skill (D9, D12) ------------------------------------------------------------------------------------

SKILL = "em-browser-voice"
SKILLS = (SKILL, "em-browser-qa")       # what `em-browser skill --install` installs (review 2026-12-23, D7)
MARK = re.compile(r"\n<!-- installed by em-browser (\S+); sha256 ([0-9a-f]{64}) -->\n?$")


def skill_source(skill: str = SKILL) -> str:
    return (Path(__file__).resolve().parent / "em_browser_ui" / "skills" / skill / "SKILL.md").read_text(
        encoding="utf-8")


def skill_targets(root: Path | None, user_home: Path | None, allowed=("claude", "codex"),
                  skill: str = SKILL) -> list[Path]:
    """Where the skill goes: .claude/skills for Claude Code, .agents/skills for Codex — only for the agents the project
    allows (review 2026-12-16, allowed agents, D5)."""
    base = user_home if user_home is not None else root
    return [base / folder / "skills" / skill / "SKILL.md"
            for agent, folder in (("claude", ".claude"), ("codex", ".agents")) if agent in allowed]


def install_skill(targets: list[Path], *, version: str, force: bool = False, skill: str = SKILL) -> list[dict]:
    """install-agent-skill: copy the shipped skill; leave an up-to-date copy alone; never overwrite an edited one."""
    body = skill_source(skill).rstrip("\n") + "\n"
    stamped = body + f"\n<!-- installed by em-browser {version}; sha256 {revision(body)} -->\n"
    plan = []
    for target in targets:
        if not target.exists():
            plan.append((target, False))
            continue
        current = target.read_text(encoding="utf-8")
        if current == stamped:
            continue
        mark = MARK.search(current)
        edited = not mark or revision(current[:mark.start()]) != mark.group(2)
        if edited and not force:
            raise MeetingError("conflict", f"{target} was edited; use --force to replace it")
        plan.append((target, True))
    for target, _ in plan:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(stamped, encoding="utf-8")
    if not plan:
        return []
    return [{"type": "skill/installed", "skill": skill, "version": version, "paths": [str(t) for t, _ in plan],
             "updated": any(updated for _, updated in plan)}]


# --- files and the command line -----------------------------------------------------------------------------------

def _previews(root: Path) -> Path:
    import server_control
    folder = server_control.state_dir(root) / "voice-previews"
    folder.mkdir(exist_ok=True)
    return folder


def _save_preview(root: Path, record: dict) -> None:
    folder = _previews(root)
    (folder / f"{record['preview_id']}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    for old in sorted(folder.glob("pv-*.json"), key=lambda p: p.stat().st_mtime)[:-PREVIEWS_KEPT]:
        old.unlink(missing_ok=True)


def _load_preview(root: Path, preview_id: str) -> dict:
    if not re.fullmatch(r"pv-[0-9a-f]{12}", preview_id or ""):
        raise MeetingError("not-found", f"no preview {preview_id}")
    path = _previews(root) / f"{preview_id}.json"
    if not path.exists():
        raise MeetingError("not-found", f"no preview {preview_id}; preview the change first")
    return json.loads(path.read_text(encoding="utf-8"))


def _not_ready(files) -> str | None:
    import em_browser
    slices = [s["id"] for s in meeting._model_dict(files.model.read_text(encoding="utf-8")).get("slices") or []
              if isinstance(s, dict) and "id" in s]
    return em_browser.not_ready(em_browser.load_review(files.review, slices))


def _parser() -> argparse.ArgumentParser:
    import em_browser
    ap = argparse.ArgumentParser(
        prog="em-browser heard",
        description="Changes heard by voice, confirmed by a human (the em-browser-voice skill). Preview a change, "
                    "ask the human, then apply exactly the previewed change.")
    ap.add_argument("model", help="path to event-model.yaml")
    ap.add_argument("--review", help="Org review file (or `review` in em-browser.yaml)")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--root", help=em_browser.ROOT_HELP)
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true", help="show what the change would write and its preview id")
    mode.add_argument("--apply", metavar="PREVIEW_ID", help="write the previewed change after the human confirmed")
    mode.add_argument("--status", choices=STATUSES, help="report the voice agent's state to the Meeting panel")
    ap.add_argument("--heard", help="the words it comes from: '[12:40] Them: words' (Me or Them)")
    ap.add_argument("--source", choices=SOURCES, help="meeting (follow-meeting) or listen (listen-to-me)")
    ap.add_argument("--agent", help="with --status: claude or codex")
    model = ap.add_argument_group("a model change")
    model.add_argument("--title")
    model.add_argument("--rationale", default="")
    model.add_argument("--change", help="change file inside the project, or - for standard input")
    model.add_argument("--change-yaml", help="the change itself, as YAML text")
    review = ap.add_argument_group("a review change")
    review.add_argument("--decision", help="D3: with --state or --comment")
    review.add_argument("--state", choices=meeting.DECISION_STATES)
    review.add_argument("--comment")
    review.add_argument("--question", help="Q2: with --answer")
    review.add_argument("--answer")
    review.add_argument("--slice", help="a slice id in the review's checklist: with --checked or --unchecked")
    review.add_argument("--checked", action="store_true")
    review.add_argument("--unchecked", action="store_true")
    review.add_argument("--approve", action="store_true", help="approve the review (only when READY)")
    review.add_argument("--ask", help="add an OPEN question to the review")
    confirm = ap.add_argument_group("applying")
    confirm.add_argument("--confirmed-by", choices=CONFIRMED_BY,
                         help="terminal (a click or typed answer), voice (listen only), group (a TODO proposal)")
    confirm.add_argument("--confirmation", help="with --confirmed-by voice: '[14:05] Me: yes, apply'")
    return ap


def _change(a, files) -> dict:
    if a.change or a.change_yaml:
        return {"yaml": a.change_yaml if a.change_yaml else sys.stdin.read() if a.change == "-"
                else meeting.read_change_file(a.change, files.root)}
    if a.decision:
        return {"decision": a.decision.upper(), "state": a.state} if a.state else \
            {"decision": a.decision.upper(), "comment": a.comment or ""}
    if a.question:
        return {"question": a.question.upper(), "answer": a.answer or ""}
    if a.slice:
        if a.checked == a.unchecked:
            raise MeetingError("invalid", "--slice needs --checked or --unchecked")
        return {"slice": a.slice, "checked": a.checked}
    if a.approve:
        return {"approve": True}
    if a.ask is not None:
        return {"ask": a.ask}
    raise MeetingError("invalid", "give a model change (--change, --change-yaml) or a review change "
                                  "(--decision, --question, --slice, --approve, --ask)")


def _print_preview(result: dict, as_json: bool) -> None:
    public = {k: v for k, v in result.items() if k not in ("full_change", "model_revision", "review_revision")}
    if as_json:
        print(json.dumps(public, ensure_ascii=False, indent=2))
        return
    print(f"kind: {result['kind']}")
    print(f"heard: {result['heard']['ref']}: {result['heard']['words']}")
    print(f"checks: {result['checks']}")
    if result["diff"]:
        print("diff:")
        print("\n".join("  " + line for line in result["diff"].splitlines()))
    print(f"confirm by: {', '.join(result['confirm_by'])}")
    print(f"preview id: {result['preview_id'] or '-'}")


def cli(argv: list[str]) -> int:
    """``em-browser heard``. Exit 0 done, 1 refused or held, 2 outside the project."""
    import em_browser
    a = _parser().parse_args(argv[1:] if argv and argv[0] == "heard" else argv)
    now = datetime.datetime.now().replace(microsecond=0)
    try:
        files = meeting._files(a)
        root = files.root or files.review.parent
        if a.status:
            import agent_runner
            cfg = em_browser.load_config(files.model, getattr(a, "config", None), files.root)[0]
            try:
                allowed = agent_runner.in_force(cfg)["allowed"]
            except agent_runner.AgentError as exc:
                raise MeetingError(exc.category, str(exc).split(": ", 1)[1])
            if a.agent in agent_runner.AGENTS and a.agent not in allowed:      # allowed agents, D5
                raise MeetingError("forbidden", f"{a.agent} is not allowed in this project "
                                                f"(agent.allowed: {', '.join(allowed)}); stop that agent")
            event = report_status(a.status, a.source, a.agent, now=now)
            status_file(root, files.review).write_text(json.dumps(event), encoding="utf-8")
            events = [event]
        elif a.preview:
            if not a.heard or not a.source:
                raise MeetingError("invalid", "--preview needs --heard and --source")
            files.process()
            change = _change(a, files)
            result = preview(files.review.read_text(encoding="utf-8"), files.model.read_text(encoding="utf-8"),
                             change=change, heard=a.heard, source=a.source, root=root, today=now.date(),
                             title=a.title or "", rationale=a.rationale,
                             not_ready=_not_ready(files) if change.get("approve") else None)
            if result["preview_id"]:
                _save_preview(root, result)
            _print_preview(result, a.json)
            return 0 if result["preview_id"] else 1
        else:
            if not a.confirmed_by:
                raise MeetingError("invalid", "--apply needs --confirmed-by")
            record = _load_preview(root, a.apply)
            ready = _not_ready(files) if record["full_change"].get("approve") else None
            events = files.update(lambda review, model: apply(review, model, record, confirmed_by=a.confirmed_by,
                                                              confirmation=a.confirmation, now=now, not_ready=ready))
            (_previews(root) / f"{a.apply}.json").unlink(missing_ok=True)
    except em_browser.OutsideProject as exc:
        meeting._error(a.json, "outside project", str(exc).removeprefix("outside project: "))
        return 2
    except MeetingError as exc:
        meeting._error(a.json, exc.category, str(exc).split(": ", 1)[1])
        return 1
    print(json.dumps({"ok": True, "events": events}, ensure_ascii=False) if a.json
          else "\n".join(f"{e['type']}: {', '.join(f'{k}={v}' for k, v in e.items() if k != 'type')}" for e in events))
    return 0


def skill_cli(argv: list[str]) -> int:
    """``em-browser skill --install [--user] [--force]``: the em-browser skills (voice, qa) for Claude Code and Codex."""
    import em_browser
    ap = argparse.ArgumentParser(prog="em-browser skill",
                                 description=f"Install the agent skills {', '.join(SKILLS)} (Claude Code: .claude/skills, "
                                             "Codex: .agents/skills).")
    ap.add_argument("model", nargs="?", default="model/event-model.yaml",
                    help="a model in the project (finds the project root; default: model/event-model.yaml)")
    ap.add_argument("--install", action="store_true", required=True)
    ap.add_argument("--user", action="store_true", help="install once for your user (~/.claude, ~/.agents)")
    ap.add_argument("--force", action="store_true", help="replace a copy that was edited")
    ap.add_argument("--root", help=em_browser.ROOT_HELP)
    a = ap.parse_args(argv[1:] if argv and argv[0] == "skill" else argv)
    if a.user:
        where = (None, Path.home())
    else:
        model = Path(a.model).expanduser().resolve()
        root = em_browser.project_root(model if model.exists() else Path.cwd() / "x", a.root)
        allowed = ("claude", "codex")
        if model.exists():
            import agent_runner
            try:
                allowed = agent_runner.in_force(em_browser.load_config(model, None, a.root)[0])["allowed"]
            except agent_runner.AgentError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        where = (root, None, allowed)
    code = 0
    for skill in SKILLS:        # an edited copy of one skill does not stop the other
        targets = skill_targets(*where, skill=skill)
        try:
            events = install_skill(targets, version=em_browser.__version__, force=a.force, skill=skill)
        except MeetingError as exc:
            print(f"error: {exc}", file=sys.stderr)
            code = 1
            continue
        if not events:
            print(f"{skill} is up to date: " + ", ".join(str(t) for t in targets))
        for e in events:
            print(f"{skill} {e['version']} {'updated' if e['updated'] else 'installed'}: " + ", ".join(e["paths"]))
    return code
