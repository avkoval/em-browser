"""Exchange with Event Modelers JSON (Martin Dilger's EM-Studio, app.eventmodelers.ai, the build kits).

Model: examples/em-browser/event-model.yaml, chapter ``exchange``; review 2026-11-29 (eventmodelers-exchange).

Export is strict: the file validates against the published schema (github.com/dilgerma/event-modeling-spec), unless
``--with-chapters`` adds the tool's own non-schema ``chapter`` key. Import is lenient: the tool's real exports carry
keys the schema does not allow, and ``sliceType: UNDEFINED``. Our names travel in element tags (``em:loan/started``,
``chapter:lending``, ``channel:web``, ``req:R-04``) next to human titles, so our own exports come back unchanged.
An imported file is untrusted data: it is only mapped, never executed or fetched.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
import uuid
from pathlib import Path

NAMESPACE = uuid.UUID("5d1b7c39-6c1e-4f38-9a52-0d3c3e8f0a11")   # UUID v5 namespace for stable element ids
MAX_BYTES, MAX_SLICES = 10 * 1024 * 1024, 2000
SLICE_TYPES = {"STATE_CHANGE": "state-change", "STATE_VIEW": "state-view", "AUTOMATION": "automation",
               "TRANSLATION": "translation"}
LATER_PREFIX = "For later: "    # how a slice for later's reason travels in the element description
SCHEMA_SLICE_KEYS = {"id", "status", "index", "title", "context", "sliceType", "assignee", "ticketNumber", "commands",
                     "events", "readmodels", "screens", "screenImages", "processors", "tables", "specifications",
                     "storylines", "actors", "aggregates"}
SCHEMA_ELEMENT_KEYS = {"groupId", "id", "tags", "domain", "modelContext", "context", "slice", "title", "fields", "type",
                       "description", "aggregate", "aggregateDependencies", "dependencies", "apiEndpoint", "service",
                       "createsAggregate", "triggers", "sketched", "prototype", "listElement", "linkedId",
                       "elementCopy"}
UUID_TEXT = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)


class ImportError_(ValueError):
    """A refused import; ``category`` is the model's then_error (invalid, conflict)."""

    def __init__(self, category: str, message: str):
        super().__init__(f"{category}: {message}")
        self.category = category


def _id(*parts) -> str:
    return str(uuid.uuid5(NAMESPACE, "|".join(map(str, parts))))


def humanize(name: str) -> str:
    """``loan/started`` → ``Loan Started``; ``borrow-copy`` → ``Borrow Copy``."""
    return " ".join(w[:1].upper() + w[1:] for w in re.split(r"[/\-_\s]+", str(name)) if w)


def kebab(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(title).lower()).strip("-") or "unnamed"


def _flow(value) -> str:
    import meeting
    return meeting._dump_entry(value)


def infer_type(value) -> tuple[str, str]:
    """The schema field type of a scenario value, and the value as the field's example text."""
    if isinstance(value, bool):
        return "Boolean", "true" if value else "false"
    if isinstance(value, int):
        return "Int", str(value)
    if isinstance(value, float):
        return "Double", repr(value)
    if isinstance(value, datetime.datetime):
        return "DateTime", value.isoformat()
    if isinstance(value, datetime.date):
        return "Date", value.isoformat()
    if isinstance(value, str):
        return ("UUID" if UUID_TEXT.match(value) else "String"), value
    return "Custom", _flow(value)


def _field(name, value) -> dict:
    kind, example = infer_type(value)
    field = {"name": str(name), "type": kind, "example": example}
    if isinstance(value, list):
        field["cardinality"] = "List"
    return field


def _fields(message) -> list[dict]:
    if not isinstance(message, dict):
        return [_field("value", message)]
    return [_field(k, v) for k, v in message.items() if k != "type"]


# --- export ---------------------------------------------------------------------------------------------------------

