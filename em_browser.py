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
import argparse, csv, json, pathlib, re, sys, webbrowser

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


def build(model_path, cfg, base, lang):
    text = model_path.read_text()
    model = yaml.load(text, Loader) or {}
    slices = model.get("slices") or []
    if not slices:
        sys.exit(f"{model_path}: no slices")
    S = STRINGS[lang]
    line_of = {m.group(1): text[:m.start()].count("\n") + 1
               for m in re.finditer(r"^\s*- id:\s*['\"]?([^\s'\"#]+)", text, re.M)}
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
    data = {
        "title": cfg.get("title") or model.get("model") or model_path.stem,
        "lang": lang,
        "titles": {c: title_of(c) for c in chapters},
        "chapters": [layout(c, title_of, slices, producer_chapter, S) for c in chapters],
        "slices": {s["id"]: s for s in slices},
        "reqs": {c: reqs[c] for s in slices for c in s["_req"] if c in reqs},
        "taskUrl": cfg.get("task_url"),
        "model": model_path.name,
        "glossary": model.get("glossary") or {},
        "version": __version__,
    }
    template = (HERE / "template.html").read_text()
    blob = json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/")
    return template.replace("/*DATA*/null", blob), len(chapters), len(slices)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="em-browser", description=__doc__.split("\n\n")[0])
    ap.add_argument("model", nargs="?", default="model/event-model.yaml", help="path to event-model.yaml")
    ap.add_argument("-o", "--output", help="HTML file to write (default: <model>.html next to the model, or `output` in the config)")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--lang", choices=sorted(STRINGS), help="page language (default: `lang` in the config, else en)")
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    ap.add_argument("--version", action="version", version=f"em-browser {__version__}")
    a = ap.parse_args(argv)
    model_path = pathlib.Path(a.model).expanduser().resolve()
    if not model_path.exists():
        sys.exit(f"model not found: {model_path}")
    cfg, base = load_config(model_path, a.config)
    lang = a.lang or cfg.get("lang") or "en"
    page, n_ch, n_sl = build(model_path, cfg, base, lang)
    out = pathlib.Path(a.output).expanduser() if a.output else (
        base / cfg["output"] if cfg.get("output") else model_path.with_suffix(".html"))
    out.write_text(page)
    print(f"{out}: {n_ch} chapters, {n_sl} slices")
    if a.open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
