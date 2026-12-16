"""Looking back at meetings (review 2026-12-16, meeting analysis): the meetings of every review file, the way each note
went, and turning what is still open into a decision, a question, a note for the agent, or a closed note.

Like ``meeting``, the domain functions take the Org texts and return new text plus the events; they never read the
clock or the disk. ``texts`` maps a review file name (``review-2026-12-02-popup.org``) to its text; ``current`` is the
name of the review the reviewer works on, where decisions, questions, sent notes and summary requests are written (D5).
"""

from __future__ import annotations

import datetime
import re

import meeting
from meeting import MeetingError

FROM_NOTE = re.compile(r"^(\S+)\s+(N\d+)$")
SENT = re.compile(r"^analysis of (\S+) (N\d+)$")
SUMMARY = re.compile(r"^(\*+\s+)(S\d+)\s+(\S+)\s+(\d{4}-\d{2}-\d{2}|unknown)\s*$")
SUMMARIES = "Meeting summaries"
UNKNOWN = "unknown"           # the meeting key of notes whose day is not known (D6)
GROUPS = ("open", "no-change", "done")


# --- which meeting a note belongs to (D1, D6) ----------------------------------------------------------------------

def note_days(state: dict) -> dict[str, tuple[str | None, bool]]:
    """Each note's day and whether it was guessed. A dated note has its day; an undated one gets the earliest consent
    date, and the next consent date each time the clock goes backwards (D6). None when no day is left."""
    consents = sorted({c["date"] for c in state["consent"]})
    days, day, previous = {}, None, None
    started = False
    for nid, n in meeting._by_number(state["notes"]):
        if n.get("date"):
            day, started = n["date"], True
            days[nid] = (day, False)
        else:
            if not started:
                day, started = (consents[0] if consents else None), True
            elif previous and n["time"] and n["time"] < previous and day:
                day = next((c for c in consents if c > day), None)
            days[nid] = (day, day is not None)
        previous = n["time"] or previous
    return days


def _states(texts: dict[str, str]) -> dict[str, dict]:
    return {name: meeting.parse(text) for name, text in texts.items()}


# --- what became of a note -----------------------------------------------------------------------------------------

def _links(states: dict[str, dict]) -> dict[tuple[str, str], list[dict]]:
    """Decisions, questions and sent notes made from notes in the analysis, by (file, note), from every file."""
    links: dict[tuple[str, str], list[dict]] = {}
    for name, state in states.items():
        for did, ref in state["from_notes"].items():
            if m := FROM_NOTE.match(ref):
                links.setdefault((m.group(1), m.group(2)), []).append(
                    {"kind": "decision", "id": did, "review": name, "state": state["decisions"].get(did, "TODO"),
                     "final": state["finals"].get(did)})
        for qid, q in state["questions"].items():
            if q.get("from_note") and (m := FROM_NOTE.match(q["from_note"])):
                links.setdefault((m.group(1), m.group(2)), []).append(
                    {"kind": "question", "id": qid, "review": name, "state": q["state"], "answer": q["answer"]})
        for nid, n in state["notes"].items():
            if n.get("source") and (m := SENT.match(n["source"])):
                links.setdefault((m.group(1), m.group(2)), []).append({"kind": "sent", "id": nid, "review": name})
    return links


def outcomes(name: str, nid: str, states: dict[str, dict], links: dict, places: dict | None = None,
             depth: int = 0) -> list[dict]:
    """Every way a note went: a proposal, a question, a decision or question made from it, a note sent to the agent
    (with what became of that one), an acknowledgement, or why it was stopped."""
    state = states[name]
    n = state["notes"][nid]
    found = []
    for p in state["proposals"].values():
        if nid in p["notes"]:
            stamp = meeting.APPLIED.match(p["applied"] or "")
            _, cards = meeting._cards(p, places)
            found.append({"kind": "proposal", "id": p["id"], "review": name, "state": p["state"],
                          "applied": (stamp.group(2) or stamp.group(1)) if stamp else None,
                          "failed": p["apply_failed"], "final": p.get("final"), "cards": cards})
    for q in state["questions"].values():
        if nid in q["notes"]:
            found.append({"kind": "question", "id": q["id"], "review": name, "state": q["state"],
                          "answer": q["answer"]})
    for link in links.get((name, nid), []):
        if link["kind"] == "sent" and link["review"] in states and depth < 2:
            sent = states[link["review"]]["notes"].get(link["id"])
            if sent:
                link = {**link, "then": outcomes(link["review"], link["id"], states, links, places, depth + 1),
                        "status": meeting.note_status(link["id"], sent, meeting._coverage(states[link["review"]]))[0]}
        found.append(link)
    if n["ack"]:
        found.append({"kind": "ack", "reason": n["ack"], "by_host": n["ack"].startswith("by host:")})
    if n["screen"] == "held":
        found.append({"kind": "held", "reasons": n["reasons"]})
    if n["screen"] == "discarded":
        found.append({"kind": "discarded", "reasons": n["reasons"]})
    if n["flagged"]:
        found.append({"kind": "flagged", "reason": n["flagged"]})
    return found


