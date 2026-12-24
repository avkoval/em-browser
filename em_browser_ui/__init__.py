"""Server-side rendering for em-browser: Python builds every view fragment; Datastar only shows, hides and patches.

The same functions serve the static file (every detail pre-rendered, shown by ``data-show``) and the review server
(details rendered on request and patched in).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup, escape

from .labels import LABELS, blocker_text

HERE = Path(__file__).resolve().parent
WEB_COMMENT = "Web review comment:"
STATIC = HERE / "static"


def js(value) -> Markup:
    """JSON for a Datastar expression inside a single-quoted HTML attribute."""
    text = json.dumps(value, ensure_ascii=False, default=str)
    for char, code in (("&", "\\u0026"), ("<", "\\u003c"), (">", "\\u003e"), ("'", "\\u0027")):
        text = text.replace(char, code)
    return Markup(text)


def fmt(value) -> str:
    """Scenario values as the YAML author wrote them (true/false/null, not Python's True/False/None)."""
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(fmt(v) for v in value) + "]"
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


# --- Org markup in review texts -------------------------------------------------------------------------------------
# A small subset, enough for review files: paragraphs, lists, tables, src/example blocks, =verbatim= ~code~ *bold*
# /italic/ and links. Everything is escaped first; only http(s) links become links, file links show their label.

ORG_PRE = r"(^|[\s(\[{'\"])"
ORG_POST = r"(?=$|[\s.,;:!?)\]}'\"-])"
ORG_CODE = re.compile(ORG_PRE + r"([=~])(\S|\S.*?\S)\2" + ORG_POST)
ORG_EMPHASIS = [(re.compile(ORG_PRE + r"\*(\S|\S.*?\S)\*" + ORG_POST), "b"),
                (re.compile(ORG_PRE + r"/(\S|\S.*?\S)/" + ORG_POST), "i")]
ORG_LINK = re.compile(r"\[\[([^\]]+)\](?:\[([^\]]+)\])?\]")
ORG_ITEM = re.compile(r"^(\s*)([-+]|\d+[.)])\s+(?:\[@\d+\]\s*)?(?:\[[ Xx-]\]\s*)?(.*)$")


QUESTION_REF = re.compile(r"(?<![\w/])Q[0-9]+\b")


def org_inline(text: str, question_ids=()) -> str:
    """One line of Org as HTML; the text is escaped before any markup is added."""
    slots: list[str] = []

    def keep(html: str) -> str:
        slots.append(html)
        return f"\x00{len(slots) - 1}\x00"

    def link(m):
        target, label = m.group(1), m.group(2) or m.group(1)
        if re.match(r"https?://", target):
            return keep(f'<a href="{escape(target)}" target="_blank" rel="noopener">{escape(label)}</a>')
        return keep(f'<span class="org-file">{escape(label)}</span>')

    text = ORG_LINK.sub(link, text)
    text = ORG_CODE.sub(lambda m: m.group(1) + keep(f"<code>{escape(m.group(3))}</code>"), text)
    if question_ids:
        def question_link(match):
            question = match.group()
            return keep(f'<a href="#!review/{question}">{question}</a>') if question in question_ids else question

        text = QUESTION_REF.sub(question_link, text)
    text = str(escape(text))
    for pattern, tag in ORG_EMPHASIS:
        text = pattern.sub(lambda m: f"{m.group(1)}<{tag}>{m.group(2)}</{tag}>", text)
    return re.sub("\x00(\\d+)\x00", lambda m: slots[int(m.group(1))], text)


def org_html(text: str, question_ids=()) -> Markup:
    """Org text (a decision, question or checklist body) as HTML blocks."""
    out, paragraph, items, list_tag, rows = [], [], [], None, []

    def flush():
        nonlocal list_tag
        if paragraph:
            out.append(f"<p>{org_inline(' '.join(paragraph), question_ids)}</p>")
            paragraph.clear()
        if items:
            out.append(f"<{list_tag}>" + "".join(f"<li>{org_inline(i, question_ids)}</li>" for i in items) + f"</{list_tag}>")
            items.clear()
            list_tag = None
        if rows:
            header = len(rows) > 1 and rows[1] is None
            body = [r for r in rows if r is not None]
            html = "".join("<tr>" + "".join(f"<{'th' if header and n == 0 else 'td'}>{org_inline(c, question_ids)}"
                                            f"</{'th' if header and n == 0 else 'td'}>" for c in row) + "</tr>"
                           for n, row in enumerate(body))
            out.append(f"<table>{html}</table>")
            rows.clear()

    lines, i = str(text or "").split("\n"), 0
    while i < len(lines):
        line = lines[i]
        block = re.match(r"^\s*#\+begin_(src|example|quote)\b", line, re.IGNORECASE)
        if block:
            flush()
            end = next((j for j in range(i + 1, len(lines))
                        if re.match(rf"^\s*#\+end_{block.group(1)}\b", lines[j], re.IGNORECASE)), len(lines))
            body = "\n".join(re.sub(r"^(\s*),", r"\1", l) for l in lines[i + 1:end])
            out.append(f"<pre><code>{escape(body)}</code></pre>")
            i = end + 1
            continue
        stripped = line.strip()
        if not stripped:
            flush()
        elif stripped.startswith("#+"):
            pass
        elif stripped.startswith("|"):
            if paragraph or items:
                flush()
            rows.append(None if re.match(r"^\|[-+|\s]+\|?$", stripped)
                        else [c.strip() for c in stripped.strip("|").split("|")])
        elif item := ORG_ITEM.match(line):
            if paragraph or rows:
                flush()
            tag = "ul" if item.group(2) in "-+" else "ol"
            if list_tag and tag != list_tag:
                flush()
            list_tag = tag
            items.append(item.group(3))
        elif items and line.startswith((" ", "\t")):
            items[-1] = f"{items[-1]} {stripped}"
        else:
            if items or rows:
                flush()
            paragraph.append(stripped)
        i += 1
    flush()
    return Markup("".join(out))


def diagram_dimensions(svg: str) -> tuple[float, float] | None:
    """The outer viewBox in drawing units. D2 also has an independently sized inner SVG."""
    tag = svg.partition(">")[0]
    match = re.search(r"""\sviewBox\s*=\s*(["'])(.*?)\1""", tag)
    if match:
        try:
            _, _, width, height = map(float, match[2].replace(",", " ").split())
        except ValueError:
            return None
        if width > 0 and height > 0 and all(math.isfinite(n) for n in (width, height, width / height)):
            return width, height
    return None


env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True, trim_blocks=True, lstrip_blocks=True)