def export_model(model_path: Path, cfg: dict, base: Path, *, with_chapters: bool = False) -> tuple[dict, dict]:
    """The model as Event Modelers JSON, and what the export carried (counts, what has no place in the schema)."""
    import em_browser
    data = em_browser.build_model_data(model_path, cfg, base, "en")
    import yaml
    raw = yaml.load(model_path.read_text(encoding="utf-8"), em_browser.Loader) or {}
    slices = [s for s in data["slices"].values()]
    context = data["title"]
    titles = data["titles"]

    # message fields, from every scenario that mentions the message
    fields_of: dict[str, dict[str, dict]] = {}

    def collect(message):
        if isinstance(message, dict) and message.get("type"):
            known = fields_of.setdefault(str(message["type"]), {})
            for field in _fields(message):
                known.setdefault(field["name"], field)
    for s in slices:
        for sc in s.get("gwt") or []:
            for m in (sc.get("given") or []) + [sc.get("when")] + (sc.get("then") if isinstance(sc.get("then"), list)
                                                                   else []):
                collect(m)
        for sc in s.get("gt") or []:
            for m in sc.get("given") or []:
                collect(m)
            if isinstance(sc.get("then"), dict) and s.get("read_model"):
                collect({"type": s["read_model"], **sc["then"]})

    producer = {}
    for s in slices:
        if s.get("type") != "state-view":
            for ev in s.get("events") or []:
                producer.setdefault(ev, _id(s["id"], "event", ev))

    storylines = {sid: [] for sid in data["slices"]}
    for story in raw.get("storylines") or []:
        if isinstance(story, dict):
            for sid in story.get("slices") or []:
                if sid in storylines:
                    storylines[sid].append(story)

    out, specs = [], 0
    for index, s in enumerate(slices):
        sid, kind = s["id"], s.get("type", "state-change")
        chapter_tag = [f"chapter:{s['_chapter']}"] if s.get("chapter") else []
        req_tags = [f"req:{code}" for code in s.get("_req") or []]

        def element(kind_, type_, name, title=None, tags=(), **extra):
            return {"id": _id(sid, kind_, name), "title": title or humanize(name), "type": type_,
                    "tags": [f"em:{name}", *tags, *chapter_tag], "fields": list((fields_of.get(name) or {}).values()),
                    "dependencies": [], **extra}

        screen = element("screen", "SCREEN", s["screen"],
                         tags=[f"channel:{c}" for c in s.get("channels") or []]) if s.get("screen") else None
        command = None
        if s.get("command"):
            extra = {"apiEndpoint": str(s["route"])} if s.get("route") else {}
            if kind == "translation":
                extra["context"] = "EXTERNAL"
            command = element("command", "COMMAND", s["command"], tags=req_tags, **extra)
        events = ([element("event", "EVENT", ev) for ev in s.get("events") or []] if kind != "state-view" else [])
        readmodel = (element("readmodel", "READMODEL", s["read_model"], tags=[] if command else req_tags)
                     if s.get("read_model") else None)
        processor = None
        if kind == "automation":
            processor = {"id": _id(sid, "processor"), "title": str(s.get("processor") or "automation"),
                         "type": "AUTOMATION", "tags": list(chapter_tag), "fields": [], "dependencies": []}

        def link(a, b):
            a["dependencies"].append({"id": b["id"], "type": "OUTBOUND", "title": b["title"], "elementType": b["type"]})
            b["dependencies"].append({"id": a["id"], "type": "INBOUND", "title": a["title"], "elementType": a["type"]})
        if screen and command:
            link(screen, command)
        for ev in events:
            if command:
                link(command, ev)
        if readmodel and kind == "state-view":
            for ev in s.get("events") or []:
                known = ev in producer
                readmodel["dependencies"].append({"id": producer.get(ev) or _id("", "event", ev), "type": "INBOUND",
                                                  "title": humanize(ev) if known else ev, "elementType": "EVENT"})
            if screen:
                link(readmodel, screen)
        if processor:
            if readmodel:
                link(readmodel, processor)
            if command:
                link(processor, command)

        specifications = []
        main = command or readmodel
        for n, sc in enumerate(s.get("gwt") or []):
            then = sc.get("then") if isinstance(sc.get("then"), list) else []
            spec = {"id": _id(sid, "spec", n), "title": str(sc.get("name", "")), "sliceName": humanize(sid),
                    "linkedId": main["id"] if main else _id(sid),
                    "given": [_step(sid, n, "g", i, m, "SPEC_EVENT") for i, m in enumerate(sc.get("given") or [])],
                    "when": [_step(sid, n, "w", 0, sc["when"], "SPEC_COMMAND")] if sc.get("when") else [],
                    "then": ([_step(sid, n, "t", i, m, "SPEC_EVENT") for i, m in enumerate(then)]
                             if not sc.get("then_error") else
                             [{"id": _id(sid, "spec", n, "error"), "title": str(sc["then_error"]), "type": "SPEC_ERROR",
                               "fields": []}]),
                    "comments": _params_comment(sc)}
            specifications.append(spec)
        for n, sc in enumerate(s.get("gt") or [], start=len(specifications)):
            then = sc.get("then")
            step = {"id": _id(sid, "spec", n, "then"), "title": humanize(s.get("read_model") or sid),
                    "type": "SPEC_READMODEL", "tags": [f"em:{s.get('read_model') or sid}"], "fields": _fields(then)}
            specifications.append({"id": _id(sid, "spec", n), "title": str(sc.get("name", "")),
                                   "sliceName": humanize(sid), "linkedId": main["id"] if main else _id(sid),
                                   "given": [_step(sid, n, "g", i, m, "SPEC_EVENT")
                                             for i, m in enumerate(sc.get("given") or [])],
                                   "when": [], "then": [step], "comments": _params_comment(sc)})
        specs += len(specifications)

        exported = {"id": _id(sid), "status": "Created", "index": index, "title": humanize(sid), "context": context,
                    "sliceType": {v: k for k, v in SLICE_TYPES.items()}.get(kind, "STATE_CHANGE"),
                    "commands": [command] if command else [], "events": events,
                    "readmodels": [readmodel] if readmodel else [], "screens": [screen] if screen else [],
                    "screenImages": ([{"id": _id(sid, "image"), "title": humanize(s.get("screen") or sid),
                                       "url": str(s["screen_image"])}] if s.get("screen_image") else []),
                    "processors": [processor] if processor else [],
                    "tables": ([{"id": _id(sid, "table"), "title": str(s["table"]),
                                 "fields": list((fields_of.get(s.get("read_model")) or {}).values())}]
                               if s.get("table") else []),
                    "specifications": specifications,
                    "storylines": [{"id": _id("storyline", story.get("id")), "title": str(story.get("title") or
                                                                                          story.get("id")),
                                    "elements": [e for e in (screen, command, *events, readmodel, processor) if e]}
                                   for story in storylines[sid]]}
        if s.get("later"):         # a slice for later (review 2026-12-02, Q2): Planned, the reason on its main element
            exported["status"] = "Planned"
            main = command or readmodel or (events[0] if events else None) or screen
            if main is not None:
                main["description"] = f"{LATER_PREFIX}{s['later']}"
        if s.get("_task"):
            exported["ticketNumber"] = str(s["_task"])
        if with_chapters and s.get("chapter"):
            exported["chapter"] = titles.get(s["_chapter"], s["_chapter"])
        out.append(exported)
    # their JSON has no place for these (diagrams review D7)
    not_exported = [key for key in ("glossary", "diagrams") if raw.get(key)]
    return {"slices": out}, {"slices": len(out), "specifications": specs, "not_exported": not_exported}


