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

try:
    import yaml
except ImportError:
    sys.exit("em-browser needs PyYAML (Arch: pacman -S python-yaml; elsewhere: pip install pyyaml)")

__version__ = "0.1.0"


class Loader(yaml.SafeLoader):
    """YAML 1.2 booleans: only true/false. Plain YAML 1.1 reads keys such as `on:` or `no:` as booleans."""


Loader.yaml_implicit_resolvers = {k: [(tag, rx) for tag, rx in v if tag != "tag:yaml.org,2002:bool"]
                                  for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()}
Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
                             list("tTfF"))
HERE = pathlib.Path(__file__).resolve().parent
COL, CW, CH, GAP = 230, 190, 92, 14            # column pitch, card width and height, gap
LEFT, TOP = 150, 20                            # lane-label column, top margin

STRINGS = {   # labels used by the generator; the page's own labels are in template.html
    "en": {"lanes": ["Screens", "Commands / automations", "Read models", "Events"],
           "state-change": "command", "automation": "automation", "translation": "external",
           "read-model": "read model", "event": "event", "from": "from {chapter}", "later": "event (later in chapter)",
           "default-chapter": "Model"},
    "uk": {"lanes": ["Екрани", "Команди / автоматизації", "Моделі читання", "Події"],
           "state-change": "команда", "automation": "автоматизація", "translation": "зовнішнє",
           "read-model": "модель читання", "event": "подія", "from": "з розділу {chapter}",
           "later": "подія (пізніше в розділі)", "default-chapter": "Модель"},
}


def load_config(model_path, config_path):
    path = pathlib.Path(config_path) if config_path else model_path.parent / "em-browser.yaml"
    if not path.exists():
        if config_path:
            sys.exit(f"config not found: {path}")
        return {}, model_path.parent
    return yaml.load(path.read_text(), Loader) or {}, path.parent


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


def load_requirements(cfg, base):
    """Requirement registers: CSV files with a code column and a text column (names configurable)."""
    cols = {"code": "code", "text": "text", **(cfg.get("requirement_columns") or {})}
    reqs = {}
    for p in cfg.get("requirements") or []:
        path = (base / p).expanduser()
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                if r.get(cols["code"]):
                    reqs[r[cols["code"]]] = {"text": r.get(cols["text"], "")}
    return reqs


def resolve_path(value, base):
    """Resolve a config/CLI path without requiring the target to exist."""
    path = pathlib.Path(value).expanduser()
    return path if path.is_absolute() else base / path