def basis_text(basis: dict, labels: dict) -> str:
    """A test case's basis for testing, one line per part: the same text in the page and in the workbook."""
    return "\n".join([basis["why"], *(f"{labels[f'test_{key}']}: {basis[key]}" for key in ("source", "question")
                                      if key in basis)])


env.globals["basis_text"] = basis_text
env.filters["diagram_dimensions"] = diagram_dimensions
env.filters["js"] = js
env.filters["fmt"] = fmt
env.filters["org"] = org_html
env.filters["org_inline"] = lambda text, question_ids=(): Markup(org_inline(str(text or ""), question_ids))
env.globals["Markup"] = Markup
env.globals["card_key"] = lambda kind, name: card_key({kind: name})


def wrap(text: str, width: int) -> list[str]:
    """Split a card label into at most three lines, breaking after / - _ space or dot."""
    lines = [""]
    for part in re.split(r"(?<=[/\-_ .])", str(text)):
        if len(lines[-1] + part) > width and lines[-1]:
            lines.append(part)
        else:
            lines[-1] += part
    return lines[:3]


COLUMN_CHARS = 38  # characters of 11px text that fit a 230px timeline column


def clip(text: str, width: int) -> str:
    return text if len(text) <= width else text[:width - 1] + "…"


def card_key(about: dict) -> str:
    """An HTML id part for a card: ``slice-borrow-copy``, ``screen-catalogue``."""
    kind, name = next(iter(about.items()))
    return f"{kind}-" + re.sub(r"[^A-Za-z0-9_-]+", "-", name)


def edge_id(edge: dict) -> str:
    return f"{edge['a']}~{edge['b']}"