def _step(sid, n, part, i, message, kind) -> dict:
    name = message.get("type") if isinstance(message, dict) else None
    step = {"id": _id(sid, "spec", n, part, i), "title": humanize(name) if name else "value", "type": kind,
            "fields": _fields(message)}
    if name:
        step["tags"] = [f"em:{name}"]
    return step


def _params_comment(scenario) -> list[dict]:
    return [{"description": f"params: {_flow(scenario['params'])}"}] if scenario.get("params") else []


# --- import ---------------------------------------------------------------------------------------------------------

def _tag(element: dict, prefix: str) -> list[str]:
    return [t[len(prefix):] for t in element.get("tags") or [] if isinstance(t, str) and t.startswith(prefix)]


def import_model(doc) -> tuple[dict, list[str]]:
    """Event Modelers JSON (the schema, or the tool's own exports) as our model, and the warnings."""
    if isinstance(doc, dict) and "sliceType" in doc and "slices" not in doc:
        doc = {"slices": [doc]}
    if not isinstance(doc, dict) or not isinstance(doc.get("slices"), list) or not doc["slices"]:
        raise ImportError_("invalid", "not an Event Modelers model: expected {\"slices\": [...]}")
    if len(doc["slices"]) > MAX_SLICES:
        raise ImportError_("invalid", f"more than {MAX_SLICES} slices")
    for s in doc["slices"]:
        if not isinstance(s, dict) or not isinstance(s.get("title"), str) or not s["title"].strip():
            raise ImportError_("invalid", "every slice needs a title")

    warnings, ignored = [], set()
    model_name = next((s["context"] for s in doc["slices"] if isinstance(s.get("context"), str)), "imported")
    elements = {}
    for s in doc["slices"]:
        ignored |= set(s) - SCHEMA_SLICE_KEYS - {"chapter"}
        for key in ("screens", "commands", "events", "readmodels", "processors"):
            for e in s.get(key) or []:
                if isinstance(e, dict):
                    ignored |= set(e) - SCHEMA_ELEMENT_KEYS
                    if e.get("id"):
                        elements[str(e["id"])] = e

    def name_of(e: dict) -> str:
        tagged = _tag(e, "em:")
        if tagged:
            return tagged[0]
        title = str(e.get("title") or "")
        if e.get("type") in ("COMMAND", "EVENT"):
            aggregate = e.get("aggregate") if e.get("aggregate") not in (None, "", "default") else model_name
            return f"{kebab(aggregate)}/{kebab(title)}"
        return kebab(title)
    by_title = {}
    for e in elements.values():
        by_title.setdefault((e.get("type"), str(e.get("title"))), name_of(e))

    def step_name(step: dict, element_type: str) -> str:
        tagged = _tag(step, "em:")
        if tagged:
            return tagged[0]
        title = str(step.get("title") or "")
        if (element_type, title) in by_title:
            return by_title[(element_type, title)]
        return name_of({"type": element_type, "title": title})

    slices, ids, chapters, stories = [], set(), {}, {}
    for s in doc["slices"]:
        sid = kebab(s["title"])
        while sid in ids:
            sid += "-2"
        ids.add(sid)
        first = lambda key: next((e for e in s.get(key) or [] if isinstance(e, dict)), None)
        screen, command, readmodel, processor = first("screens"), first("commands"), first("readmodels"), first(
            "processors")
        kind = SLICE_TYPES.get(s.get("sliceType"))
        if kind is None:
            kind = ("automation" if processor else "state-change" if command
                    else "state-view" if readmodel else "state-change")
            warnings.append(f"{sid}: sliceType {s.get('sliceType') or 'missing'}, taken as {kind} from its elements")
        all_elements = [e for key in ("screens", "commands", "events", "readmodels", "processors")
                        for e in s.get(key) or [] if isinstance(e, dict)]
        chapter_id = next((t for e in all_elements for t in _tag(e, "chapter:")), None)
        if chapter_id is None and isinstance(s.get("chapter"), str) and s["chapter"].strip():
            chapter_id = kebab(s["chapter"])
        ours = {"id": sid}
        if chapter_id:
            ours["chapter"] = chapter_id
            title = s.get("chapter") if isinstance(s.get("chapter"), str) else None
            chapters.setdefault(chapter_id, title or chapter_id)
        ours["type"] = kind
        reqs = list(dict.fromkeys(t for e in all_elements for t in _tag(e, "req:")))
        if reqs:
            ours["req"] = reqs
        # Planned with our "For later:" reason is a slice for later; a bare Planned is the tool's ordinary state
        reason = next((e["description"][len(LATER_PREFIX):].strip() for e in all_elements
                       if isinstance(e.get("description"), str) and e["description"].startswith(LATER_PREFIX)), None)
        if s.get("status") == "Planned" and reason:
            ours["later"] = reason
        if isinstance(s.get("ticketNumber"), str) and s["ticketNumber"]:
            ours["task"] = s["ticketNumber"]
        if screen:
            ours["screen"] = name_of(screen)
            channels = _tag(screen, "channel:")
            if channels:
                ours["channels"] = channels
        for image in s.get("screenImages") or []:       # links only; never fetched (D7)
            url = image.get("url") if isinstance(image, dict) else None
            if isinstance(url, str) and re.match(r"https?://", url):
                ours.setdefault("screen_image", url)
            elif url:
                warnings.append(f"screenImages of {sid}: not an http(s) URL")
        if command:
            ours["command"] = name_of(command)
            if isinstance(command.get("apiEndpoint"), str) and command["apiEndpoint"].strip():
                ours["route"] = command["apiEndpoint"]
        if processor and kind == "automation" and str(processor.get("title") or "").lower() != "automation":
            ours["processor"] = kebab(processor["title"])
        if kind == "state-view" and readmodel:
            events = []
            for dep in readmodel.get("dependencies") or []:
                if isinstance(dep, dict) and dep.get("type") == "INBOUND" and dep.get("elementType") == "EVENT":
                    target = elements.get(str(dep.get("id")))
                    title = str(dep.get("title") or "")
                    events.append(name_of(target) if target else title if "/" in title else step_name(dep, "EVENT"))
            ours["events"] = events
        else:
            ours["events"] = [name_of(e) for e in s.get("events") or [] if isinstance(e, dict)]
        if readmodel:
            ours["read_model"] = name_of(readmodel)
        tables = [t for t in s.get("tables") or [] if isinstance(t, dict) and t.get("title")]
        if tables:
            ours["table"] = str(tables[0]["title"])
        gwt, gt = _scenarios(s, kind, step_name)
        if gwt:
            ours["gwt"] = gwt
        if gt:
            ours["gt"] = gt
        for story in s.get("storylines") or []:
            if isinstance(story, dict) and story.get("title"):
                entry = stories.setdefault(kebab(story["title"]), {"id": kebab(story["title"]),
                                                                    "title": str(story["title"]), "slices": []})
                if sid not in entry["slices"]:
                    entry["slices"].append(sid)
        for key in ("actors", "aggregates"):
            if s.get(key):
                warnings.append(f"{sid}: {key} not imported")
        slices.append(ours)
    if ignored:
        warnings.append("ignored keys: " + ", ".join(sorted(ignored)))
    model = {"model": model_name}
    if chapters:
        model["chapters"] = [{"id": cid, "title": title} for cid, title in chapters.items()]
    if stories:
        model["storylines"] = list(stories.values())
    model["slices"] = slices
    return model, warnings