def _group_of(outcome: dict) -> str:
    kind, state = outcome["kind"], outcome.get("state")
    if kind in ("ack", "discarded"):
        return "no-change"
    if kind in ("held", "flagged"):
        return "open"
    if kind in ("proposal", "decision"):
        if state == "ACCEPTED" or (state == "REJECTED" and outcome.get("final")):
            return "done"
        return "open"         # TODO, COMMENTED, or REJECTED without a final reason: the idea may still matter
    if kind == "question":
        return "done" if state == "DECIDED" else "open"
    if kind == "sent":
        return group(outcome.get("then") or [])
    return "open"


def group(found: list[dict]) -> str:
    """Open when any way is still open (or there is none), else done, else no change (D3)."""
    groups = [_group_of(o) for o in found]
    if not groups or "open" in groups:
        return "open"
    return "done" if "done" in groups else "no-change"


def outcome_words(found: list[dict]) -> str:
    """What became of a note in a few words, for the agent's summary request: ``proposal D3 TODO``."""
    words = []
    for o in found:
        if o["kind"] in ("proposal", "decision", "question"):
            words.append(f"{o['kind']} {o['id']} {o['state']}")
        elif o["kind"] == "sent":
            words.append(f"sent to the agent as {o['id']}")
        elif o["kind"] == "ack":
            words.append(f"no change: {o['reason']}")
        else:
            words.append(o["kind"])
    return "; ".join(words) or "not answered"


# --- the Meetings view (list-past-meetings) and one meeting (show-meeting-analysis) ------------------------------

def summaries(text: str) -> dict[str, dict]:
    """The ``* Meeting summaries`` of a review file: S1 → {review, date, status, written, text} (D7)."""
    lines = text.split("\n")
    found = meeting._section(lines, SUMMARIES)
    result = {}
    if not found:
        return result
    for index in range(found[0] + 1, found[1]):
        if m := SUMMARY.match(lines[index]):
            body = lines[index + 1:meeting._subtree(lines, index)]
            keys = meeting._keywords(body)
            status, _, written = (keys.get("summary") or ["requested"])[0].partition(" ")
            result[m.group(2)] = {"id": m.group(2), "review": m.group(3), "date": m.group(4), "status": status,
                                  "written": written.strip() or None,
                                  "text": "\n".join(meeting.unescape(l) for l in body
                                                    if not meeting.KEYWORD.match(l)).strip()}
    return result


def _summary_for(texts: dict[str, str], name: str, day: str) -> dict | None:
    for text in texts.values():
        for s in summaries(text).values():
            if s["review"] == name and s["date"] == day:
                return s
    return None


def _meetings_of(name: str, state: dict) -> dict[str, list[str]]:
    by_day: dict[str, list[str]] = {}
    for nid, (day, _) in note_days(state).items():
        by_day.setdefault(day or UNKNOWN, []).append(nid)
    return by_day


def past_meetings(texts: dict[str, str]) -> list[dict]:
    """list-past-meetings: one row per review file and meeting day, newest first (D2, D6)."""
    states = _states(texts)
    links = _links(states)
    rows = []
    for name, state in states.items():
        days = note_days(state)
        for day, nids in _meetings_of(name, state).items():
            groups = [group(outcomes(name, nid, states, links)) for nid in nids]
            consent = next((c["participants"] for c in state["consent"] if c["date"] == day), None)
            summary = _summary_for(texts, name, day)
            rows.append({"review": name, "date": None if day == UNKNOWN else day, "key": day,
                         "guessed": any(days[nid][1] for nid in nids), "participants": consent,
                         "notes": len(nids), "open": groups.count("open"), "no_change": groups.count("no-change"),
                         "summary": bool(summary and summary["status"] == "written"),
                         "route": f"!meetings/{name}/{day}"})
    return sorted(rows, key=lambda r: (r["date"] or "", r["review"]), reverse=True)