class View:
    """Everything the templates need, derived once from the model data and the parsed review."""

    def __init__(self, data: dict, review: dict | None, *, editable: bool = False, lang: str = "en"):
        self.data, self.review, self.editable = data, review, editable
        self.L = LABELS.get(lang, LABELS["en"])
        self.lang = lang
        self.slices = data["slices"]
        self.chapters = data["chapters"]
        self.chapter_ids = [c["id"] for c in self.chapters]
        self.default_chapter = self.chapter_ids[0] if len(self.chapter_ids) == 1 else ""
        # the graph where it can be shown: the live reviewer with Graphviz, or an offline page that carries the graph
        # drawn at generation (review 2026-12-17, D2); else the arcs beside the table (review 2026-12-14, D5).
        # A layout the viewer picked is remembered in the browser and wins.
        self.default_map_layout = ("graph" if (editable and graphviz_available()) or data.get("chapterGraphSvg")
                                   else "side")
        self.requirement_slices = {code: [] for code in data.get("reqs", {})}
        for sid, slice_ in self.slices.items():
            for code in dict.fromkeys(slice_.get("_req") or []):
                self.requirement_slices.setdefault(code, []).append(sid)
        self.producers: dict[str, list[str]] = {}
        self.readers: dict[str, list[str]] = {}
        for s in self.slices.values():
            for ev in s.get("events") or []:
                (self.readers if s.get("type") == "state-view" else self.producers).setdefault(ev, []).append(s["id"])
        self.statuses = data.get("reviewStatuses") or {}
        self.checks = {item["id"]: item for item in (review or {}).get("slice_checks") or []}
        self.nodes = {n["id"]: (c, n) for c in self.chapters for n in c["nodes"]}
        self.edges = {edge_id(e): (c, e) for c in self.chapters for e in c["edges"]}

    # --- card discussion (review server only) ------------------------------------------------------------------
    def discussion(self, kind: str, name: str):
        state = self.data.get("meetingState")
        if not (self.editable and state is not None):
            return None
        import datetime

        import meeting
        return meeting.card_discussion(state, {kind: name}, datetime.date.today())

    def waiting(self) -> dict:
        state = self.data.get("meetingState")
        if not (self.editable and state is not None):
            return {}
        import meeting
        return meeting.waiting_counts(state)

    # --- routing ---------------------------------------------------------------------------------------------
    def slice_target(self, sid: str) -> str:
        chapter = next(c for c in self.chapters if c["id"] == self.slices[sid]["_chapter"])
        node = next((n for n in chapter["nodes"] if n["slice"] == sid and not n["ghost"]), None)
        return node["id"] if node else f"s:{sid}"

    def requirement_tests(self, code: str) -> list[str]:
        return [case["id"] for case in self.data["tests"]["cases"] if code in case["requirements"]]

    def untested(self, *, code: str | None = None, scenario: tuple[str, str] | None = None) -> str:
        """What to say where a requirement or a scenario has no test case: missing, or automated only on purpose."""
        found = [c for c in self.data["tests"]["coverage"]
                 if code in c["req"] or (c["slice"], c["scenario"]) == scenario]
        return self.L["tests_automated" if found and all(c["reason"] for c in found) else "tests_none"]

    def slice_href(self, sid: str) -> str:
        return f"#{self.slices[sid]['_chapter']}/{self.slice_target(sid)}"

    def slice_targets(self, sid: str) -> list[str]:
        """Targets that open the slice detail: its screen, command and read-model cards, and ``s:<slice>``."""
        chapter = next(c for c in self.chapters if c["id"] == self.slices[sid]["_chapter"])
        return [n["id"] for n in chapter["nodes"] if n["slice"] == sid and n["kind"] != "event"] + [f"s:{sid}"]

    def details(self) -> list[tuple[list[str], str, dict]]:
        """Every detail panel of the model: (targets that show it, template kind, context)."""
        result = [(self.slice_targets(sid), "slice", {"sid": sid}) for sid in self.slices]
        for chapter in self.chapters:
            result += [([n["id"]], "group" if n.get("group") else "event", {"node": n})
                       for n in chapter["nodes"] if n["kind"] == "event"]
            result += [([edge_id(e)], "edge", {"edge": e, "chapter": chapter}) for e in chapter["edges"]]
        return result

    def detail_for(self, target: str):
        if target.startswith("s:") and target[2:] in self.slices:
            return "slice", {"sid": target[2:]}
        if target in self.nodes:
            chapter, node = self.nodes[target]
            if node.get("group"):
                return "group", {"node": node}
            if node["kind"] == "event":
                return "event", {"node": node}
            return "slice", {"sid": node["slice"]}
        if target in self.edges:
            chapter, edge = self.edges[target]
            return "edge", {"edge": edge, "chapter": chapter}
        return None

    # --- timeline ----------------------------------------------------------------------------------------------
    def timeline(self, chapter: dict) -> dict:
        by_id = {n["id"]: n for n in chapter["nodes"]}
        neighbours = {n["id"]: set() for n in chapter["nodes"]}
        touching = {n["id"]: set() for n in chapter["nodes"]}
        edges = []
        for e in chapter["edges"]:
            a, b = by_id.get(e["a"]), by_id.get(e["b"])
            if not a or not b:
                continue
            down = b["y"] > a["y"]
            x1, x2 = a["x"] + a["w"] / 2, b["x"] + b["w"] / 2
            y1, y2 = (a["y"] + a["h"], b["y"]) if down else (a["y"], b["y"] + b["h"])
            my = (y1 + y2) / 2
            # same column: straight; across columns: a curve, so arrows sharing a lane gap stay distinguishable
            d = f"M{x1:g},{y1:g} V{y2:g}" if x1 == x2 else f"M{x1:g},{y1:g} C{x1:g},{my:g} {x2:g},{my:g} {x2:g},{y2:g}"
            eid = edge_id(e)
            neighbours[a["id"]].add(b["id"])
            neighbours[b["id"]].add(a["id"])
            touching[a["id"]].add(eid)
            touching[b["id"]].add(eid)
            ends = [a["id"], b["id"], *([e["card"]] if e.get("long") else []),
                    *(f"screen:{x['label']}" for x in (a, b) if x["kind"] == "screen")]
            edges.append({"id": eid, "d": d, "a": a["id"], "b": b["id"], "ends": ends, "long": bool(e.get("long"))})
            if e.get("long"):     # the producer and the reference card keep each other when one is selected
                neighbours[e["card"]].add(a["id"])
                neighbours[a["id"]].add(e["card"])
        # a screen card opens its screen (screen:<name>, review 2026-11-30 D7); a reference card opens the event it
        # stands for (review 2026-12-08, large chapters D1); other cards open themselves
        target = {n["id"]: f"screen:{n['label']}" if n["kind"] == "screen" else n.get("goto") or n["id"]
                  for n in chapter["nodes"]}
        # notes waiting for the agent: on the screen card, or on the slice's first command / read-model card
        waiting, marked, first = self.waiting(), set(), set()
        nodes = []
        for n in chapter["nodes"]:
            sid = n["slice"]
            slice_data = self.slices.get(sid, {})
            done = not n["ghost"] and slice_data.get("implementation") == "implemented"
            waiting_count = (
                waiting.get(("screen", n["label"]), 0) if n["kind"] == "screen" else
                0 if n["kind"] == "event" or n["ghost"] or sid in marked or marked.add(sid)
                else waiting.get(("slice", sid), 0)
            )
            nodes.append({
                **n, "lines": wrap(n["label"], 24),
                "sub_text": clip(n["sub"], (16 if waiting_count else 22) if done else 32), "target": target[n["id"]],
                # a selection keeps this card when it is the card, a neighbour, or an arrow touching it
                "keep": sorted({n["id"], target[n["id"]], *neighbours[n["id"]], *(target[m] for m in neighbours[n["id"]]),
                                *touching[n["id"]], *([f"s:{sid}"] if sid and not n["ghost"] else [])}),
                "near": sorted(neighbours[n["id"]]),
                "later": bool(slice_data.get("_later")), "done": done,
                "review": sid in self.statuses, "known": sid in self.checks,
                "waiting": waiting_count,
                # the slice's first own card scrolls into view on its slice route (#chapter/s:slice), e.g. from a
                # card link on the meeting board (review 2026-12-16, meeting board, D3)
                "slice_route": f"s:{sid}" if sid and n["kind"] not in ("screen", "event") and not n["ghost"]
                and sid not in first and not first.add(sid) else "",
            })
        lanes = []
        for lane in chapter["lanes"]:
            lanes.append({**lane, "parts": re.split(r"(?<=/) ", lane["name"])})
        bottom = chapter["lanes"][-1]["y"] + chapter["lanes"][-1]["h"] + 22
        heads = []
        for i, sid in enumerate(chapter["slices"]):
            s = self.slices[sid]
            scenarios = len(s.get("gwt") or []) + len(s.get("gt") or [])
            # Review 2026-12-02 (screen sketches) D7: each refusal by its kind, within the column; all texts on hover.
            rejects = list(dict.fromkeys(str(x["then_error"]) for x in s.get("gwt") or [] if x.get("then_error")))
            kinds = list(dict.fromkeys(r.split(":", 1)[0].strip() for r in rejects))
            lines = [f"{self.L['rejects']}:"]
            for k in kinds:
                if len(lines[-1]) + len(k) + 2 > COLUMN_CHARS and len(lines) < 2 and not lines[-1].endswith(":"):
                    lines[-1] += ","
                    lines.append(k)
                else:
                    lines[-1] += ("" if lines[-1].endswith(":") else ",") + " " + k
            lines = [clip(line, COLUMN_CHARS) for line in lines] if kinds else []
            heads.append({"sid": sid, "x": 150 + i * 230, "title": clip(sid, 30),
                          "meta": (f"{s['_task']} · " if s.get("_task") else "") + f"{scenarios} {self.L['sc']}",
                          "rejects": lines, "rejects_full": "\n".join(rejects),
                          "later": self.later_lines(s), "later_full": s.get("_later") or ""})
        return {"chapter": chapter, "edges": edges, "nodes": nodes, "lanes": lanes, "heads": heads, "y": bottom,
                "long": any(e["long"] for e in edges),
                "w": chapter["width"],
                "h": chapter["height"] + 54 + 16 * max([len(h["rejects"]) + len(h["later"]) for h in heads] or [0])}

    # --- details -----------------------------------------------------------------------------------------------
    def scenarios_for_edge(self, edge: dict) -> tuple[list[tuple[dict, str]], str]:
        s = self.slices[edge["slice"]]
        b = lambda text: Markup("<b>{}</b>").format(text)
        rel, ev = edge["rel"], edge.get("event")
        if rel == "emit":
            scs = [(x, "gwt") for x in s.get("gwt") or [] if any(isinstance(t, dict) and t.get("type") == ev
                                                                  for t in x.get("then") or [])]
            note = self.L["note_emit"]
            return scs, Markup(escape(note).replace("{a}", b(s.get("command"))).replace("{b}", b(ev)))
        if rel == "feed":
            evs = edge.get("events") or [ev]     # a group card stands for several events (grouped event cards D1)
            scs = [(x, "gt") for x in s.get("gt") or [] if any(mentions(x, e) for e in evs)]
            ev = ", ".join(evs)
            return scs, Markup(escape(self.L["note_feed"]).replace("{a}", b(ev)).replace("{b}", b(s.get("read_model"))))
        if rel == "trigger":
            scs = [(x, "gwt") for x in s.get("gwt") or [] if not x.get("then_error")]
            return scs, Markup(escape(self.L["note_trigger"]).replace("{a}", b(s.get("screen")))
                               .replace("{b}", b(s.get("command"))))
        scs = [(x, "gt") for x in s.get("gt") or []] + [(x, "gwt") for x in s.get("gwt") or []]
        return scs, Markup(escape(self.L["note_show"]).replace("{a}", b(s.get("read_model"))))

    def event_examples(self, ev: str) -> list[dict]:
        examples = []
        for sid in self.producers.get(ev, []):
            for sc in self.slices[sid].get("gwt") or []:
                for e in sc.get("then") or []:
                    if isinstance(e, dict) and e.get("type") == ev and len(examples) < 2:
                        examples.append(e)
        return examples

    def task_link(self, s: dict):
        if not s.get("_task"):
            return ""
        url = self.data.get("taskUrl")
        if url:
            from urllib.parse import quote
            return Markup('<a href="{}" target="_blank" rel="noopener">{}</a> · ').format(
                url.replace("{task}", quote(str(s["_task"]))), s["_task"])
        return f"{s['_task']} · "

    # --- review ------------------------------------------------------------------------------------------------
    def review_view(self) -> dict | None:
        """The parsed review plus what the panel shows: each decision's latest web comment and slice links."""
        if not self.review:
            return None
        decisions = []
        for d in self.review.get("decisions") or []:
            lines = (d.get("body") or "").split("\n")
            comment = ""
            if lines and lines[0].startswith(WEB_COMMENT):
                comment, lines = lines[0][len(WEB_COMMENT):].strip(), lines[1:]
            # only a meeting proposal's YAML block is its change; any other src block is part of the text
            text, change = (proposal_text(lines) if any(l.startswith("#+proposal:") for l in lines)
                            else ("\n".join(lines).strip(), ""))
            decisions.append({**d, "comment": comment, "text": text, "change": change})
        checks = [{**item, "href": self.slice_href(item["id"]) if item.get("known") and item["id"] in self.slices else ""}
                  for item in self.review.get("slice_checks") or []]
        return {**self.review, "decisions": decisions, "slice_checks": checks,
                "blockers": [self.blocker_view(b) for b in self.review.get("blockers") or []]}

    def blocker_view(self, b: dict) -> dict:
        """A blocker in the page language; its item links to the decision or checklist line (review 2026-12-14, D2)."""
        texts = blocker_text(b, self.lang)
        html = escape(texts["text"])
        if b.get("link"):
            item = str(escape(b["item"]))
            html = Markup(str(html).replace(item, f'<a href="{escape(b["link"])}">{item}</a>', 1))
        return {**b, **texts, "html": html}

    def text_flags(self) -> dict:
        """One false flag per review text field, so dirty/saved states are signals that exist from the start."""
        if not (self.editable and self.review):
            return {}
        keys = [f"comment:{d['id']}" for d in self.review.get("decisions") or []]
        keys += [f"question:{q['number']}" for q in self.review.get("open_questions") or []]
        return {key: False for key in keys}

    # --- search ------------------------------------------------------------------------------------------------
    def search_entries(self) -> list[dict]:
        entries, seen = [], set()
        for chapter in self.chapters:
            for n in chapter["nodes"]:
                if n["ghost"]:
                    continue
                key = (n["label"], chapter["id"])
                if key not in seen:
                    seen.add(key)
                    entries.append({"href": f"#{chapter['id']}/{n['id']}", "label": n["label"], "kind": n["kind"],
                                    "chapter": chapter["title"], "text": f"{n['label']} {n['slice']}".lower()})
        for sid, s in self.slices.items():
            for code in s.get("_req") or []:
                text = (self.data.get("reqs") or {}).get(code, {}).get("text", "")
                entries.append({"href": self.slice_href(sid), "label": f"{code} → {sid}", "kind": self.L["requirement"],
                                "chapter": self.data["titles"][s["_chapter"]], "text": f"{code} {text}".lower()})
        return entries

    # --- index -------------------------------------------------------------------------------------------------
    def diagram_entries(self) -> list[dict]:
        """The Diagrams view's cards: the whole context map, the mind map, each chapter's map, then the attached ones."""
        dv = self.data.get("diagramViews") or {}
        out = []
        if dv.get("contextMap"):
            out.append({"id": "context-map", "title": self.L["context_map_whole"], "kind": "context", "derived": True,
                        "rendered": dv["contextMap"], "about": []})
        if dv.get("mindmap"):
            out.append({"id": "mindmap", "title": self.L["mindmap"], "kind": "mindmap", "derived": True,
                        "rendered": dv["mindmap"], "about": []})
        for cid, rendered in (dv.get("chapterMaps") or {}).items():
            out.append({"id": f"context-map-{cid}", "title": f"{self.L['context_map']} · {self.data['titles'].get(cid, cid)}",
                        "kind": "context", "derived": True, "rendered": rendered,
                        "about": [{"kind": "chapter", "name": cid}]})
        return out + list(dv.get("attached") or [])

    def later_lines(self, s: dict) -> list[str]:
        """"later: <reason>" under a slice's column, in at most two lines of the column's width."""
        if not s.get("_later"):
            return []
        words, lines = f"{self.L['later']}: {s['_later']}".split(), [""]
        for word in words:
            if lines[-1] and len(lines[-1]) + 1 + len(word) > COLUMN_CHARS:
                if len(lines) == 2:
                    lines[-1] = clip(lines[-1] + " " + word, COLUMN_CHARS)
                    break
                lines.append(word)
            else:
                lines[-1] = (lines[-1] + " " + word).strip()
        return [clip(line, COLUMN_CHARS) for line in lines]

    def group_rows(self, node: dict) -> list[dict]:
        """The events of a group card, each with the slice that produces it (grouped event cards D1, D2)."""
        rows = []
        for item in node["group"]:
            producer = item["producer"] or next(iter(self.producers.get(item["event"], [])), None)
            rows.append({"event": item["event"], "producer": producer,
                         "chapter": self.data["titles"].get(self.slices[producer]["_chapter"]) if producer else None})
        return rows

    def long_arrow_chapters(self) -> list[str]:
        return [c["id"] for c in self.chapters if any(e.get("long") for e in c["edges"])]

    def chapter_map(self) -> dict | None:
        """The index's arc diagram (review 2026-12-08, large chapters D3): chapters left to right, an arc from the
        chapter that first produces an event to every other chapter whose read models read it."""
        if len(self.chapters) < 2:
            return None
        links = chapter_links(self.slices)
        pos = {c["id"]: i for i, c in enumerate(self.chapters)}
        min_events = self.data.get("chapterMapMinEvents", 3)
        w, h, pitch, left = 160, 46, 190, 20
        top = 30 + max([34 + 30 * (pos[b] - pos[a]) for a, b in links if pos[b] > pos[a]] or [0])
        boxes = [{"id": c["id"], "x": left + i * pitch, "y": top, "w": w, "h": h, "title": clip(c["title"], 22),
                  "full": c["title"], "slices": len(c["slices"])} for i, c in enumerate(self.chapters)]
        # where each arc meets a box: on the box's top (arcs above) or bottom; arcs to the left of the box on its left
        # half, arcs to the right on its right half, the farther ones outside, so nested arcs do not cross
        ends: dict[tuple[str, bool], list[tuple[int, tuple[str, str]]]] = {}
        for a, b in links:
            above = pos[b] > pos[a]
            ends.setdefault((a, above), []).append((pos[b] - pos[a], (a, b)))
            ends.setdefault((b, above), []).append((pos[a] - pos[b], (a, b)))
        x_of = {}
        for (c, above), items in ends.items():
            items.sort(key=lambda item: (item[0] > 0, -abs(item[0]) if item[0] < 0 else abs(item[0])))
            step = (w - 24) / max(1, len(items) - 1) if len(items) > 1 else 0
            for k, (_, link) in enumerate(items):
                x = left + pos[c] * pitch + (12 + k * step if len(items) > 1 else w / 2)
                x_of[(c, link)] = x
        arcs, low = [], 0
        for (a, b), lines in links.items():
            xa, xb = x_of[(a, (a, b))], x_of[(b, (a, b))]
            lift = 34 + 30 * abs(pos[b] - pos[a])
            above = pos[b] > pos[a]
            y = top if above else top + h
            cy = y - lift if above else y + lift
            low = low if above else max(low, lift)
            n = len(set(line.split(":", 1)[0] for line in lines))
            arcs.append({"from": a, "to": b, "above": above, "events": n, "lines": lines, "thin": n < min_events,
                         "d": f"M{xa:g},{y:g} C{xa:g},{cy:g} {xb:g},{cy:g} {xb:g},{y:g}",
                         "lx": (xa + xb) / 2, "ly": (y + 3 * cy) / 4 + (-4 if above else 12),
                         "width": round(1.2 + min(7.0, n ** 0.5 * 1.4), 1)})
        return {"boxes": boxes, "arcs": arcs, "w": left * 2 + (len(boxes) - 1) * pitch + w, "h": top + h + low + 20,
                "min_events": min_events, "thin": sum(1 for x in arcs if x["thin"]), "side": self.side_map(links, pos),
                "no_links": not links}      # said above the map (review 2026-12-17, empty chapter map)

    SIDE_ROW, SIDE_WIDTH, SIDE_BOW = 32, 200, 180

    def chapter_graph_source(self) -> str:
        return chapter_graph_dot(self.data, self.lang)

    def side_map(self, links: dict, pos: dict) -> dict:
        """The same arcs in a strip left of the chapters table, one table row per chapter (review 2026-12-14, chapter
        map beside the table, D1-D3). An arc runs from the producing chapter's row to the reading chapter's row and
        bows left, farther for a farther chapter but slowly (log) and never more than the limit; one to an earlier
        chapter is dashed. Ends are spread over the row's height, nearest above/below, so nested arcs do not cross."""
        rh, width, min_events = self.SIDE_ROW, self.SIDE_WIDTH, self.data.get("chapterMapMinEvents", 3)
        ends: dict[str, list[tuple[int, tuple[str, str]]]] = {}
        for a, b in links:
            ends.setdefault(a, []).append((pos[b] - pos[a], (a, b)))
            ends.setdefault(b, []).append((pos[a] - pos[b], (a, b)))
        y_of = {}
        for c, items in ends.items():
            items.sort(key=lambda item: item[0])
            step = (rh - 12) / max(1, len(items) - 1)
            for k, (_, link) in enumerate(items):
                y_of[(c, link)] = pos[c] * rh + (6 + k * step if len(items) > 1 else rh / 2)
        arcs = []
        for (a, b), lines in links.items():
            ya, yb, x = y_of[(a, (a, b))], y_of[(b, (a, b))], width - 2
            bow = round(min(self.SIDE_BOW, 20 + 40 * math.log2(1 + abs(pos[b] - pos[a]))))
            n = len(set(line.split(":", 1)[0] for line in lines))
            arcs.append({"from": a, "to": b, "later": pos[b] > pos[a], "events": n, "lines": lines,
                         "thin": n < min_events, "bow": bow,
                         "d": f"M{x:g},{ya:g} C{x - bow:g},{ya:g} {x - bow:g},{yb:g} {x:g},{yb:g}",
                         "lx": x - bow * 0.75 - 6, "ly": (ya + yb) / 2 + 4,
                         "width": round(1.2 + min(7.0, n ** 0.5 * 1.4), 1)})
        return {"arcs": arcs, "w": width, "h": rh * len(self.chapters), "row": rh}

    def index_rows(self) -> list[dict]:
        rows = []
        for c in self.chapters:
            ss = [self.slices[sid] for sid in c["slices"]]
            kinds = ("state-change", "state-view", "automation", "translation")
            rows.append({"id": c["id"], "title": c["title"], "slices": len(ss),
                         "later": sum(1 for s in ss if s.get("_later")),
                         "counts": [sum(s.get("type") == kind for s in ss) for kind in kinds],
                         "scenarios": sum(len(s.get("gwt") or []) + len(s.get("gt") or []) for s in ss)})
        return rows


