"""Test cases for QA (review 2026-12-23): business requirement <-> card + scenario <-> test case.

``test-cases.yaml`` next to the model is the source; an agent writes it with ``em-browser tests MODEL --write``. The
functions above "the command line" take texts and data and return texts and data; only the command line touches files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import yaml

from meeting import MeetingError, secret_in

FILE_NAME = "test-cases.yaml"
HEADER = "# Test cases for QA. Written by `em-browser tests MODEL --write`, which gives the numbers and fingerprints.\n"
EMPTY = {"next": 1, "cases": [], "automated_only": []}


def file_of(model_path: Path) -> Path:
    return model_path.with_name(FILE_NAME)


def scenarios(slice_: dict) -> dict[str, dict]:
    return {str(sc.get("name")): sc for key in ("gwt", "gt") for sc in slice_.get(key) or [] if isinstance(sc, dict)}


def fingerprint(scenario: dict) -> str:
    return hashlib.sha256(json.dumps(scenario, sort_keys=True, default=str).encode()).hexdigest()[:12]


# --- reading ------------------------------------------------------------------------------------------------------

def _invalid(message: str) -> MeetingError:
    return MeetingError("invalid", message)


def _fields(value, what: str, allowed: tuple) -> dict:
    if not isinstance(value, dict):
        raise _invalid(f"{what} is a map of {', '.join(allowed)}")
    if unknown := sorted(set(map(str, value)) - set(allowed)):
        raise _invalid(f"{what} has unknown keys: {', '.join(unknown)}")
    return value


def _items(value, what: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise _invalid(f"{what} is a list")
    return value


def _text(value, what: str) -> str:
    text = "" if value is None or isinstance(value, (dict, list)) else str(value).strip()
    if not text:
        raise _invalid(what)
    return text


def _checks(value, what: str) -> dict[str, list[str]]:
    if not isinstance(value or {}, dict):
        raise _invalid(f"{what}: checks is a map of card: [scenario names]")
    return {str(sid): [_text(name, f"{what}: a scenario has no name") for name in _items(names, f"{what}: checks.{sid}")]
            for sid, names in (value or {}).items()}


def _basis(value, what: str) -> dict[str, str]:
    """Why one test case exists: its cards' requirements cannot say which of them justifies it."""
    value = _fields(value, f"{what}: basis", ("why", "source", "question"))
    return {"why": _text(value.get("why"), f"{what}: basis does not say why the test case exists"),
            **{key: _text(value[key], f"{what}: basis.{key} is empty or not a text") for key in ("source", "question")
               if value.get(key) is not None}}


def _case(value) -> dict:
    """One test case as clean text, or MeetingError(invalid) naming what is wrong with it."""
    value = _fields(value, "a test case", ("id", "title", "basis", "before", "steps", "fingerprints"))
    title = _text(value.get("title"), "a test case has no title")
    steps = []
    for n, raw in enumerate(_items(value.get("steps"), f"{title}: steps"), 1):
        what = f"{title}, step {n}"
        step = _fields(raw, what, ("do", "expect", "checks"))
        clean = {"do": _text(step.get("do"), f"{what} says nothing to do"),
                 "expect": _text(step.get("expect"), f"{what} has no expected result")}
        if checks := _checks(step.get("checks"), what):
            clean["checks"] = checks
        steps.append(clean)
    case = {"id": str(value["id"])} if value.get("id") else {}
    before = [_text(b, f"{title}: before has an empty line") for b in _items(value.get("before"), f"{title}: before")]
    case["title"] = title
    if value.get("basis") is not None:
        case["basis"] = _basis(value["basis"], title)
    case.update(before=before, steps=steps)
    if not checked(case):
        raise _invalid(f"{title} checks no scenario")
    if value.get("fingerprints") is not None:
        case["fingerprints"] = _fields(value["fingerprints"], f"{title}: fingerprints", tuple(map(str, value["fingerprints"])))
    return case


def _automated(value) -> dict:
    value = _fields(value, "an automated_only entry", ("slice", "scenario", "reason"))
    return {key: _text(value.get(key), f"automated_only: {key} is missing") for key in ("slice", "scenario", "reason")}


def checked(case: dict) -> list[tuple[str, str]]:
    """The (card, scenario) pairs a test case checks, once each, in step order."""
    return list(dict.fromkeys((sid, name) for step in case["steps"]
                              for sid, names in (step.get("checks") or {}).items() for name in names))


def _load(text: str, what: str) -> dict:
    from em_browser import Loader
    try:
        return yaml.load(text, Loader) or {}
    except yaml.YAMLError as exc:
        raise _invalid(f"{what} cannot be read: {exc}") from exc