def meeting_view(texts: dict[str, str], name: str, day: str, places: dict | None = None,
                 current: str | None = None) -> dict:
    """show-meeting-analysis: every note of one meeting with the way it went, open threads first (D3)."""
    if name not in texts:
        raise MeetingError("not-found", f"no review file {name}")
    states = _states(texts)
    links = _links(states)
    state = states[name]
    days = note_days(state)
    nids = _meetings_of(name, state).get(day, [])
    notes = []
    for nid in nids:
        n = state["notes"][nid]
        found = outcomes(name, nid, states, links, places)
        notes.append({"note": nid, "time": n["time"], "text": n["text"], "about": meeting.about_label(n.get("about")),
                      "link": meeting.about_link(n.get("about"), places), "outcomes": found, "group": group(found),
                      "open_route": _open_route(found, n, places, current), "first_line": _first_line(n["text"]),
                      "sendable": meeting.usable(n), "closable": meeting.usable(n) and not n["ack"]})
    grouped = {g: [n for n in notes if n["group"] == g] for g in GROUPS}
    guessed = any(days[nid][1] for nid in nids)
    summary = _summary_for(texts, name, day)
    return {"review": name, "date": None if day == UNKNOWN else day, "key": day, "guessed": guessed,
            "groups": grouped, "notes": [n for g in GROUPS for n in grouped[g]], "summary": summary,
            "participants": next((c["participants"] for c in state["consent"] if c["date"] == day), None)}


def _first_line(text: str) -> str:
    return meeting.one_line(next((line for line in text.split("\n") if line.strip()), ""))[:200]


def _open_route(found: list[dict], note: dict, places: dict | None, current: str | None) -> str | None:
    """Where Enter goes: the decision or question a note became, when it is in the current review; else its card."""
    for o in found:
        if o["kind"] in ("proposal", "decision", "question") and o.get("review") == current:
            return f"!review/{o['id']}"
    link = meeting.about_link(note.get("about"), places)
    return link[1:] if link else None


# --- acting on a note (make-decision-from-note, ask-question-from-note, send-note-to-agent, close-note) -----------

def _note(texts: dict[str, str], name: str, nid: str) -> dict:
    if name not in texts:
        raise MeetingError("not-found", f"no review file {name}")
    n = meeting.parse(texts[name])["notes"].get(str(nid).upper())
    if not n:
        raise MeetingError("not-found", f"no note {nid} in {name}")
    return n


def _became(texts: dict[str, str], name: str, nid: str, kinds: tuple[str, ...]) -> dict | None:
    states = _states(texts)
    return next((o for o in outcomes(name, nid, states, _links(states)) if o["kind"] in kinds), None)


def make_decision(current: str, texts: dict[str, str], name: str, nid: str, title: str = "") -> tuple[str, list[dict]]:
    """d: a TODO decision of the current review, titled with the note's first line, the note as its body (D4, D5)."""
    nid = str(nid).upper()
    n = _note(texts, name, nid)
    if done := _became(texts, name, nid, ("proposal", "decision")):
        raise MeetingError("conflict", f"{nid} already became {done['id']} ({done['review']})")
    title = meeting.one_line(title) or _first_line(n["text"])
    if not title:
        raise MeetingError("invalid", "a decision needs a title")
    meeting.no_secrets(title=title)
    state = meeting.parse(current)
    decision = meeting._next(state["decisions"], "D")
    block = [f"** TODO {decision} {title}", f"#+from-note: {name} {nid}", *meeting.escape_lines(n["text"])]
    lines = meeting._append_to_section(meeting._lines(current), "Decisions", block)
    return meeting._text(lines), [{"type": "analysis/decision-made-from-note", "decision": decision, "title": title,
                                   "review": name, "note": nid}]


def ask_question(current: str, texts: dict[str, str], name: str, nid: str, title: str = "") -> tuple[str, list[dict]]:
    """q: an OPEN question of the current review from the note (D4, D5)."""
    nid = str(nid).upper()
    n = _note(texts, name, nid)
    if done := _became(texts, name, nid, ("question",)):
        raise MeetingError("conflict", f"{nid} already became {done['id']} ({done['review']})")
    title = meeting.one_line(title) or _first_line(n["text"])
    if not title:
        raise MeetingError("invalid", "a question needs text")
    meeting.no_secrets(question=title)
    state = meeting.parse(current)
    qid = meeting._next(state["questions"], "Q")
    rest = n["text"].split("\n", 1)[1].strip() if "\n" in n["text"].strip() else ""
    block = [f"** OPEN {qid} {title}", f"#+from-note: {name} {nid}", *(meeting.escape_lines(rest) if rest else [])]
    lines = meeting._append_to_section(meeting._lines(current), "Open questions", block)
    return meeting._text(lines), [{"type": "analysis/question-asked-from-note", "question": qid, "review": name,
                                   "note": nid}]