def graphviz_available() -> bool:
    import diagrams
    return bool(diagrams.renderer("graphviz"))


def chapter_links(slices: dict) -> dict[tuple[str, str], list[str]]:
    """(producing chapter, reading chapter) → ``event: producer → reader`` lines: a chapter's read model reads an event
    another chapter produces first (review 2026-12-08, large chapters D3)."""
    producer = {}
    for s in slices.values():
        if s.get("type") != "state-view":
            for ev in s.get("events") or []:
                producer.setdefault(ev, s)
    links: dict[tuple[str, str], list[str]] = {}
    for s in slices.values():
        if s.get("type") != "state-view":
            continue
        for ev in s.get("events") or []:
            src = producer.get(ev)
            if src and src["_chapter"] != s["_chapter"]:
                links.setdefault((src["_chapter"], s["_chapter"]), []).append(f"{ev}: {src['id']} → {s['id']}")
    return links


def chapter_graph_dot(data: dict, lang: str = "en") -> str:
    """The chapters as a Graphviz graph (review 2026-12-14, chapter map beside the table, D5): an edge per chapter
    that reads another's events, thicker for more events. Edges to later chapters rank the graph, so producers sit
    above their readers; an edge to an earlier chapter is dashed and does not move the chapters; a thin edge (fewer
    than ``chapter_map_min_events`` events) is light. A chapter links to its timeline."""
    labels, min_events = LABELS.get(lang, LABELS["en"]), data.get("chapterMapMinEvents", 3)
    pos = {c["id"]: i for i, c in enumerate(data["chapters"])}

    def q(text) -> str:
        return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'

    out = ["digraph chapters {",
           '  graph [rankdir=TB, nodesep=0.35, ranksep=0.5, bgcolor="transparent", fontname="sans-serif"];',
           '  node [shape=box, style="rounded,filled", fontname="sans-serif", fontsize=11, margin="0.16,0.07"];',
           '  edge [fontname="sans-serif", fontsize=9, arrowsize=0.6];']
    for c in data["chapters"]:
        label = f"{c['title']}\\n{labels['n_slices'].format(n=len(c['slices']))}"
        out.append(f'  {q(c["id"])} [label="{label.replace(chr(34), chr(39))}", URL={q("#" + c["id"])}, '
                   f'tooltip={q(c["title"])}];')
    for (a, b), lines in chapter_links(data["slices"]).items():
        n = len(set(line.split(":", 1)[0] for line in lines))
        attrs = [f"label={q(n)}", f"penwidth={round(0.8 + min(5.0, n ** 0.5), 1)}",
                 f"tooltip={q(chr(10).join(lines))}", f'class="{"thin" if n < min_events else "full"}"']
        if pos[b] < pos[a]:
            attrs += ["style=dashed", "constraint=false"]
        out.append(f"  {q(a)} -> {q(b)} [{', '.join(attrs)}];")
    return "\n".join(out + ["}"]) + "\n"