def _value(field: dict, ours: bool = False):
    """A field's example as a scenario value; an empty example becomes the field type, a placeholder (D3).

    In a step of our own export (``ours``: it carries an ``em:`` tag) an empty example is an empty string.
    """
    import em_browser
    import yaml
    example, kind = field.get("example"), field.get("type") or "String"
    if example == "" and ours:
        return ""
    if example in (None, ""):
        return kind
    if not isinstance(example, str):
        return example
    try:
        if kind in ("Int", "Long"):
            return int(example)
        if kind in ("Double", "Decimal", "Number"):
            return float(example)
        if kind == "Boolean":
            return example.strip().lower() == "true"
        if kind == "Date":
            return datetime.date.fromisoformat(example)
        if kind == "DateTime":
            return datetime.datetime.fromisoformat(example)
        if kind == "Custom" or field.get("cardinality") == "List":
            return yaml.load(example, em_browser.Loader)
    except (ValueError, yaml.YAMLError):
        pass
    return example


def _message(step: dict, name: str) -> dict:
    message, ours = {"type": name}, bool(_tag(step, "em:"))
    for field in step.get("fields") or []:
        if isinstance(field, dict) and isinstance(field.get("name"), str):
            message[field["name"]] = _value(field, ours)
    return message


def _scenarios(s: dict, kind: str, step_name) -> tuple[list, list]:
    import em_browser
    import yaml
    gwt, gt = [], []
    for spec in s.get("specifications") or []:
        if not isinstance(spec, dict):
            continue
        steps = lambda part: [st for st in spec.get(part) or [] if isinstance(st, dict)]
        comments = [c.get("description", "") for c in spec.get("comments") or [] if isinstance(c, dict)]
        params = next((c[len("params:"):].strip() for c in comments if c.startswith("params:")), None)
        given = [_message(st, step_name(st, "EVENT")) for st in steps("given") if st.get("type") == "SPEC_EVENT"]
        then = steps("then")
        scenario = {"name": str(spec.get("title") or "")}
        if any(st.get("type") == "SPEC_READMODEL" for st in then) or (kind == "state-view" and not steps("when")):
            scenario["given"] = given
            if params:
                try:
                    scenario["params"] = yaml.load(params, em_browser.Loader)
                except yaml.YAMLError:
                    scenario["params"] = params
            readmodel = next((st for st in then if st.get("type") == "SPEC_READMODEL"), None)
            if readmodel is not None:
                fields = readmodel.get("fields") or []
                ours = bool(_tag(readmodel, "em:"))
                scenario["then"] = ({} if readmodel.get("expectEmptyList") else
                                    _value(fields[0], ours) if len(fields) == 1 and fields[0].get("name") == "value"
                                    else {f["name"]: _value(f, ours) for f in fields
                                          if isinstance(f, dict) and f.get("name")})
            gt.append(scenario)
            continue
        scenario["given"] = given
        when = next((st for st in steps("when") if st.get("type") == "SPEC_COMMAND"), None)
        if when is not None:
            scenario["when"] = _message(when, step_name(when, "COMMAND"))
        error = next((st for st in then if st.get("type") == "SPEC_ERROR"), None)
        if error is not None:
            title = str(error.get("title") or "").strip()
            reason = title if title and title.lower() not in ("error-case", "error") else next(
                (c for c in comments if c and not c.startswith("params:")), title or "error")
            scenario["then_error"] = reason
        else:
            scenario["then"] = [_message(st, step_name(st, "EVENT")) for st in then if st.get("type") == "SPEC_EVENT"]
        gwt.append(scenario)
    return gwt, gt


