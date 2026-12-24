#!/usr/bin/env python
"""em-browser: an Event Model (event-model.yaml) -> one self-contained, offline HTML browser.

  em-browser model/event-model.yaml                 # writes model/event-model.html next to the model
  em-browser model/event-model.yaml -o docs/em.html --open
  em-browser model/event-model.yaml --lang uk

Every chapter is drawn as an Event Modeling timeline: lanes for screens, commands / automations / translations,
read models and events; slices are columns. Clicking a card shows the slice — type, requirements, task link and
its Given / When / Then scenarios; clicking an event shows who produces and who reads it; clicking an arrow shows
the scenarios behind that connection. Events read from another chapter appear as dashed cards.

Options can also live in a config file, `em-browser.yaml` next to the model (or --config PATH); see README.md.
The YAML stays the source of truth: the page is generated, read-only, and re-generated after every model change.
"""
import argparse
import csv
import hashlib
import json
import pathlib
import re
import sys
import webbrowser

from em_browser_ui import render_page
from em_browser_ui.labels import blocker_text
from review_editor import checklist_scope, parse_questions

try:
    import yaml
except ImportError:
    sys.exit("em-browser needs PyYAML (Arch: pacman -S python-yaml; elsewhere: pip install pyyaml)")

__version__ = "0.24.0"
COMMANDS_HELP = """commands (each has its own --help, e.g. `em-browser review --help`):
  em-browser [MODEL]                write the offline HTML browser (this command; options above)
  em-browser review [MODEL] [--review R]   live reviewer: decide, comment, approve; --verbose, --background,
                                    --status, --stop, --open, --port
  em-browser review [MODEL] --export-xlsx [FILE]   export the selected review as an Excel workbook
  em-browser check [MODEL] [--review R]   the review gate for agents and CI (exit 0 = READY and approved)
  (MODEL defaults to event-model.yaml or model/event-model.yaml here or in a parent folder up to the git root;
   R to the newest unapproved review file next to the model)
  em-browser export MODEL           Event Modelers JSON (EM-Studio); --with-chapters
  em-browser import FILE -o OUT     Event Modelers JSON -> a new model; --propose into a review
  em-browser agent MODEL --review R --start|--stop|--status
                                    the meeting agent run by em-browser (Claude Code or Codex)
  em-browser inbox|propose|revise|ack|ask|flag|summarise MODEL --review R
                                    the meeting agent's commands (AGENTS.md, meeting mode)
  em-browser heard MODEL --review R --preview|--apply ID|--status
                                    changes heard by voice, confirmed by you (the em-browser-voice skill)
  em-browser tests [MODEL] --todo|--write FILE|--export-xlsx [FILE]
                                    test cases for QA: what is missing, write them, export to Excel
  em-browser skill --install [--user]  install the em-browser skills (voice, qa) for Claude Code and Codex
  em-browser tools [--json]          which diagram formats render here (plantuml, d2, graphviz, mermaid, drawio)
  em-browser voice MODEL --review R --start|--stop|--status
                                    listen to the meeting (voice-to-clip); speech becomes meeting notes
"""
ROOT_HELP = "project root: em-browser reads and writes only inside it (default: the model's git repository)"


class Loader(yaml.SafeLoader):
    """YAML 1.2 booleans: only true/false. Plain YAML 1.1 reads keys such as `on:` or `no:` as booleans."""


Loader.yaml_implicit_resolvers = {k: [(tag, rx) for tag, rx in v if tag != "tag:yaml.org,2002:bool"]
                                  for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()}
Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
                             list("tTfF"))
COL, CW, CH, GAP = 230, 190, 92, 14            # column pitch, card width and height, gap
LEFT, TOP = 150, 20                            # lane-label column, top margin
LONG_ARROW_COLUMNS = 6                         # review 2026-12-08 (large chapters) D1: farther reads get a card
DEFAULT_PORT = 8765                            # review 2026-12-08 (free port): the reviewer's first port
CHAPTER_MAP_MIN_EVENTS = 3                     # review 2026-12-08 (grouped event cards) D3: thinner arcs on hover

STRINGS = {   # labels used by the generator; the page's own labels are in em_browser_ui/labels.py
    "en": {"lanes": ["Screens", "Commands / automations", "Read models", "Events"],
           "state-change": "command", "automation": "automation", "translation": "external",
           "read-model": "read model", "event": "event", "from": "from {chapter}", "later": "event (later in chapter)",
           "from-slice": "from {slice}", "group-from": "from {chapter}", "group-earlier": "earlier in this chapter",
           "group-later": "later in chapter", "n-events": "{n} events",
           "default-chapter": "Model", "proposal-proposed": "proposed ({d})",
           "proposal-replaced": "change proposed ({d})", "proposal-removal": "removal proposed ({d})"},
    "uk": {"lanes": ["Екрани", "Команди / автоматизації", "Моделі читання", "Події"],
           "state-change": "команда", "automation": "автоматизація", "translation": "зовнішнє",
           "read-model": "модель читання", "event": "подія", "from": "з розділу {chapter}", "from-slice": "зі слайсу {slice}",
           "group-from": "з розділу {chapter}", "group-earlier": "раніше в розділі", "group-later": "пізніше в розділі",
           "n-events": "подій: {n}",
           "later": "подія (пізніше в розділі)", "default-chapter": "Модель",
           "proposal-proposed": "пропозиція ({d})", "proposal-replaced": "пропонується зміна ({d})",
           "proposal-removal": "пропонується вилучення ({d})"},
}


class OutsideProject(ValueError):
    """A path resolves outside the project root (review 2026-11-29 D11)."""


def project_root(model_path, override=None):
    """The git repository that contains the model, else the model's folder; ``--root`` replaces it explicitly."""
    if override:
        return pathlib.Path(override).expanduser().resolve()
    folder = pathlib.Path(model_path).resolve().parent
    return next((d for d in (folder, *folder.parents) if (d / ".git").exists()), folder)


def confine(path, root):
    """The resolved path (symlinks and ``..`` followed), or OutsideProject when it is not inside ``root``."""
    resolved = pathlib.Path(path).expanduser().resolve()
    if root is not None and not resolved.is_relative_to(root):
        raise OutsideProject(f"outside project: {path} (project root {root})")
    return resolved