def parse(text: str) -> dict:
    """``test-cases.yaml`` as clean data; MeetingError(invalid) when it is not a test cases file."""
    data = _fields(_load(text, FILE_NAME), FILE_NAME, tuple(EMPTY))
    cases = [_case(c) for c in _items(data.get("cases"), "cases")]
    ids = [c.get("id") for c in cases]
    if None in ids or len(set(ids)) != len(ids):
        raise _invalid(f"{FILE_NAME}: every test case needs its own id")
    used = [int(i[3:]) for i in ids if i.startswith("TC-") and i[3:].isdecimal()]
    following = data.get("next")
    return {"next": max([following if isinstance(following, int) else 1, *(n + 1 for n in used)]), "cases": cases,
            "automated_only": [_automated(a) for a in _items(data.get("automated_only"), "automated_only")]}


# --- write-test-cases ---------------------------------------------------------------------------------------------

def write(text: str, change_text: str, slices: dict) -> tuple[str, list[dict]]:
    """The new ``test-cases.yaml`` and the events; a refusal (MeetingError) means nothing is written."""
    if kind := secret_in(change_text):
        raise MeetingError("secret", f"the test cases contain {kind}")
    change = _fields(_load(change_text, "the change"), "the change", ("cases", "remove", "automated_only"))
    current = parse(text)
    cases, following, events = {c["id"]: c for c in current["cases"]}, current["next"], []

    def known(sid: str, name: str) -> dict:
        if sid not in slices or name not in (found := scenarios(slices[sid])):
            raise MeetingError("not-found", f"the model has no scenario {name!r} on card {sid}")
        return found[name]

    for case_id in map(str, _items(change.get("remove"), "remove")):
        if cases.pop(case_id, None) is None:
            raise MeetingError("not-found", f"no test case {case_id}")
        events.append({"type": "test/case-removed", "case": case_id})
    for raw in _items(change.get("cases"), "cases"):
        case = _case(raw)
        case_id = case.pop("id", None)
        if case_id is not None and case_id not in cases:
            raise MeetingError("not-found", f"no test case {case_id}; leave id out for a new one")
        replaced = case_id is not None
        if not replaced:
            case_id, following = f"TC-{following}", following + 1
        prints: dict = {}
        for sid, name in checked(case):
            prints.setdefault(sid, {})[name] = fingerprint(known(sid, name))
        cases[case_id] = {"id": case_id, **case, "fingerprints": prints}
        events.append({"type": "test/case-written", "case": case_id, "title": case["title"], "replaced": replaced})
    covered = {pair: case_id for case_id, case in cases.items() for pair in checked(case)}
    automated = {(a["slice"], a["scenario"]): a for a in current["automated_only"]
                 if (a["slice"], a["scenario"]) not in covered}      # a test case took it over
    for entry in map(_automated, _items(change.get("automated_only"), "automated_only")):
        pair = entry["slice"], entry["scenario"]
        known(*pair)
        if pair in covered:
            raise MeetingError("conflict", f"{covered[pair]} already checks {pair[1]!r} on card {pair[0]}")
        automated[pair] = entry
        events.append({"type": "test/scenario-marked-automated-only", **entry})
    if not events:
        raise _invalid("nothing to write: give cases, remove or automated_only")
    data = {"next": following, "cases": list(cases.values()), "automated_only": list(automated.values())}
    return HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120), events


# --- the read model: the page, the workbook and the agent's list ----------------------------------------------------