def proposal_text(lines: list[str]) -> tuple[str, str]:
    """A decision body without the meeting assistant's keyword lines; its YAML change block separately."""
    text, change, in_src = [], [], False
    for line in lines:
        if re.match(r"^#\+begin_src\s+yaml\b", line, re.IGNORECASE):
            in_src = True
        elif in_src and re.match(r"^#\+end_src\b", line, re.IGNORECASE):
            in_src = False
        elif in_src:
            change.append(re.sub(r"^(\s*),", r"\1", line) if re.match(r"^\s*,", line) else line)
        elif re.match(r"^#\+(proposal|slice-hash|applied|apply-failed|superseded-by):", line):
            label = line[2:].split(":", 1)
            if label[0] in ("applied", "apply-failed", "superseded-by"):
                text.append(f"{label[0]}: {label[1].strip()}")
        else:
            text.append(re.sub(r"^(\s*),", r"\1", line) if re.match(r"^\s*,[*#a-zA-Z+-]", line) else line)
    return "\n".join(text).strip(), "\n".join(change).strip()


def mentions(scenario: dict, event: str) -> bool:
    then = scenario.get("then")
    items = list(scenario.get("given") or []) + (then if isinstance(then, list) else [])
    return any(isinstance(e, dict) and e.get("type") == event for e in items)