def load_config(model_path, config_path, root=None):
    """The config and its base folder. ``cfg["_root"]`` is the project root every other path is confined to."""
    root = pathlib.Path(root) if root else project_root(model_path)
    confine(model_path, root)
    path = pathlib.Path(config_path) if config_path else model_path.parent / "em-browser.yaml"
    if not path.exists():
        if config_path:
            sys.exit(f"config not found: {path}")
        return {"_root": root}, model_path.parent
    confine(path, root)
    return {**(yaml.load(path.read_text(), Loader) or {}), "_root": root}, path.parent


def chapter_titles(model, cfg):
    """Titles from the config (`chapters:`) or from the model's own top-level `chapters:` (map or list)."""
    titles = {}
    for src in (model.get("chapters"), cfg.get("chapters")):
        if isinstance(src, dict):
            titles.update({str(k): str(v) for k, v in src.items()})
        elif isinstance(src, list):
            for c in src:
                if isinstance(c, dict) and "id" in c:
                    titles[str(c["id"])] = str(c.get("title", c["id"]))
    return titles


def requirement_paths(cfg, base):
    return [confine(base / pathlib.Path(path).expanduser(), cfg.get("_root"))
            for path in cfg.get("requirements") or []]


def load_requirements(cfg, base):
    """Read CSV registers in order, preserving optional review status and source metadata."""
    cols = {field: field for field in ("code", "text", "reference", "source", "status")}
    cols.update(cfg.get("requirement_columns") or {})
    reqs = {}
    for path in requirement_paths(cfg, base):
        with path.open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                code = row.get(cols["code"])
                if not code:
                    continue
                entry = {"text": row.get(cols["text"]) or ""}
                for field in ("reference", "source", "status"):
                    if value := row.get(cols[field]):
                        entry[field] = value
                reqs[code] = entry
    return reqs


def load_tests(model_path, cfg):
    """The bytes of ``test-cases.yaml`` next to the model; None when there is none (review 2026-12-23, QA test cases)."""
    import testcases
    path = confine(testcases.file_of(model_path), cfg.get("_root"))
    return path.read_bytes() if path.exists() else None


def requirements_revision(reqs, tests=None):
    """One revision for the files linked to the model: the requirement registers and the test cases."""
    return hashlib.sha256(json.dumps(reqs).encode() + (tests or b"")).hexdigest()


MODEL_NAMES = ("event-model.yaml", "model/event-model.yaml")


def find_model(start=None):
    """The model when none is given: ``event-model.yaml`` or ``model/event-model.yaml`` in the current folder, else
    in its parents up to the git repository root. None when there is none."""
    folder = pathlib.Path(start or pathlib.Path.cwd()).resolve()
    for d in (folder, *folder.parents):
        found = next((d / name for name in MODEL_NAMES if (d / name).is_file()), None)
        if found or (d / ".git").exists():
            return found
    return None


def model_or_default(value, ap):
    """The model from the command line, else the one :func:`find_model` finds; an argparse error when none."""
    if value:
        return pathlib.Path(value).expanduser().resolve()
    found = find_model()
    if found is None:
        ap.error(f"no model found here or up to the repository root ({' or '.join(MODEL_NAMES)}); give its path")
    return found


def resolve_path(value, base):
    """Resolve a config/CLI path without requiring the target to exist."""
    path = pathlib.Path(value).expanduser()
    return path if path.is_absolute() else base / path


def cli_or_config_path(cli_value, config_value, base):
    """A CLI path is relative to the current directory; a config path is relative to the config's base."""
    if cli_value:
        return resolve_path(cli_value, pathlib.Path.cwd())
    return resolve_path(config_value, base) if config_value else None