def view(tests: dict, slices: dict, reqs: dict) -> dict:
    """Test cases joined with the model: each case's cards, requirements and changed scenarios, in the order of the
    model; the cases per scenario; and the traceability gaps."""
    order = {sid: n for n, sid in enumerate(slices)}
    register = {code: n for n, code in enumerate(reqs)}
    by_scenario: dict[tuple[str, str], list[str]] = {}
    cases, missing, outdated = [], [], []
    for case in sorted(tests["cases"], key=lambda c: min(order.get(sid, len(order)) for sid, _ in checked(c))):
        changed = []
        for sid, name in checked(case):
            found = scenarios(slices[sid]).get(name) if sid in slices else None
            pair = {"case": case["id"], "slice": sid, "scenario": name}
            if found is None:
                missing.append(pair)
            elif ((case.get("fingerprints") or {}).get(sid) or {}).get(name) != fingerprint(found):
                outdated.append(pair)
            else:
                pair = None
            if pair:
                changed.append(pair)
            by_scenario.setdefault((sid, name), []).append(case["id"])
        cards = [sid for sid in dict.fromkeys(sid for sid, _ in checked(case)) if sid in slices]
        cases.append({**case, "cards": cards, "changed": changed,
                      "chapters": list(dict.fromkeys(slices[sid]["_chapter"] for sid in cards)),
                      "requirements": sorted(dict.fromkeys(code for sid in cards for code in slices[sid]["_req"]),
                                             key=lambda code: register.get(code, len(register)))})
    reasons = {(a["slice"], a["scenario"]): a["reason"] for a in tests["automated_only"]}
    # a card for later is not built, and a proposed one is not in the model yet: neither needs a test case
    due = {sid: s for sid, s in slices.items()
           if not s["_later"] and (s.get("_proposal") or {}).get("kind") != "proposed"}
    coverage = [{"slice": sid, "scenario": name, "req": list(s["_req"]), "chapter": s["_chapter"],
                 "cases": by_scenario.get((sid, name), []), "reason": reasons.get((sid, name))}
                for sid, s in due.items() for name in scenarios(s)]
    linked = {code for s in slices.values() for code in s["_req"]}
    return {"cases": cases, "by_scenario": by_scenario, "coverage": coverage, "gaps": {
        "not_covered": [{k: c[k] for k in ("slice", "scenario", "req")} for c in coverage
                        if not c["cases"] and not c["reason"]],
        "outdated": outdated, "scenario_missing": missing,
        "repeated": [{"slice": c["slice"], "scenario": c["scenario"], "cases": c["cases"]} for c in coverage
                     if len(c["cases"]) > 1],
        "requirements_without_cards": [code for code in reqs if code not in linked],
        "cards_without_requirement": [sid for sid, s in due.items() if reqs and not s["_req"]]}}


# --- the command line ---------------------------------------------------------------------------------------------

def _print_gaps(gaps: dict) -> None:
    for kind, found in gaps.items():
        print(f"{kind.replace('_', ' ')}: {len(found)}")
        for item in found:
            print("  " + (item if isinstance(item, str) else " · ".join(
                ", ".join(v) if isinstance(v, list) else v for v in item.values() if v)))


def cli(argv: list[str]) -> int:
    """``em-browser tests``: what is missing between requirements, cards and test cases; write cases; export them."""
    import em_browser
    from review_editor import atomic_write, file_lock
    ap = argparse.ArgumentParser(prog="em-browser tests", description=cli.__doc__)
    ap.add_argument("model", nargs="?", help="path to event-model.yaml (default: found as for `em-browser review`)")
    do = ap.add_mutually_exclusive_group(required=True)
    do.add_argument("--todo", action="store_true", help="list the gaps an agent should close")
    do.add_argument("--write", metavar="FILE", help="write test cases from a YAML file in the project (- reads stdin)")
    do.add_argument("--export-xlsx", nargs="?", const="", metavar="FILE",
                    help="export test cases and coverage (default: test-cases.xlsx beside the model)")
    ap.add_argument("--json", action="store_true", help="print the gaps or the events as JSON")
    ap.add_argument("-c", "--config", help="config file (default: em-browser.yaml next to the model, if present)")
    ap.add_argument("--root", help=em_browser.ROOT_HELP)
    a = ap.parse_args(argv)
    model_path = em_browser.model_or_default(a.model, ap)
    try:
        cfg, base = em_browser.load_config(model_path, a.config, a.root)
        root, lang = cfg["_root"], cfg.get("lang") or "en"
        path = em_browser.confine(file_of(model_path), root)
        data = em_browser.build_model_data(model_path, cfg, base, lang)
        if a.write:
            change = sys.stdin.read() if a.write == "-" else em_browser.confine(
                Path(a.write).expanduser(), root).read_text(encoding="utf-8")
            with file_lock(path):
                text, events = write(path.read_text(encoding="utf-8") if path.exists() else "", change, data["slices"])
                atomic_write(path, text)
            print(json.dumps(events, ensure_ascii=False, indent=2) if a.json else "\n".join(
                " · ".join(str(v) for k, v in e.items() if k != "replaced") for e in events))
            return 0
        if path.exists() and data["tests"] is None:
            raise _invalid(next(w for w in data["modelWarnings"] if FILE_NAME in w))
        if a.todo:
            gaps = (data["tests"] or view(EMPTY, data["slices"], data["reqs"]))["gaps"]
            if a.json:
                print(json.dumps(gaps, ensure_ascii=False, indent=2))
            else:
                _print_gaps(gaps)
            return 0
        from review_export import tests_workbook_bytes
        if data["tests"] is None:
            raise MeetingError("not-found", f"no {FILE_NAME} next to the model")
        output = em_browser.confine(Path(a.export_xlsx).expanduser() if a.export_xlsx else path.with_suffix(".xlsx"), root)
        if output.suffix.lower() != ".xlsx":
            raise _invalid("the workbook output must be an .xlsx file")
        output.write_bytes(tests_workbook_bytes(data, lang))
        print(output)
        return 0
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