def to_yaml(model: dict) -> str:
    """The imported model in the house style of event-model.yaml."""
    import meeting
    lines = ["# Imported from Event Modelers JSON by em-browser. Glossary, declared field types and other parts of",
             "# the tool's format that have no place here are listed in the import's warnings.", "",
             f"model: {_flow(model.get('model') or 'imported')}"]
    if model.get("chapters"):
        lines += ["chapters:", *(f"  - {_flow(c)}" for c in model["chapters"])]
    if model.get("storylines"):
        lines += ["storylines:", *(f"  - {_flow(st)}" for st in model["storylines"])]
    lines += ["", "slices:"]
    for n, s in enumerate(model["slices"]):
        if n:
            lines.append("")
        lines += meeting._render_slice(s, "  ")
    return "\n".join(lines) + "\n"


def change_yaml(change: dict) -> str:
    """A meeting-proposal change block (add / replace slices, new chapters) in the house style."""
    import meeting
    lines = []
    for key in ("add_slices", "replace_slices"):
        if change.get(key):
            lines.append(f"{key}:")
            for s in change[key]:
                lines += meeting._render_slice(s, "  ")
    if change.get("chapters"):
        lines += ["chapters:", *(f"  - {_flow(c)}" for c in change["chapters"])]
    return "\n".join(lines) + "\n"