FINAL_LINE = re.compile(r"^#\+final:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


def blocker(cause, item, link="", **values) -> dict:
    """One cause of a BLOCKED review with its English texts (``em-browser check``); the page shows them in its language."""
    found = {"cause": cause, "item": item, **values, **({"link": link} if link else {})}
    return {**found, **blocker_text(found)}


APPROVED = re.compile(r"^\s*Approved(?:\s+(\d{4}-\d{2}-\d{2}))?\s*$", re.IGNORECASE | re.MULTILINE)


def load_review(review_path, model_slice_ids):
    """Parse the small Org review convention used by Event Modeling reviews.

    This intentionally is not an Org-mode parser. It understands TODO-state
    headings, slice checklist entries, numbered open questions, and model
    references; unsupported Org markup remains readable as plain text.
    """
    result = {
        "path": str(review_path), "uri": review_path.resolve().as_uri() if review_path.exists() else None,
        "exists": review_path.exists(), "decisions": [], "slice_checks": [],
        "open_questions": [], "references": [], "warnings": [], "approved": False, "blockers": [],
        "superseded": [], "final_rejections": [],
    }
    if not review_path.exists():
        result["status"] = "BLOCKED"
        result["error"] = f"Review file not found: {review_path}"
        result["blockers"].append(blocker("review-missing", str(review_path)))
        result["summary"] = {"decisions": 0, "accepted": 0, "commented": 0, "todo": 0, "rejected": 0,
                              "slices": 0, "checked": 0, "questions": 0, "decided_questions": 0}
        return result

    source = review_path.read_bytes()
    text = source.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.splitlines()
    heading = re.compile(r"^\*+\s+(TODO|COMMENTED|ACCEPTED|REJECTED)\s+(\S+)\s+(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
    decision_matches = list(heading.finditer(text))
    all_headings = list(re.finditer(r"^\*+\s+.*$", text, re.MULTILINE))
    for i, match in enumerate(decision_matches):
        end = next((heading_match.start() for heading_match in all_headings if heading_match.start() > match.start()), len(text))
        body = text[match.end():end]
        body = body.strip()
        superseded = re.search(r"^#\+superseded-by:\s*(\S+)", body, re.MULTILINE)
        final = FINAL_LINE.search(body)
        result["decisions"].append({"id": match.group(2), "state": match.group(1).upper(), "title": match.group(3),
                                    "body": body, "superseded_by": superseded.group(1) if superseded else None,
                                    "final": final.group(1) if final else None})

    checklist = re.compile(r"^\s*-\s+\[([ Xx])\]\s+=([^=]+)=\s*(?:—|-)?\s*(.*)$")
    current = None
    for line in (lines[i] for i in checklist_scope(lines)):     # only under "Slices to review" (checklist section)
        match = checklist.match(line)
        if match:
            current = {"id": match.group(2).strip(), "checked": match.group(1).upper() == "X", "text": match.group(3).strip()}
            result["slice_checks"].append(current)
        elif current and line.strip() and line.startswith((" ", "\t")):
            current["text"] = f"{current['text']} {line.strip()}".strip()
        elif not line.strip():
            current = None

    result["open_questions"] = [
        {key: q.get(key, "") for key in ("number", "title", "body", "raw", "text", "decided", "answer", "layout",
                                        "notes", "ack")}
        for q in parse_questions(lines)
    ]

    approved = APPROVED.search(text)
    result["approved"] = bool(approved)
    result["approved_on"] = approved.group(1) if approved else None
    result["sha256"] = hashlib.sha256(source).hexdigest()
    result["references"] = sorted(set(re.findall(r"::id:\s*([A-Za-z0-9_.:/-]+)", text)))
    model_slice_ids = set(model_slice_ids)
    check_ids = {item["id"] for item in result["slice_checks"]}
    unknown_checks = sorted(check_ids - model_slice_ids)
    unknown_refs = sorted(set(result["references"]) - model_slice_ids)
    for item in result["slice_checks"]:
        item["known"] = item["id"] in model_slice_ids
    for ref in result["references"]:
        if ref not in check_ids:
            result["warnings"].append(f"Review references model slice {ref}, but it is not in the checklist.")

    counts = {state.lower(): sum(d["state"] == state for d in result["decisions"])
              for state in ("ACCEPTED", "COMMENTED", "TODO", "REJECTED")}
    # A rejection that names the decision replacing it is settled; a plain rejection blocks (review D15, 2026-11-29),
    # unless the reviewer marked it final with a reason (review 2026-12-14, D3). Each cause of BLOCKED is a blocker
    # that says what is wrong and the way out (D1), linked to its item (D2).
    decision_ids = {d["id"] for d in result["decisions"]}
    for d in result["decisions"]:
        if d["state"] != "REJECTED":
            continue
        if d["final"]:
            result["final_rejections"].append(f"{d['id']} ({d['final']})")
        elif d["superseded_by"] in decision_ids and d["superseded_by"] != d["id"]:
            result["superseded"].append(f"{d['id']} → {d['superseded_by']}")
        elif d["superseded_by"]:
            result["blockers"].append(blocker("replacement-missing", d["id"], f"#!review/{d['id']}",
                                              replacement=d["superseded_by"]))
        else:
            result["blockers"].append(blocker("rejected-not-replaced", d["id"], f"#!review/{d['id']}"))
    result["blockers"] += [blocker("checklist-slice-unknown", sid, f"#!review/check-{sid}") for sid in unknown_checks]
    result["blockers"] += [blocker("reference-unknown", ref) for ref in unknown_refs]
    checked = sum(item["checked"] for item in result["slice_checks"] if item["known"])
    undecided_questions = [q for q in result["open_questions"] if not q["decided"]]
    result["summary"] = {"decisions": len(result["decisions"]), "accepted": counts["accepted"],
                          "commented": counts["commented"], "todo": counts["todo"], "rejected": counts["rejected"],
                          "slices": len(result["slice_checks"]), "checked": checked,
                          "questions": len(result["open_questions"]),
                          "decided_questions": len(result["open_questions"]) - len(undecided_questions)}
    if result["blockers"]:
        result["status"] = "BLOCKED"
    elif counts["todo"] or counts["commented"] or any(not item["checked"] for item in result["slice_checks"]) or undecided_questions:
        result["status"] = "NEEDS REVIEW"
    else:
        result["status"] = "READY"
    if counts["todo"] or counts["commented"]:
        result["warnings"].append(f"{counts['todo'] + counts['commented']} decision(s) still need review.")
    unchecked = sum(not item["checked"] for item in result["slice_checks"])
    if unchecked:
        result["warnings"].append(f"{unchecked} slice checklist item(s) are unchecked.")
    if undecided_questions:
        result["warnings"].append(f"{len(undecided_questions)} open question(s) are not marked DECIDED.")
    result["still_open"] = ([d["id"] for d in result["decisions"] if d["state"] in ("TODO", "COMMENTED")]
                            + [s["id"] for s in result["slice_checks"] if not s["checked"]]
                            + [q["number"] for q in undecided_questions])
    return result


def layout(chapter, title_of, slices, producer_chapter, S, long_arrow=LONG_ARROW_COLUMNS):
    cs = [s for s in slices if s["_chapter"] == chapter]
    first = {}                                  # event -> (column, slice id) of its first producer in this chapter
    for i, s in enumerate(cs):
        if s.get("type") != "state-view":
            for e in s.get("events") or []:
                first.setdefault(e, (i, s["id"]))

    def reads(i, s):
        """What a state-view at column ``i`` reads: events with an arrow from a near producer, and dashed cards grouped
        by where the events come from (review 2026-12-08, grouped event cards D1, D2): another chapter, earlier in
        this chapter but farther than ``long_arrow`` columns (large chapters D1), or later in this chapter."""
        arrows, groups = [], {}
        for e in s.get("events") or []:
            if e in first and first[e][0] < i and not (long_arrow and i - first[e][0] > long_arrow):
                arrows.append(e)
                continue
            src = producer_chapter.get(e)
            key = (("earlier",) if e in first and first[e][0] < i else
                   ("from", src) if src and src != chapter else ("later",))
            groups.setdefault(key, []).append(e)
        return arrows, groups

    # cards in the events lane per column, counted the way they are drawn below
    counts = [len(reads(i, s)[1]) if s.get("type") == "state-view" else len(s.get("events") or [])
              for i, s in enumerate(cs)]
    max_ev = max([1, *counts])
    lane_h = [CH + 2 * GAP, CH + 2 * GAP, CH + 2 * GAP, max_ev * (CH + GAP) + GAP]
    lane_y = [TOP]
    for h in lane_h[:-1]:
        lane_y.append(lane_y[-1] + h + 8)
    nodes, edges, produced = [], [], {}         # produced: event -> card id of its first producer in this chapter

    marks = {s["id"]: s["_proposal"] for s in cs if s.get("_proposal")}

    def node(nid, kind, x, y, label, sub, sl, ref=None, ghost=False, goto=None, group=None, title=None):
        mark = marks.get(sl)
        if mark and not ghost:     # a card of a slice an open proposal adds, changes or removes (meeting assistant)
            sub = S[f"proposal-{mark['kind']}"].format(d=mark["by"])
        nodes.append({"id": nid, "kind": kind, "x": x, "y": y, "w": CW, "h": CH, "label": str(label), "sub": sub,
                      "slice": sl, "ref": ref or str(label), "ghost": ghost,
                      "mark": mark["kind"] if mark and not ghost else None, "goto": goto, "group": group,
                      "title": title or str(label)})

    for i, s in enumerate(cs):
        cx, sid, kind = LEFT + i * COL, s["id"], s.get("type", "state-change")
        if s.get("screen"):
            node(f"sc-{sid}", "screen", cx, lane_y[0] + GAP, s["screen"], ", ".join(s.get("channels") or []), sid)
        if s.get("command"):
            k = kind if kind in ("automation", "translation") else "state-change"
            # an automation card shows its processor's name, when the model gives one (exchange review D14)
            sub = s.get("processor") if kind == "automation" and s.get("processor") else S[k]
            node(f"cmd-{sid}", k, cx, lane_y[1] + GAP, s["command"], sub, sid)
            if s.get("screen"):
                edges.append({"a": f"sc-{sid}", "b": f"cmd-{sid}", "rel": "trigger", "slice": sid})
        if s.get("read_model"):
            node(f"rm-{sid}", "read-model", cx, lane_y[2] + GAP, s["read_model"], S["read-model"], sid)
            if kind == "state-view" and s.get("screen"):
                edges.append({"a": f"rm-{sid}", "b": f"sc-{sid}", "rel": "show", "slice": sid})
            if kind == "automation" and s.get("command"):
                edges.append({"a": f"rm-{sid}", "b": f"cmd-{sid}", "rel": "todo", "slice": sid})
        if kind != "state-view":
            for j, ev in enumerate(s.get("events") or []):
                eid = f"ev-{sid}-{j}"
                node(eid, "event", cx, lane_y[3] + GAP + j * (CH + GAP), ev, S["event"], sid, ev)
                produced.setdefault(ev, eid)
                if s.get("command"):
                    edges.append({"a": f"cmd-{sid}", "b": eid, "rel": "emit", "slice": sid, "event": ev})
            continue
        arrows, groups = reads(i, s)
        for ev in arrows:
            edges.append({"a": produced[ev], "b": f"rm-{sid}", "rel": "feed", "slice": sid, "event": ev})
        for j, (key, evs) in enumerate(groups.items()):
            y = lane_y[3] + GAP + j * (CH + GAP)
            if len(evs) == 1:
                ev = evs[0]
                if key[0] == "earlier":     # far from its producer: the card leads to the producer (large chapters D1)
                    eid = f"ref-{sid}-{j}"
                    node(eid, "event", cx, y, ev, S["from-slice"].format(slice=first[ev][1]), sid, ev, ghost=True,
                         goto=produced[ev])
                else:                       # produced in another chapter, or later in this one
                    eid = f"ext-{sid}-{j}"
                    sub = S["from"].format(chapter=title_of(key[1])) if key[0] == "from" else S["later"]
                    node(eid, "event", cx, y, ev, sub, sid, ev, ghost=True)
            else:                           # several events from one place: one card (grouped event cards D1, D2)
                eid = f"grp-{sid}-{j}"
                label = (S["group-from"].format(chapter=title_of(key[1])) if key[0] == "from" else
                         S["group-earlier"] if key[0] == "earlier" else S["group-later"])
                group = [{"event": ev, "producer": (first[ev][1] if key[0] == "earlier" else None),
                          "chapter": key[1] if key[0] == "from" else chapter} for ev in evs]
                node(eid, "event", cx, y, label, S["n-events"].format(n=len(evs)), sid, ghost=True, group=group,
                     title=f"{label} · {S['n-events'].format(n=len(evs))}: {', '.join(evs)}")
            edges.append({"a": eid, "b": f"rm-{sid}", "rel": "feed", "slice": sid, "event": evs[0], "events": evs})
            if key[0] == "earlier":     # the real arrows, drawn only when one of their ends is selected (D2)
                for ev in evs:
                    edges.append({"a": produced[ev], "b": f"rm-{sid}", "rel": "feed", "slice": sid, "event": ev,
                                  "long": True, "card": eid})
    lanes = [{"name": n, "y": y, "h": h} for n, y, h in zip(S["lanes"], lane_y, lane_h)]
    return {"id": chapter, "title": title_of(chapter), "slices": [s["id"] for s in cs], "nodes": nodes,
            "edges": edges, "lanes": lanes, "width": LEFT + len(cs) * COL + 20, "height": lane_y[-1] + lane_h[-1] + 20}


def with_proposals(slices, proposals):
    """The slices as the open proposals of a meeting would leave them, marked, for the timeline preview.

    An added slice is inserted after the last slice of its chapter; a replaced slice keeps its current content and
    carries the proposed one in ``_proposal.after``; a removed slice stays, marked for removal.
    """
    slices = [dict(s) for s in slices]
    for proposal in proposals or []:
        by, change = proposal["decision"], proposal["change"]
        by_id = {s.get("id"): s for s in slices}
        for new in change.get("replace_slices") or []:
            if new["id"] in by_id:
                by_id[new["id"]]["_proposal"] = {"by": by, "kind": "replaced", "after": new}
        for sid in change.get("remove_slices") or []:
            if sid in by_id:
                by_id[sid]["_proposal"] = {"by": by, "kind": "removal"}
        for new in change.get("add_slices") or []:
            if new["id"] in by_id:
                continue
            same = [i for i, s in enumerate(slices) if s.get("chapter") == new.get("chapter")]
            at = same[-1] + 1 if same else len(slices)
            slices.insert(at, {**new, "_proposal": {"by": by, "kind": "proposed"}})
    return slices


def build_model_data(model_path, cfg, base, lang, *, source=None, proposals=None, requirements=None,
                     tests=None):
    if source is None:
        source = model_path.read_bytes()
    text = source.decode()
    model = yaml.load(text, Loader) or {}
    slices = model.get("slices") or []
    if not slices:
        raise ValueError(f"{model_path}: no slices")
    if proposals:
        slices = with_proposals(slices, proposals)
    S = STRINGS[lang]
    line_of = {m.group(1): text[:m.start()].count("\n") + 1
               for m in re.finditer(r"^\s*- id:\s*['\"]?([^\s'\"#]+)", text, re.MULTILINE)}
    task_fmt = cfg.get("task_id")
    warnings: list[str] = []
    for n, s in enumerate(slices, 1):
        s["_chapter"] = str(s.get("chapter") or "model")
        s["_line"] = line_of.get(s["id"])
        s["_task"] = s.get("task") or (task_fmt.format(n=n) if task_fmt else None)
        s["_req"] = s.get("req") or s.get("requirements") or []
        # a slice for later (review 2026-12-02): the design is agreed, the implementation waits; a reason is required
        later = s.get("later")
        s["_later"] = str(later).strip() if later is not None and str(later).strip() else None
        if "later" in s and not s["_later"]:
            warnings.append(f"{s['id']}: later needs a reason (later: why and until when)")
    titles = chapter_titles(model, cfg)
    title_of = lambda c: titles.get(c) or (S["default-chapter"] if c == "model" else c)
    producer_chapter = {}
    for s in slices:
        if s.get("type") != "state-view":
            for ev in s.get("events") or []:
                producer_chapter.setdefault(ev, s["_chapter"])
    chapters = list(dict.fromkeys(s["_chapter"] for s in slices))
    long_arrow = cfg.get("long_arrow_columns", LONG_ARROW_COLUMNS)
    if isinstance(long_arrow, bool) or not isinstance(long_arrow, int) or long_arrow < 0:
        warnings.append("long_arrow_columns: a whole number of columns (0 turns reference cards off)")
        long_arrow = LONG_ARROW_COLUMNS
    min_events = cfg.get("chapter_map_min_events", CHAPTER_MAP_MIN_EVENTS)
    if isinstance(min_events, bool) or not isinstance(min_events, int) or min_events < 1:
        warnings.append("chapter_map_min_events: a whole number of events, at least 1")
        min_events = CHAPTER_MAP_MIN_EVENTS
    reqs = load_requirements(cfg, base) if requirements is None else requirements
    tests = load_tests(model_path, cfg) if tests is None else tests
    by_id = {s["id"]: s for s in slices}
    test_view = None
    if tests is not None:
        import testcases
        try:
            test_view = testcases.view(testcases.parse(tests.decode("utf-8")), by_id, reqs)
        except ValueError as exc:       # a hand-edited file with a mistake must not hide the model
            warnings.append(f"{testcases.FILE_NAME} cannot be read: {exc}")
    return {
        "title": cfg.get("title") or model.get("model") or model_path.stem,
        "titles": {c: title_of(c) for c in chapters},
        "chapters": [layout(c, title_of, slices, producer_chapter, S, long_arrow) for c in chapters],
        "slices": by_id,
        "reqs": reqs,
        "tests": test_view,
        "requirementsRevision": requirements_revision(reqs, tests),
        "taskUrl": cfg.get("task_url"),
        "model": model_path.name,
        "modelRevision": hashlib.sha256(source).hexdigest(),
        "glossary": model.get("glossary") or {},
        "modelWarnings": warnings,
        "chapterMapMinEvents": min_events,
        # user journeys across slices (exchange review D14); unknown slice ids are left out
        # screens: mockups and images by screen name (review 2026-11-30 D8); proposed mockups for the preview
        "screensSection": model.get("screens") if isinstance(model.get("screens"), dict) else {},
        # attached diagrams (review 2026-12-03, diagrams D1)
        "diagramsSection": model.get("diagrams") if isinstance(model.get("diagrams"), dict) else {},
        "proposedScreens": {name: {"by": p["decision"], **entry} for p in proposals or []
                            for name, entry in ((p["change"].get("screens") or {}).items())
                            if isinstance(entry, dict)},
        "modelDir": str(model_path.parent),
        "storylines": [{"id": str(st.get("id") or st.get("title")), "title": str(st.get("title") or st.get("id")),
                        "slices": [sid for sid in st.get("slices") or [] if sid in {s["id"] for s in slices}]}
                       for st in model.get("storylines") or [] if isinstance(st, dict)],
    }


def preview_proposals(model_path, cfg, base, lang, model_data, review_file):
    """The model data with the review's open meeting proposals drawn in; unchanged when there are none."""
    if review_file is None or not review_file.exists():
        return model_data
    import meeting
    proposals = meeting.open_proposals(meeting.parse(review_file.read_text(encoding="utf-8")))
    if not proposals:
        return model_data
    try:
        return build_model_data(model_path, cfg, base, lang, proposals=proposals, requirements=model_data["reqs"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError):
        return model_data       # the model on disk does not load: keep showing the last good one


def slice_review_statuses(slice_ids, review):
    if not review:
        return {}
    checks = {item["id"]: item["checked"] for item in review.get("slice_checks") or []}
    return {sid: "reviewed" if checks.get(sid) else "pending" if sid in checks else "unreviewed" for sid in slice_ids}


def diagram_info(diagram_file):
    if diagram_file is None:
        return None
    return {"path": str(diagram_file), "uri": diagram_file.resolve().as_uri() if diagram_file.exists() else None,
            "exists": diagram_file.exists()}


def meeting_panel(model_data, review_file, root, lang, review=None, cfg=None):
    """The Meeting panel's view and the meeting state, for the first page and every patch: notes, the agent and voice
    status, and the meeting board (review 2026-12-16): proposals, changes, unanswered notes, questions, voice log."""
    import datetime

    import agent_runner
    import meeting
    import voice
    text = review_file.read_text(encoding="utf-8") if review_file.exists() else ""
    state = meeting.parse(text)
    places = card_places(model_data)
    view = meeting.discussion(state, datetime.date.today(), places)
    view["agent"] = None
    if root:
        view["agent"] = agent_runner.view(root, review_file, cfg)
        view["agent"]["elsewhere"] = agent_runner.running_elsewhere(root, review_file)
    view["voice"] = voice.panel(root, review_file, lang)
    board = meeting.board(state, places, card_places(model_data, proposed=True))
    board["notes"] = meeting.board_notes(view["notes"])
    review = review if review is not None else load_review(review_file, model_data["slices"])
    board["questions"] = list(reversed(review["open_questions"]))
    board["voice_log"] = list(reversed(voice.voice_log(text)))
    view["board"] = board
    return view, state


def card_places(model_data, proposed=False):
    """The cards a note can be about, with their chapter: ``{"slice": {id: chapter}, "screen": {name: chapter}}``.

    ``proposed`` adds the slices open proposals would add, drawn dashed on the timeline (meeting board, D1).
    """
    places = {"slice": {}, "screen": {}}
    for s in model_data["slices"].values():
        if s.get("_proposal", {}).get("kind") == "proposed" and not proposed:
            continue                       # a proposed slice is not in the model yet
        places["slice"][s["id"]] = s["_chapter"]
        if s.get("screen"):
            places["screen"].setdefault(s["screen"], s["_chapter"])
    for name in model_data.get("screensSection") or {}:
        places["screen"].setdefault(name, next(iter(places["slice"].values()), "model"))
    return places


def page_data(model_data, review, diagram, root=None, meeting_state=None):
    """Model data plus what the page shows next to it: review statuses per slice, the diagram, the screens (with
    rendered mockups), the meeting state for card discussions (review server only), the version."""
    import diagrams
    import screens
    return {**model_data, "reviewStatuses": slice_review_statuses(model_data["slices"], review), "diagram": diagram,
            "screenViews": screens.views(model_data, root), "diagramViews": diagrams.views(model_data, root),
            "meetingState": meeting_state, "version": __version__}


def offline_chapter_graph(data, root, lang):
    """The chapter graph for the offline page, drawn once when the page is generated (review 2026-12-17, graph in the
    offline page, D1); None without Graphviz, and the command says so in one line (Q1)."""
    import diagrams
    from em_browser_ui import chapter_graph_dot, graphviz_available
    if graphviz_available():
        shown = diagrams.render("graphviz", chapter_graph_dot(data, lang), root)
        if shown["svg"]:
            return shown["svg"]
        print(f"chapter graph: not drawn ({shown['error']}); the page shows its source", file=sys.stderr)
        return None
    print("chapter graph: not drawn (Graphviz dot not found); the page shows its source", file=sys.stderr)
    return None


def build(model_path, cfg, base, lang, review_path=None, diagram_path=None, review_editable=False, *, model_data=None,
          review_list=None):
    if model_data is None:
        model_data = build_model_data(model_path, cfg, base, lang)
    configured_review = review_path if review_path is not None else cfg.get("review")
    configured_diagram = diagram_path if diagram_path is not None else cfg.get("diagram")
    root = cfg.get("_root")
    review_file = confine(resolve_path(configured_review, base), root) if configured_review else None
    model_data = preview_proposals(model_path, cfg, base, lang, model_data, review_file)
    review = load_review(review_file, model_data["slices"]) if review_file else None
    if review is not None and review_list is not None:
        review["files"] = review_list      # the reviewer's list of review files (review 2026-12-02, D8)
    diagram = diagram_info(confine(resolve_path(configured_diagram, base), root)) if configured_diagram else None
    editable = review_editable and bool(review and review.get("exists"))
    meeting_view = meeting_state = None
    if editable:            # the meeting panel needs the review server: notes are posted to it
        meeting_view, meeting_state = meeting_panel(model_data, review_file, root, lang, review, cfg)
    data = page_data(model_data, review, diagram, root, meeting_state)
    if not editable and len(data["chapters"]) > 1:
        data["chapterGraphSvg"] = offline_chapter_graph(data, root, lang)
    page = render_page(data, review, lang=lang, editable=editable, meeting=meeting_view,
                       stream_url=(f"/api/review/stream?model_revision={data['modelRevision']}"
                                   f"&requirements_revision={data['requirementsRevision']}") if editable else "")
    return page, len(data["chapters"]), len(model_data["slices"])


def serve_review(argv):
    import server_control
    ap = argparse.ArgumentParser(prog="em-browser review", description="serve an interactive local Org review")
    ap.add_argument("model", nargs="?", help="path to event-model.yaml (default: event-model.yaml or "
                                             "model/event-model.yaml here or in a parent folder up to the git root)")
    ap.add_argument("--review", help="Org review file to edit (default: `review` in em-browser.yaml, else the newest "
                                     "unapproved review file next to the model, else the newest one)")
    ap.add_argument("--export-xlsx", nargs="?", const="", metavar="FILE",
                    help="export the saved review without starting the server (default: <review>.xlsx beside the Org file)")
    ap.add_argument("--diagram", help="diagram source or SVG path to show with the review")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--root", help=ROOT_HELP)
    ap.add_argument("--lang", choices=sorted(STRINGS), help="page language (default: `lang` in the config, else en)")
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    ap.add_argument("--port", type=int,
                    help=f"bind port (default: {DEFAULT_PORT}, or the next free one when it is in use)")
    ap.add_argument("--open", action="store_true", help="open the local reviewer in the default browser")
    ap.add_argument("--verbose", action="store_true", help="also log every request")
    ap.add_argument("--background", action="store_true",
                    help="detach; log to .em-browser/review-PORT.log in the project")
    ap.add_argument("--stop", action="store_true", help="stop the background server on --port")
    ap.add_argument("--status", action="store_true", help="list the background servers of the project")
    ap.add_argument("--agent", action="store_true",
                    help="also start the meeting agent (em-browser agent), and stop it with the server")
    a = ap.parse_args(argv)
    if a.export_xlsx is not None and (a.stop or a.status):
        ap.error("--export-xlsx cannot be used with --stop or --status")
    if a.stop or a.status:
        anchor = pathlib.Path(a.model).expanduser().resolve() if a.model else (
            find_model() or pathlib.Path.cwd() / "event-model.yaml")
        root = project_root(anchor, a.root)
        return server_control.stop(root, a.port or DEFAULT_PORT) if a.stop else server_control.status(root)
    model_path = model_or_default(a.model, ap)
    if not model_path.exists():
        sys.exit(f"model not found: {model_path}")
    try:
        cfg, base = load_config(model_path, a.config, a.root)
        lang = a.lang or cfg.get("lang") or "en"
        import agent_runner     # an agent the project does not allow is refused at start (allowed agents, D3)
        try:
            agent_runner.in_force(cfg)
        except agent_runner.AgentError as exc:
            sys.exit(f"error: {exc}")
        # CLI paths are relative to the current directory; em-browser.yaml paths to the model's directory.
        review_path = cli_or_config_path(a.review, cfg.get("review"), base)
        if review_path is None:     # the newest unapproved review file next to the model (review 2026-12-02, Q4)
            review_path = default_review(review_files(model_path.parent))
            if review_path is None:
                sys.exit("no review file next to the model; give --review or `review` in em-browser.yaml")
        review_path = confine(review_path, cfg["_root"])
        if a.export_xlsx is not None:
            from review_export import workbook_bytes

            output = confine(a.export_xlsx or review_path.with_suffix(".xlsx"), cfg["_root"])
            if output.suffix.lower() != ".xlsx" or output == review_path:
                ap.error("the workbook output must be a separate .xlsx file")
            review = load_review(review_path, ())
            if not review["exists"]:
                sys.exit(review["error"])
            output.write_bytes(workbook_bytes(review, lang))
            print(output)
            return 0
        diagram_path = cli_or_config_path(a.diagram, cfg.get("diagram"), base)
        diagram_path = confine(diagram_path, cfg["_root"]) if diagram_path else None
    except (OutsideProject, OSError, UnicodeError) as exc:
        sys.exit(str(exc))
    try:
        from review_server import ReviewServer, create_app
    except ImportError:
        sys.exit("review server needs Starlette and Uvicorn; install with `uv sync --extra server`")
    root = cfg["_root"]
    running = server_control.reusable(root, model_path, review_path) if a.port is None else None
    if running:             # the same model and review already served (review 2026-12-08, free port D3)
        print(f"em-browser review: {running['url']} is already running (pid {running['pid']})", flush=True)
        if a.open:
            server_control.open_browser(running["url"])
        return 0
    port, note = server_control.choose_port(root, a.host, a.port or DEFAULT_PORT, a.port is not None)
    if note:
        print(note, file=sys.stderr, flush=True)
    if a.background:        # the child is started on the chosen port, so its log and pid files carry that port
        child = [*argv, "--port", str(port)] if a.port is None else argv
        return server_control.start_background(["review", *child], root, a.host, port, review_path, model_path)
    a.port = port
    server_control.record_foreground(root, a.host, port, review_path, model_path)
    url = f"http://{a.host}:{a.port}/"
    agent_started = False
    if a.agent:
        import agent_runner
        try:
            record = agent_runner.start(model_path, review_path, cfg, root)
            agent_started = True
            print(f"agent started ({record['cli']}, pid {record['pid']}); log "
                  f"{server_control.rel(pathlib.Path(record['log']), root)}", flush=True)
        except agent_runner.AgentError as exc:
            print(f"warning: the agent was not started: {exc}", file=sys.stderr, flush=True)
    print(f"em-browser review: {url} (Ctrl+C stops)", flush=True)
    import agent_runner     # the version and the agent in force (review 2026-12-16, allowed agents, D4)
    print(f"em-browser {__version__} · {agent_runner.agent_line(cfg)}", flush=True)
    if a.verbose:           # which diagram formats render here (diagrams review D12)
        import diagrams
        print(diagrams.summary_line(), flush=True)
    if a.open:
        import threading

        threading.Timer(0.8, server_control.open_browser, args=(url,)).start()
    done = []

    def clean_up():
        """Once, at shutdown: a background server removes its pid file; an agent started with it stops (Q1)."""
        if done:
            return
        done.append(True)
        import os
        server_control.remove_record(root, a.port, os.getpid())
        if agent_started:
            import agent_runner
            try:
                agent_runner.stop(root, review_path)
            except agent_runner.AgentError:
                pass

    try:
        app = create_app(model_path, cfg, base, lang, review_path, diagram_path)
        ReviewServer(app, host=a.host, port=a.port, verbose=a.verbose, on_exit=clean_up).run()
    except (ValueError, yaml.YAMLError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        pass
    finally:
        clean_up()
    return 0


REVIEW_DATE = re.compile(r"^#\+date:\s*(\d{4}-\d{2}-\d{2})", re.IGNORECASE | re.MULTILINE)
# a review file: a top-level ``* Decisions…`` heading, or decision headings at any level (as the review editor reads them)
REVIEW_MARK = re.compile(r"^(?:\*\s+Decisions\b|\*+\s+(?:TODO|COMMENTED|ACCEPTED|REJECTED)\s+\S)", re.MULTILINE)


def default_review(files: list[dict]):
    """The review file opened (or checked) when none is given: the newest unapproved one, else the newest; None when
    there is none. `em-browser review` and `em-browser check` choose the same (review 2026-12-17, D1)."""
    return next((f for f in files if not f["approved"]), files[0])["path"] if files else None


def review_files(folder) -> list[dict]:
    """The review files in a folder: Org files with a top-level ``* Decisions…`` heading (any trailing words) or at least
    one decision heading (``** TODO D1 …`` under any heading), newest first (their ``#+date:``, then the file time),
    each with whether it carries an ``Approved`` line. Review 2026-12-02 (decision pop-up), round 2."""
    found = []
    for path in sorted(pathlib.Path(folder).glob("*.org")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not REVIEW_MARK.search(text):
            continue
        date = REVIEW_DATE.search(text)
        found.append({"path": path.resolve(), "file": path.name, "date": date.group(1) if date else "",
                      "mtime": path.stat().st_mtime, "approved": bool(APPROVED.search(text))})
    return sorted(found, key=lambda f: (f["date"], f["mtime"]), reverse=True)


def not_ready(review: dict) -> str | None:
    """Why a review cannot be approved yet, or None when it is READY (review 2026-11-30 D12)."""
    if review["status"] == "READY":
        return None
    still = review.get("still_open") or []
    return "not READY: " + (f"{', '.join(still[:5])}{' …' if len(still) > 5 else ''} "
                            f"{'is' if len(still) == 1 else 'are'} still open" if still
                            else f"the review is {review['status']}")


def check(argv):
    """`em-browser check`: validate the model and report the review gate, for agents and CI.

    Exit codes: 0 the model loads and (with a review) the gate is READY and approved; 1 the review still needs work or
    approval; 2 the gate is BLOCKED, or the model or review cannot be loaded.
    """
    ap = argparse.ArgumentParser(prog="em-browser check", description=check.__doc__.split("\n\n")[0])
    ap.add_argument("model", nargs="?", help="path to event-model.yaml (default: found as for `em-browser review`)")
    ap.add_argument("--review", help="Org review file (or `review` in em-browser.yaml)")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--root", help=ROOT_HELP)
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    a = ap.parse_args(argv)
    model_path = model_or_default(a.model, ap)
    result = {"model": str(model_path), "ok": False}
    try:
        if not model_path.exists():
            raise ValueError(f"model not found: {model_path}")
        cfg, base = load_config(model_path, a.config, a.root)
        data = build_model_data(model_path, cfg, base, "en")
    except OutsideProject as exc:
        result["error"] = str(exc)
        return _report(result, a.json, 2)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
        result["error"] = f"model cannot be loaded: {exc}"
        return _report(result, a.json, 2)
    result.update(chapters=len(data["chapters"]), slices=len(data["slices"]),
                  # slices for later: agents do not implement them (review 2026-12-02, D3); the exit code is unchanged
                  later=[f"{sid} ({s['_later']})" for sid, s in data["slices"].items() if s.get("_later")],
                  model_warnings=data["modelWarnings"])
    review_path = cli_or_config_path(a.review, cfg.get("review"), base)
    files = review_files(model_path.parent)
    if review_path is None:         # the review `em-browser review` would open (review 2026-12-17, D1, D3)
        review_path = default_review(files)
    if review_path is None:
        result.update(ok=True, review=None, note="no review file next to the model: only the model was checked")
        return _report(result, a.json, 0)
    try:
        review_path = confine(review_path, cfg["_root"])
        review = load_review(review_path, data["slices"])
    except OutsideProject as exc:
        result["error"] = str(exc)
        return _report(result, a.json, 2)
    summary = review["summary"]
    result.update(review=str(review_path), status=review["status"], approved=review["approved"], summary=summary,
                  warnings=review["warnings"], superseded=review.get("superseded", []),
                  final_rejections=review["final_rejections"],
                  blockers=[{k: b[k] for k in ("cause", "item", "text", "way_out")} for b in review["blockers"]],
                  open={"decisions": [d["id"] for d in review["decisions"] if d["state"] in ("TODO", "COMMENTED")],
                        "slices": [s["id"] for s in review["slice_checks"] if not s["checked"]],
                        "questions": [q["number"] for q in review["open_questions"] if not q["decided"]]},
                  # other unapproved review files are named, the exit code stays this review's (review 2026-12-17, D2)
                  also_open=[f["file"] for f in files if not f["approved"] and f["path"] != review_path.resolve()])
    if not review["exists"] or review["status"] == "BLOCKED":
        return _report(result, a.json, 2)
    result["ok"] = review["status"] == "READY" and review["approved"]
    if review["status"] == "READY" and not review["approved"]:
        result["warnings"] = [*result["warnings"], "The review is complete but has no `Approved YYYY-MM-DD` line."]
    return _report(result, a.json, 0 if result["ok"] else 1)


def _report(result, as_json, code):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if "error" in result:
            print(result["error"], file=sys.stderr)
        else:
            print(f"model: {result['model']}: {result['chapters']} chapters, {result['slices']} slices")
            if result.get("later"):
                print(f"for later, do not implement: {', '.join(result['later'])}")
            for warning in result.get("model_warnings") or []:
                print(f"warning: {warning}")
            if result.get("note"):
                print(result["note"])
        if "status" in result:
            s = result["summary"]
            print(f"review: {result['review']}: {result['status']}"
                  f"{', approved' if result['approved'] else ', not approved'}")
            print(f"  decisions: {s['accepted']} accepted, {s['commented']} commented, {s['todo']} TODO, "
                  f"{s['rejected']} rejected; slices: {s['checked']}/{s['slices']} checked; "
                  f"questions: {s['decided_questions']}/{s['questions']} decided")
            for b in result["blockers"]:
                print(f"  blocked: {b['text']}")
                print(f"    way out: {b['way_out']}")
            if result.get("superseded"):
                print(f"  superseded: {', '.join(result['superseded'])}")
            if result.get("final_rejections"):
                print(f"  rejected as final: {', '.join(result['final_rejections'])}; the model must not contain it")
            for kind, ids in result["open"].items():
                if ids:
                    print(f"  open {kind}: {', '.join(ids)}")
            for warning in result["warnings"]:
                print(f"  warning: {warning}")
            for name in result.get("also_open") or []:
                print(f"  also open: {name} (not checked here)")
    return code


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "review":
        sys.exit(serve_review(argv[1:]))
    if argv and argv[0] == "check":
        sys.exit(check(argv[1:]))
    if argv and argv[0] == "agent":
        import agent_runner
        sys.exit(agent_runner.cli(argv[1:]))
    if argv and argv[0] in ("export", "import"):
        import eventmodelers
        sys.exit(eventmodelers.cli(argv))
    if argv and argv[0] == "heard":
        import voice
        sys.exit(voice.cli(argv))
    if argv and argv[0] == "tools":
        import diagrams
        sys.exit(diagrams.cli(argv))
    if argv and argv[0] == "voice":
        import voice
        sys.exit(voice.voice_cli(argv))
    if argv and argv[0] == "skill":
        import voice
        sys.exit(voice.skill_cli(argv))
    if argv and argv[0] == "tests":
        import testcases
        sys.exit(testcases.cli(argv[1:]))
    if argv and argv[0] in ("inbox", "propose", "revise", "ack", "ask", "flag", "summarise"):
        import meeting
        sys.exit(meeting.cli(argv))
    ap = argparse.ArgumentParser(prog="em-browser", description=__doc__.split("\n\n")[0], epilog=COMMANDS_HELP,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", nargs="?", help="path to event-model.yaml (default: event-model.yaml or "
                                             "model/event-model.yaml here or in a parent folder up to the git root)")
    ap.add_argument("-o", "--output", help="HTML file to write (default: <model>.html next to the model, or `output` in the config)")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--root", help=ROOT_HELP)
    ap.add_argument("--lang", choices=sorted(STRINGS), help="page language (default: `lang` in the config, else en)")
    ap.add_argument("--review", help="Org review file to show in the review gate panel")
    ap.add_argument("--diagram", help="diagram source or SVG path to show with the review")
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    ap.add_argument("--version", action="version", version=f"em-browser {__version__}")
    a = ap.parse_args(argv)
    model_path = model_or_default(a.model, ap)
    if not model_path.exists():
        sys.exit(f"model not found: {model_path}")
    try:
        cfg, base = load_config(model_path, a.config, a.root)
        lang = a.lang or cfg.get("lang") or "en"
        page, n_ch, n_sl = build(model_path, cfg, base, lang, cli_or_config_path(a.review, None, base),
                                 cli_or_config_path(a.diagram, None, base))
        out = confine(pathlib.Path(a.output).expanduser() if a.output else (
            base / cfg["output"] if cfg.get("output") else model_path.with_suffix(".html")), cfg["_root"])
    except (ValueError, yaml.YAMLError) as exc:
        sys.exit(str(exc))
    out.write_text(page)
    print(f"{out}: {n_ch} chapters, {n_sl} slices")
    if a.open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