def load_review(review_path, model_slice_ids):
    """Parse the small Org review convention used by Event Modeling reviews.

    This intentionally is not an Org-mode parser. It understands TODO-state
    headings, slice checklist entries, numbered open questions, and model
    references; unsupported Org markup remains readable as plain text.
    """
    result = {
        "path": str(review_path), "uri": review_path.resolve().as_uri() if review_path.exists() else None,
        "exists": review_path.exists(), "decisions": [], "slice_checks": [],
        "open_questions": [], "references": [], "warnings": [], "approved": False,
    }
    if not review_path.exists():
        result["status"] = "BLOCKED"
        result["error"] = f"Review file not found: {review_path}"
        result["warnings"].append(result["error"])
        result["summary"] = {"decisions": 0, "accepted": 0, "commented": 0, "todo": 0, "rejected": 0,
                              "slices": 0, "checked": 0, "questions": 0, "decided_questions": 0}
        return result

    text = review_path.read_text()
    lines = text.splitlines()
    heading = re.compile(r"^\*+\s+(TODO|COMMENTED|ACCEPTED|REJECTED)\s+(\S+)\s+(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
    decision_matches = list(heading.finditer(text))
    all_headings = list(re.finditer(r"^\*+\s+.*$", text, re.MULTILINE))
    for i, match in enumerate(decision_matches):
        end = next((heading_match.start() for heading_match in all_headings if heading_match.start() > match.start()), len(text))
        body = text[match.end():end]
        body = body.strip()
        result["decisions"].append({"id": match.group(2), "state": match.group(1).upper(), "title": match.group(3),
                                    "body": body})

    checklist = re.compile(r"^\s*-\s+\[([ Xx])\]\s+=([^=]+)=\s*(?:—|-)?\s*(.*)$")
    current = None
    for line in lines:
        match = checklist.match(line)
        if match:
            current = {"id": match.group(2).strip(), "checked": match.group(1).upper() == "X", "text": match.group(3).strip()}
            result["slice_checks"].append(current)
        elif current and line.strip() and line.startswith((" ", "\t")):
            current["text"] = f"{current['text']} {line.strip()}".strip()
        elif not line.strip():
            current = None

    question_heading = re.compile(r"^\*+\s+Open questions\b", re.IGNORECASE)
    in_questions = False
    question = None
    question_item = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
    for line in lines:
        if question_heading.match(line):
            in_questions = True
            question = None
            continue
        if in_questions and re.match(r"^\*+\s+", line):
            in_questions = False
            question = None
            continue
        if not in_questions:
            continue
        match = question_item.match(line)
        if match:
            question = {"number": match.group(1), "text": match.group(2).strip()}
            result["open_questions"].append(question)
        elif question and line.strip():
            question["text"] = f"{question['text']} {line.strip()}".strip()

    result["approved"] = bool(re.search(r"^\s*Approved(?:\s+\d{4}-\d{2}-\d{2})?\s*$", text, re.IGNORECASE | re.MULTILINE))
    result["sha256"] = hashlib.sha256(review_path.read_bytes()).hexdigest()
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
    if unknown_checks:
        result["warnings"].append("Checklist slice IDs are missing from the model: " + ", ".join(unknown_checks))
    if unknown_refs:
        result["warnings"].append("Referenced slice IDs are missing from the model: " + ", ".join(unknown_refs))

    counts = {state.lower(): sum(d["state"] == state for d in result["decisions"])
              for state in ("ACCEPTED", "COMMENTED", "TODO", "REJECTED")}
    checked = sum(item["checked"] for item in result["slice_checks"] if item["known"])
    undecided_questions = [q for q in result["open_questions"] if "DECIDED" not in q["text"].upper()]
    result["summary"] = {"decisions": len(result["decisions"]), "accepted": counts["accepted"],
                          "commented": counts["commented"], "todo": counts["todo"], "rejected": counts["rejected"],
                          "slices": len(result["slice_checks"]), "checked": checked,
                          "questions": len(result["open_questions"]),
                          "decided_questions": len(result["open_questions"]) - len(undecided_questions)}
    if counts["rejected"] or unknown_checks or unknown_refs:
        result["status"] = "BLOCKED"
    elif counts["todo"] or counts["commented"] or any(not item["checked"] for item in result["slice_checks"]) or undecided_questions:
        result["status"] = "NEEDS REVIEW"
    else:
        result["status"] = "READY"
    if counts["rejected"]:
        result["warnings"].append(f"{counts['rejected']} decision(s) are rejected.")
    if counts["todo"] or counts["commented"]:
        result["warnings"].append(f"{counts['todo'] + counts['commented']} decision(s) still need review.")
    unchecked = sum(not item["checked"] for item in result["slice_checks"])
    if unchecked:
        result["warnings"].append(f"{unchecked} slice checklist item(s) are unchecked.")
    if undecided_questions:
        result["warnings"].append(f"{len(undecided_questions)} open question(s) are not marked DECIDED.")
    return result


def layout(chapter, title_of, slices, producer_chapter, S):
    cs = [s for s in slices if s["_chapter"] == chapter]

    # cards in the events lane per column, counted the way they are drawn below: a state-view gets a dashed card for
    # every event not produced earlier in this chapter (another chapter, or later in this one)
    seen, counts = set(), []
    for s in cs:
        evs = s.get("events") or []
        if s.get("type") == "state-view":
            counts.append(sum(1 for e in evs if e not in seen))
        else:
            counts.append(len(evs))
            seen.update(evs)
    max_ev = max([1, *counts])
    lane_h = [CH + 2 * GAP, CH + 2 * GAP, CH + 2 * GAP, max_ev * (CH + GAP) + GAP]
    lane_y = [TOP]
    for h in lane_h[:-1]:
        lane_y.append(lane_y[-1] + h + 8)
    nodes, edges, produced = [], [], {}

    def node(nid, kind, x, y, label, sub, sl, ref=None, ghost=False):
        nodes.append({"id": nid, "kind": kind, "x": x, "y": y, "w": CW, "h": CH, "label": str(label), "sub": sub,
                      "slice": sl, "ref": ref or str(label), "ghost": ghost})

    for i, s in enumerate(cs):
        cx, sid, kind = LEFT + i * COL, s["id"], s.get("type", "state-change")
        if s.get("screen"):
            node(f"sc-{sid}", "screen", cx, lane_y[0] + GAP, s["screen"], ", ".join(s.get("channels") or []), sid)
        if s.get("command"):
            k = kind if kind in ("automation", "translation") else "state-change"
            node(f"cmd-{sid}", k, cx, lane_y[1] + GAP, s["command"], S[k], sid)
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
        else:
            j = 0
            for ev in s.get("events") or []:
                if ev in produced:
                    edges.append({"a": produced[ev], "b": f"rm-{sid}", "rel": "feed", "slice": sid, "event": ev})
                else:      # produced in another chapter (or later in this one): a dashed reference card
                    src = producer_chapter.get(ev)
                    sub = S["from"].format(chapter=title_of(src)) if src and src != chapter else S["later"]
                    eid = f"ext-{sid}-{j}"
                    node(eid, "event", cx, lane_y[3] + GAP + j * (CH + GAP), ev, sub, sid, ev, ghost=True)
                    edges.append({"a": eid, "b": f"rm-{sid}", "rel": "feed", "slice": sid, "event": ev})
                    j += 1
    lanes = [{"name": n, "y": y, "h": h} for n, y, h in zip(S["lanes"], lane_y, lane_h)]
    return {"id": chapter, "title": title_of(chapter), "slices": [s["id"] for s in cs], "nodes": nodes,
            "edges": edges, "lanes": lanes, "width": LEFT + len(cs) * COL + 20, "height": lane_y[-1] + lane_h[-1] + 20}


def build_model_data(model_path, cfg, base, lang, *, source=None):
    if source is None:
        source = model_path.read_bytes()
    text = source.decode()
    model = yaml.load(text, Loader) or {}
    slices = model.get("slices") or []
    if not slices:
        raise ValueError(f"{model_path}: no slices")
    S = STRINGS[lang]
    line_of = {m.group(1): text[:m.start()].count("\n") + 1
               for m in re.finditer(r"^\s*- id:\s*['\"]?([^\s'\"#]+)", text, re.MULTILINE)}
    task_fmt = cfg.get("task_id")
    for n, s in enumerate(slices, 1):
        s["_chapter"] = str(s.get("chapter") or "model")
        s["_line"] = line_of.get(s["id"])
        s["_task"] = s.get("task") or (task_fmt.format(n=n) if task_fmt else None)
        s["_req"] = s.get("req") or s.get("requirements") or []
    titles = chapter_titles(model, cfg)
    title_of = lambda c: titles.get(c) or (S["default-chapter"] if c == "model" else c)
    producer_chapter = {}
    for s in slices:
        if s.get("type") != "state-view":
            for ev in s.get("events") or []:
                producer_chapter.setdefault(ev, s["_chapter"])
    chapters = list(dict.fromkeys(s["_chapter"] for s in slices))
    reqs = load_requirements(cfg, base)
    return {
        "title": cfg.get("title") or model.get("model") or model_path.stem,
        "titles": {c: title_of(c) for c in chapters},
        "chapters": [layout(c, title_of, slices, producer_chapter, S) for c in chapters],
        "slices": {s["id"]: s for s in slices},
        "reqs": {c: reqs[c] for s in slices for c in s["_req"] if c in reqs},
        "taskUrl": cfg.get("task_url"),
        "model": model_path.name,
        "modelRevision": hashlib.sha256(source).hexdigest(),
        "glossary": model.get("glossary") or {},
    }


def slice_review_statuses(slice_ids, review):
    if not review:
        return {}
    checks = {item["id"]: item["checked"] for item in review.get("slice_checks") or []}
    return {sid: "reviewed" if checks.get(sid) else "pending" if sid in checks else "unreviewed" for sid in slice_ids}


def build(model_path, cfg, base, lang, review_path=None, diagram_path=None, review_editable=False, review_endpoint=None,
          *, model_data=None):
    if model_data is None:
        model_data = build_model_data(model_path, cfg, base, lang)
    configured_review = review_path if review_path is not None else cfg.get("review")
    configured_diagram = diagram_path if diagram_path is not None else cfg.get("diagram")
    slice_ids = model_data["slices"]
    review = load_review(resolve_path(configured_review, base), slice_ids) if configured_review else None
    review_statuses = slice_review_statuses(slice_ids, review)
    diagram = None
    if configured_diagram:
        diagram_file = resolve_path(configured_diagram, base)
        diagram = {"path": str(diagram_file), "uri": diagram_file.resolve().as_uri() if diagram_file.exists() else None,
                   "exists": diagram_file.exists()}
    data = {
        **model_data,
        "lang": lang,
        "review": review,
        "reviewStatuses": review_statuses,
        "diagram": diagram,
        "reviewEditable": review_editable and bool(review and review.get("exists")),
        "reviewEndpoint": review_endpoint,
        "version": __version__,
    }
    template = (HERE / "template.html").read_text()
    blob = json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/")
    datastar = '<script type="module" src="https://cdn.jsdelivr.net/gh/starfederation/datastar@v1.0.5/bundles/datastar.js"></script>' if review_editable else ""
    review_signals = json.dumps(review_statuses, ensure_ascii=False).replace("</", "<\\/") if review_editable else "{}"
    review_stream = ""
    if data["reviewEditable"]:
        revision = data["modelRevision"]
        review_stream = f'data-init="@get(\'/api/review/stream?model_revision={revision}\')"'
    page = (template.replace("/*DATA*/null", blob).replace("/*DATASTAR*/", datastar)
            .replace("/*REVIEW_SIGNALS*/", review_signals).replace("/*REVIEW_STREAM*/", review_stream))
    return page, len(data["chapters"]), len(slice_ids)


def serve_review(argv):
    ap = argparse.ArgumentParser(prog="em-browser review", description="serve an interactive local Org review")
    ap.add_argument("model", help="path to event-model.yaml")
    ap.add_argument("--review", help="Org review file to edit (or `review` in em-browser.yaml)")
    ap.add_argument("--diagram", help="diagram source or SVG path to show with the review")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--lang", choices=sorted(STRINGS), help="page language (default: `lang` in the config, else en)")
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8765, help="bind port (default: 8765)")
    ap.add_argument("--open", action="store_true", help="open the local reviewer in the default browser")
    a = ap.parse_args(argv)
    model_path = pathlib.Path(a.model).expanduser().resolve()
    if not model_path.exists():
        sys.exit(f"model not found: {model_path}")
    cfg, base = load_config(model_path, a.config)
    lang = a.lang or cfg.get("lang") or "en"
    review_value = a.review or cfg.get("review")
    if not review_value:
        sys.exit("review server needs --review or `review` in em-browser.yaml")
    review_path = resolve_path(review_value, base)
    diagram_value = a.diagram or cfg.get("diagram")
    diagram_path = resolve_path(diagram_value, base) if diagram_value else None
    try:
        from review_server import ReviewServer, create_app
    except ImportError:
        sys.exit("review server needs Starlette and Uvicorn; install with `uv sync --extra server`")
    url = f"http://{a.host}:{a.port}/"
    if a.open:
        import threading

        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    try:
        app = create_app(model_path, cfg, base, lang, review_path, diagram_path)
        ReviewServer(app, host=a.host, port=a.port).run()
    except (ValueError, yaml.YAMLError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "review":
        return serve_review(argv[1:])
    ap = argparse.ArgumentParser(prog="em-browser", description=__doc__.split("\n\n")[0])
    ap.add_argument("model", nargs="?", default="model/event-model.yaml", help="path to event-model.yaml")
    ap.add_argument("-o", "--output", help="HTML file to write (default: <model>.html next to the model, or `output` in the config)")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--lang", choices=sorted(STRINGS), help="page language (default: `lang` in the config, else en)")
    ap.add_argument("--review", help="Org review file to show in the review gate panel")
    ap.add_argument("--diagram", help="diagram source or SVG path to show with the review")
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    ap.add_argument("--version", action="version", version=f"em-browser {__version__}")
    a = ap.parse_args(argv)
    model_path = pathlib.Path(a.model).expanduser().resolve()
    if not model_path.exists():
        sys.exit(f"model not found: {model_path}")
    cfg, base = load_config(model_path, a.config)
    lang = a.lang or cfg.get("lang") or "en"
    try:
        page, n_ch, n_sl = build(model_path, cfg, base, lang, a.review, a.diagram)
    except (ValueError, yaml.YAMLError) as exc:
        sys.exit(str(exc))
    out = pathlib.Path(a.output).expanduser() if a.output else (
        base / cfg["output"] if cfg.get("output") else model_path.with_suffix(".html"))
    out.write_text(page)
    print(f"{out}: {n_ch} chapters, {n_sl} slices")
    if a.open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