def read_json(path: Path, root: Path):
    """A source file inside the project root (D11 of the meeting review), at most 10 MB, as JSON."""
    import em_browser
    try:
        source = em_browser.confine(path, root)
    except em_browser.OutsideProject as exc:
        raise em_browser.OutsideProject(f"{exc}; copy it into the project first, e.g. model/inbox/") from None
    if source.stat().st_size > MAX_BYTES:
        raise ImportError_("invalid", f"{path} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    try:
        return json.loads(source.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ImportError_("invalid", f"{path} is not JSON: {exc}")


def propose_import(review: str, model_text: str, imported: dict, source_name: str, *, derived_tasks: bool):
    """The import as one meeting proposal: new slices, changed slices and new chapters (review Q2)."""
    import em_browser
    import meeting
    import yaml
    current = yaml.load(model_text, em_browser.Loader) or {}
    existing = {s["id"]: s for s in current.get("slices") or []}
    known_chapters = current.get("chapters") or []
    known_chapters = (set(known_chapters) if isinstance(known_chapters, dict)
                      else {c.get("id") for c in known_chapters if isinstance(c, dict)})
    added, replaced = [], []
    for s in imported["slices"]:
        if derived_tasks:
            s = {k: v for k, v in s.items() if k != "task"}   # the project's task_id numbers its slices itself
        if s["id"] not in existing:
            added.append(s)
        elif meeting._hash(existing[s["id"]]) != meeting._hash(s):
            replaced.append(s)
    used = {s.get("chapter") for s in added + replaced}
    chapters = [c for c in imported.get("chapters") or [] if c["id"] in used and c["id"] not in known_chapters]
    if not added and not replaced:
        return review, [{"type": "model/eventmodelers-imported", "proposal": None, "unchanged": len(imported["slices"])}]
    change = {"add_slices": added, "replace_slices": replaced, "chapters": chapters}
    title = f"Import {source_name}: {len(added)} new slice{'s' * (len(added) != 1)}, {len(replaced)} changed"
    return meeting.propose_import(review, model_text, title=title, change=change_yaml(change),
                                  rationale=f"Imported from {source_name} with em-browser import --propose.")


# --- command line ---------------------------------------------------------------------------------------------------

def cli(argv: list[str]) -> int:
    """``em-browser export`` / ``em-browser import``. Exit 0 done, 1 refused, 2 outside the project root."""
    import em_browser
    command = argv[0]
    ap = argparse.ArgumentParser(prog=f"em-browser {command}")
    ap.add_argument("source", help="event-model.yaml to export" if command == "export" else "Event Modelers JSON file")
    ap.add_argument("-o", "--output", help="file to write (export default: <model>.eventmodel.json)")
    ap.add_argument("--root", help=em_browser.ROOT_HELP)
    if command == "export":
        ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
        ap.add_argument("--with-chapters", action="store_true",
                        help="add the tool's own `chapter` key (not allowed by the published schema)")
    else:
        ap.add_argument("--propose", action="store_true", help="add the import to --review as one proposal")
        ap.add_argument("--model", help="with --propose: the model the proposal changes")
        ap.add_argument("--review", help="with --propose: the review file that gets the proposal")
    a = ap.parse_args(argv[1:])
    try:
        if command == "export":
            model_path = Path(a.source).expanduser().resolve()
            cfg, base = em_browser.load_config(model_path, a.config, a.root)
            out = em_browser.confine(Path(a.output).expanduser() if a.output
                                     else model_path.with_suffix(".eventmodel.json"), cfg["_root"])
            doc, info = export_model(model_path, cfg, base, with_chapters=a.with_chapters)
            out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"{out}: {info['slices']} slices, {info['specifications']} specifications"
                  + (f"; not exported: {', '.join(info['not_exported'])}" if info["not_exported"] else ""))
            return 0
        if a.propose:
            if not (a.model and a.review):
                raise ImportError_("invalid", "--propose needs --model and --review")
            import meeting
            model_path = Path(a.model).expanduser().resolve()
            cfg, base = em_browser.load_config(model_path, None, a.root)
            imported, warnings = import_model(read_json(Path(a.source).expanduser(), cfg["_root"]))
            files = meeting.MeetingFiles(Path(a.review).expanduser(), model_path, cfg["_root"])
            events = files.run(lambda review, model: propose_import(review, model, imported, Path(a.source).name,
                                                                     derived_tasks=bool(cfg.get("task_id"))))
            for warning in warnings:
                print(f"warning: {warning}", file=sys.stderr)
            for event in events:
                print(json.dumps(event, ensure_ascii=False, default=str))
            return 0
        if not a.output:
            raise ImportError_("invalid", "give the YAML file to write with -o")
        out = Path(a.output).expanduser().resolve()
        root = Path(a.root).expanduser().resolve() if a.root else em_browser.project_root(out)
        imported, warnings = import_model(read_json(Path(a.source).expanduser(), root))
        out = em_browser.confine(out, root)
        if out.exists():
            raise ImportError_("conflict", f"{out} exists; import writes a new file and never overwrites a model")
        out.write_text(to_yaml(imported), encoding="utf-8")
        for warning in warnings:
            print(f"warning: {warning}", file=sys.stderr)
        print(f"{out}: {len(imported['slices'])} slices")
        return 0
    except em_browser.OutsideProject as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (ImportError_, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