def bundle(name: str) -> Markup:
    """A vendored static file, inlined (``</`` is never present in these files; checked by the tests)."""
    return Markup((STATIC / name).read_text(encoding="utf-8"))


def render_page(data: dict, review: dict | None, *, lang: str, editable: bool = False, stream_url: str = "",
                review_panel: str = "", meeting: dict | None = None) -> str:
    view = View(data, review, editable=editable, lang=lang)
    return env.get_template("page.html").render(v=view, L=view.L, d=data, review=review, editable=editable,
                                                stream_url=stream_url, review_panel=Markup(review_panel),
                                                meeting=meeting,
                                                css=bundle("page.css"), basecoat=bundle("basecoat.css"),
                                                datastar=bundle("datastar.js"))


def render_detail(data: dict, review: dict | None, target: str, *, lang: str, editable: bool = False) -> str:
    """One detail panel for a route target (``node-id``, ``a~b`` arrow, or ``s:<slice>``); empty when unknown."""
    view = View(data, review, editable=editable, lang=lang)
    found = view.detail_for(target)
    if not found:
        return ""
    kind, context = found
    return env.get_template("details.html").module.detail(view, kind, context)


def render_model_fragments(data: dict, review: dict | None, *, lang: str, editable: bool = True) -> list[str]:
    """Everything that depends on the YAML model, each with its own id, for a morph patch after the model changes."""
    view = View(data, review, editable=editable, lang=lang)
    timeline = env.get_template("timeline.html").module
    requirements = env.get_template("requirements.html").module
    tests = env.get_template("tests.html").module
    return [str(timeline.canvas(view)), str(timeline.index(view)), str(timeline.search(view)),
            str(timeline.chapter_select(view)), str(timeline.arrows_switch(view)), str(env.get_template("screens.html").module.all(view)),
            str(requirements.toolbar(view)), str(requirements.panel(view)),
            str(tests.toolbar(view)), str(tests.panel(view))]


