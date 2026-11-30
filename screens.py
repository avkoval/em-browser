"""Screens: a pop-up per screen with a PlantUML Salt mockup or a sketch drawn from the model (chapter `screens`;
review 2026-11-30, D7–D10).

A screen is shared by slices, so its description lives in the model's top-level ``screens:`` section::

    screens:
      catalogue:
        mockup: |                 # PlantUML Salt; the same text renders in Org (#+begin_src plantuml)
          @startsalt
          ...
        mockup_file: screens/catalogue.puml   # or a file inside the project
        image: https://…          # optional link

Mockups are rendered by the local ``plantuml`` only (never a server on the network), cached by the hash of their text
in ``.em-browser/cache/mockups/``, cleaned of scripts and outside links, and stopped after 10 s.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

TIMEOUT = 10.0
NOT_FOUND = "PlantUML not found (Arch: pacman -S plantuml)"


def plantuml() -> str | None:
    return os.environ.get("EM_BROWSER_PLANTUML") or shutil.which("plantuml")


def clean_svg(svg: str) -> str:
    """The SVG without anything that could run or reach out: scripts, event handlers, foreignObject, outside links."""
    svg = re.sub(r"<\?xml.*?\?>|<!DOCTYPE[^>]*>|<\?plantuml.*?\?>|<!--.*?-->", "", svg, flags=re.DOTALL)
    svg = re.sub(r"<script\b.*?</script\s*>|<script\b[^>]*/>", "", svg, flags=re.DOTALL | re.IGNORECASE)
    svg = re.sub(r"<foreignObject\b.*?</foreignObject\s*>", "", svg, flags=re.DOTALL | re.IGNORECASE)
    svg = re.sub(r"\son[a-zA-Z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", svg)
    svg = re.sub(r"\s(?:xlink:)?href\s*=\s*(\"(?!#)[^\"]*\"|'(?!#)[^']*')", "", svg)
    return svg.strip()


def render(text: str, root: Path | None) -> dict:
    """A mockup as SVG: ``{svg, source, error, cached}``; on failure ``svg`` is None and the source is shown."""
    source = text.strip("\n")
    result = {"svg": None, "source": source, "error": None, "cached": False}
    cache = None
    if root is not None:
        cache = Path(root) / ".em-browser" / "cache" / "mockups"
        cached = cache / f"{hashlib.sha256(source.encode()).hexdigest()}.svg"
        if cached.exists():
            return {**result, "svg": cached.read_text(encoding="utf-8"), "cached": True}
    command = plantuml()
    if not command:
        return {**result, "error": NOT_FOUND}
    try:
        run = subprocess.run([command, "-tsvg", "-pipe"], input=source + "\n", capture_output=True, text=True,
                             timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return {**result, "error": f"PlantUML took longer than {TIMEOUT:g} s"}
    except OSError as exc:
        return {**result, "error": f"PlantUML could not be started: {exc}"}
    if run.returncode != 0 or "<svg" not in run.stdout:
        first = next((line.strip() for line in run.stderr.splitlines() if line.strip()
                      and not line.strip().startswith("at ")), f"exit code {run.returncode}")
        return {**result, "error": f"PlantUML could not read the mockup: {first}"}
    svg = clean_svg(run.stdout)
    if cache is not None:
        from server_control import state_dir
        state_dir(root)
        cache.mkdir(parents=True, exist_ok=True)
        (cache / f"{hashlib.sha256(source.encode()).hexdigest()}.svg").write_text(svg, encoding="utf-8")
    return {**result, "svg": svg}


def mockup_text(entry: dict, model_dir: Path, root: Path | None) -> tuple[str | None, str | None]:
    """The mockup of a ``screens:`` entry, inline or from ``mockup_file`` inside the project; (text, error)."""
    if isinstance(entry.get("mockup"), str) and entry["mockup"].strip():
        return entry["mockup"], None
    if isinstance(entry.get("mockup_file"), str):
        import em_browser
        try:
            path = em_browser.confine(model_dir / entry["mockup_file"], root)
            return path.read_text(encoding="utf-8"), None
        except em_browser.OutsideProject:
            return None, f"outside project: {entry['mockup_file']}"
        except OSError as exc:
            return None, f"mockup file not readable: {exc}"
    return None, None


def _kind(value) -> str:
    if isinstance(value, bool):
        return "checkbox"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, (datetime.date, datetime.datetime)):
        return "date"
    if isinstance(value, list):
        return "list"
    return "text"


def _show(value) -> str:
    if isinstance(value, list):
        return ", ".join(_show(v) for v in value)
    if isinstance(value, bool) or value is None:
        return {True: "yes", False: "no", None: "—"}[value]
    return str(value)


def sketch(sends: list[dict], shows: list[dict], slices: dict) -> dict:
    """D10: forms for the commands a screen sends, tables or lists for the read models it shows."""
    forms = []
    for send in sends:
        fields: dict[str, str] = {}
        for s in slices.values():
            if s.get("command") != send["command"]:
                continue
            for sc in s.get("gwt") or []:
                when = sc.get("when")
                if isinstance(when, dict) and when.get("type") == send["command"]:
                    for key, value in when.items():
                        if key != "type":
                            fields.setdefault(str(key), _kind(value))
        forms.append({"command": send["command"], "button": humanize(send["command"]),
                      "inputs": [{"name": k, "kind": v} for k, v in fields.items()]})
    views = []
    for show in shows:
        example = next((sc.get("then") for s in slices.values() if s.get("read_model") == show["read_model"]
                        for sc in s.get("gt") or [] if sc.get("then") is not None), None)
        view = {"read_model": show["read_model"], "kind": "table", "columns": [], "rows": []}
        if isinstance(example, dict):
            nested = [v for v in example.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
            if len(example) == 1 and nested:
                records = nested[0]
                view["columns"] = list(dict.fromkeys(k for r in records for k in r if k != "type"))
                view["rows"] = [[_show(r.get(c)) for c in view["columns"]] for r in records]
            elif len(example) == 1 and isinstance(next(iter(example.values())), list):
                view.update(kind="list", columns=[next(iter(example))], rows=[[_show(v)]
                                                                               for v in next(iter(example.values()))])
            else:
                view["columns"] = list(example)
                view["rows"] = [[_show(example[c]) for c in view["columns"]]]
        elif isinstance(example, list):
            view.update(kind="list", columns=[show["read_model"]], rows=[[_show(v)] for v in example])
        views.append(view)
    return {"forms": forms, "views": views}


def humanize(name: str) -> str:
    return " ".join(w[:1].upper() + w[1:] for w in re.split(r"[/\-_\s]+", str(name)) if w)


def views(data: dict, root: Path | None) -> list[dict]:
    """Every screen of the model, with what it sends and shows, its mockup (rendered), proposal and sketch."""
    slices = data["slices"]
    section = data.get("screensSection") or {}
    proposed = data.get("proposedScreens") or {}
    names = list(dict.fromkeys([s["screen"] for s in slices.values() if s.get("screen")] + list(section)))
    model_dir = Path(data.get("modelDir") or ".")
    result = []
    for name in names:
        users = [s for s in slices.values() if s.get("screen") == name]
        sends = [{"command": s["command"], "slice": s["id"]} for s in users
                 if s.get("command") and s.get("type") != "state-view"]
        shows = [{"read_model": s["read_model"], "slice": s["id"]} for s in users
                 if s.get("read_model") and s.get("type") == "state-view"]
        entry = section.get(name) if isinstance(section.get(name), dict) else {}
        image = entry.get("image") or next((s.get("screen_image") for s in users if s.get("screen_image")), None)
        image = image if isinstance(image, str) and re.match(r"https?://", image) else None
        text, error = mockup_text(entry, model_dir, root)
        mockup = render(text, root) if text else ({"svg": None, "source": "", "error": error, "cached": False}
                                                  if error else None)
        proposal = None
        if name in proposed and isinstance(proposed[name].get("mockup"), str):
            proposal = {"by": proposed[name]["by"], **render(proposed[name]["mockup"], root)}
        tabs = (["proposed"] if proposal else []) + (["mockup"] if mockup else []) + ["sketch"]
        result.append({"name": name, "target": f"screen:{name}", "chapter": users[0]["_chapter"] if users else None,
                       "channels": list(dict.fromkeys(c for s in users for c in s.get("channels") or [])),
                       "sends": sends, "shows": shows, "image": image, "mockup": mockup, "proposal": proposal,
                       "sketch": sketch(sends, shows, slices), "tabs": tabs})
    return result