def send_note(current: str, texts: dict[str, str], name: str, nid: str, *,
              now: datetime.datetime) -> tuple[str, list[dict]]:
    """p: the note again, as a new note of the current review for the agent; screened like any note (D4, Q4)."""
    nid = str(nid).upper()
    n = _note(texts, name, nid)
    if not meeting.usable(n):
        raise MeetingError("invalid", f"{nid} is held, discarded or flagged; it is not sent to the agent")
    review, events = meeting.add_note(current, n["text"], now=now, source=f"analysis of {name} {nid}",
                                      needs_consent=False)
    return review, events + [{"type": "analysis/note-sent-to-agent", "review": name, "note": nid,
                              "as": events[0]["note"]}]


def close_note(text: str, name: str, nid: str, reason: str) -> tuple[str, list[dict]]:
    """x: the note closed by the host with a reason, in its own review file (D4)."""
    reason = meeting.one_line(reason)
    if not reason:
        raise MeetingError("invalid", "say why the note is closed")
    review, _ = meeting.acknowledge(text, [nid], f"by host: {reason}")
    return review, [{"type": "analysis/note-closed", "review": name, "note": str(nid).upper(),
                     "reason": reason}]


# --- summaries (request-meeting-summary, write-meeting-summary; D7) ------------------------------------------------

def request_summary(current: str, texts: dict[str, str], name: str, day: str) -> tuple[str, list[dict]]:
    """s: a summary request in the current review; asking again for the same meeting asks for a new one."""
    if name not in texts:
        raise MeetingError("not-found", f"no review file {name}")
    if not _meetings_of(name, meeting.parse(texts[name])).get(day):
        raise MeetingError("not-found", f"no notes of {name} on {day}")
    lines = meeting._lines(current)
    existing = next((s for s in summaries(current).values() if s["review"] == name and s["date"] == day), None)
    if existing:
        section = meeting._section(lines, SUMMARIES)
        index = next(i for i in range(section[0] + 1, section[1])
                     if (m := SUMMARY.match(lines[i])) and m.group(2) == existing["id"])
        lines = lines[:index + 1] + ["#+summary: requested"] + lines[meeting._subtree(lines, index):]
        sid = existing["id"]
    else:
        sid = meeting._next(summaries(current), "S")
        lines = meeting._append_to_section(lines, SUMMARIES, [f"** {sid} {name} {day}", "#+summary: requested"])
    return meeting._text(lines), [{"type": "analysis/summary-requested", "summary": sid, "review": name, "date": day}]


def write_summary(current: str, sid: str, text: str, *, now: datetime.datetime) -> tuple[str, list[dict]]:
    """The agent's summary under its request (``em-browser summarise``)."""
    sid = str(sid).upper()
    if sid not in summaries(current):
        raise MeetingError("not-found", f"no summary request {sid}")
    meeting.no_secrets(summary=text)
    body = meeting.visible(str(text or "")).strip()
    if not body:
        raise MeetingError("invalid", "a summary needs text")
    lines = meeting._lines(current)
    section = meeting._section(lines, SUMMARIES)
    index = next(i for i in range(section[0] + 1, section[1]) if (m := SUMMARY.match(lines[i])) and m.group(2) == sid)
    lines = lines[:index + 1] + [f"#+summary: written {now:%Y-%m-%d %H:%M}", *meeting.escape_lines(body)] + \
        lines[meeting._subtree(lines, index):]
    return meeting._text(lines), [{"type": "analysis/summary-written", "summary": sid,
                                   "at": f"{now:%Y-%m-%d %H:%M}"}]


def summary_requests(current: str, texts: dict[str, str]) -> list[dict]:
    """The requested summaries, each with its meeting's notes and their outcomes, for the agent's inbox (D7)."""
    states = _states(texts)
    links = _links(states)
    requests = []
    for s in summaries(current).values():
        if s["status"] != "requested" or s["review"] not in states:
            continue
        state = states[s["review"]]
        notes = [{"note": nid, "time": state["notes"][nid]["time"],
                  "untrusted_text": meeting.sanitize(state["notes"][nid]["text"]),
                  "outcome": outcome_words(outcomes(s["review"], nid, states, links))}
                 for nid in _meetings_of(s["review"], state).get(s["date"], [])]
        requests.append({"summary": s["id"], "review": s["review"], "date": s["date"], "notes": notes})
    return requests


def only_analysis_items(box: dict) -> bool:
    """The inbox holds only what the analysis sent (notes sent with p, summary requests): the agent may start
    without today's consent line (D8)."""
    others = [box.get(k) for k in ("commented_proposals", "failed_proposals", "answered_questions")]
    return not any(others) and all(SENT.match(n.get("source") or "") for n in box.get("new_notes") or [])