def render_chapter_graph(data: dict, root, lang: str) -> str:
    """The chapter graph fragment: the SVG Graphviz drew, or why it could not and the dot source (review 2026-12-14,
    D5). Rendered only when the viewer opens the Graph layout; the SVG is cached by its source."""
    import diagrams
    labels = LABELS.get(lang, LABELS["en"])
    shown = diagrams.render("graphviz", chapter_graph_dot(data, lang), root)
    if shown["svg"]:
        return f'<div id="chapter-graph-body">{shown["svg"]}</div>'
    return (f'<div id="chapter-graph-body"><div class="alert"><section>{escape(shown["error"])}</section></div>'
            f'<details><summary class="meta">{escape(labels["diagram_source"])}</summary>'
            f'<pre>{escape(shown["source"])}</pre></details></div>')


def render_review_body(data: dict, review: dict, *, lang: str, editable: bool = True) -> str:
    """The review panel's content (``#review-panel-body``), patched after every save and Org file change."""
    view = View(data, review, editable=editable, lang=lang)
    body = env.get_template("review.html").module.panel_body(view.L, view.review_view(), editable, data.get("diagram"))
    return f'<div id="review-panel-body">{body}</div>'


def render_question_lists(data: dict, review: dict, *, lang: str) -> str:
    """The open and closed questions, the content of ``#question-lists``: patched only when the reviewer switches tabs."""
    view = View(data, review, editable=True, lang=lang)
    return str(env.get_template("review.html").module.question_sections(view.L, view.review_view(), True))


def render_meeting_body(meeting: dict, *, lang: str) -> str:
    """The meeting panel's content (``#meeting-panel-body``): notice, consent, notes. Patched after every change."""
    L = LABELS.get(lang, LABELS["en"])
    return f'<div id="meeting-panel-body">{env.get_template("meeting.html").module.body(L, meeting)}</div>'


def render_meetings(texts: dict, route: str, *, lang: str, places: dict | None = None, current: str | None = None,
                    agent: dict | None = None, error: str = "") -> str:
    """The Meetings view for a route: the list (``!meetings``) or one meeting (``!meetings/<file>/<day>``), as
    ``#meetings-body`` (review 2026-12-16, meeting analysis, D2-D4)."""
    import analysis
    import meeting
    module = env.get_template("meetings.html").module
    L = LABELS.get(lang, LABELS["en"])
    parts = route.split("/", 2)
    if len(parts) == 3 and parts[1] and parts[2]:
        try:
            m = analysis.meeting_view(texts, parts[1], parts[2], places, current)
            return str(module.body(L, None, m, agent, error))
        except meeting.MeetingError as exc:
            error = error or str(exc).split(": ", 1)[-1]
    return str(module.body(L, analysis.past_meetings(texts), None, agent, error))


def render_notes_page(meeting: dict, *, lang: str) -> str:
    """Every note of the meeting, newest first, on its own page (review 2026-12-16, meeting board, D7)."""
    return env.get_template("notes.html").render(L=LABELS.get(lang, LABELS["en"]), lang=lang,
                                                 notes=list(reversed(meeting["notes"])), css=bundle("page.css"),
                                                 basecoat=bundle("basecoat.css"), datastar=bundle("datastar.js"))


def popup_key(item: dict) -> str:
    """An HTML id part and signal value for a pop-up: ``D3``, ``Q2``, ``file-review-2026-12-03-search``."""
    if item["kind"] == "review-file":
        return "file-" + re.sub(r"[^A-Za-z0-9_-]", "-", item["title"].removesuffix(".org"))
    return item["id"]


def render_popup(item: dict, *, lang: str) -> str:
    """One pop-up (review 2026-12-02, decision pop-up): prepended into #popups, or morphed when its decision changes."""
    L = LABELS.get(lang, LABELS["en"])
    kind, ref = item.get("origin") or ("file", "")
    origin = {"heard": L["popup_heard"], "notes": L["popup_from_notes"],
              "question-notes": L["popup_from_question_notes"], "import": L["popup_import"],
              "file": L["popup_file"], "browser": L["popup_browser"]}.get(kind, "").format(ref=ref)
    view = {**item, "key": popup_key(item), "origin_text": origin}
    return str(env.get_template("popups.html").module.popup(L, view))


def render_note_form(meeting: dict, *, lang: str) -> str:
    """A fresh note form, empty and focused after a note was added, enabled once consent is recorded.

    Sent with mode "replace": a morph would keep the text the browser already has in the textarea.
    """
    return str(env.get_template("meeting.html").module.note_form(LABELS.get(lang, LABELS["en"]), meeting, True))


def render_card_notes(data: dict, review: dict | None, *, lang: str) -> list[str]:
    """The notes lists of the screen pop-ups' discussions, patched after every change (slice panels re-fetch)."""
    view = View(data, review, editable=True, lang=lang)
    module = env.get_template("meeting.html").module
    result = []
    for s in data.get("screenViews") or []:
        d = view.discussion("screen", s["name"])
        if d is not None:
            result.append(str(module.card_notes(view.L, d, card_key({"screen": s["name"]}))))
    return result


def render_card_form(data: dict, review: dict | None, about: dict, *, lang: str) -> str:
    """A fresh, empty Discuss form for one card, after its note was added."""
    view = View(data, review, editable=True, lang=lang)
    kind, name = next(iter(about.items()))
    return str(env.get_template("meeting.html").module.card_form(view.L, view.discussion(kind, name), card_key(about)))
