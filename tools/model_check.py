"""Model check: every scenario of the model has a test named after it.

    uv run python tools/model_check.py [--chapter meeting] [--model examples/em-browser/event-model.yaml]

A scenario "a reason is required" is covered by a test function ``test_a_reason_is_required`` in any ``test_*.py`` at
the repository root. Prints one line per slice (✓ or the missing scenarios); exit 1 when a checked slice has gaps.
"""

import argparse
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def slug(name: str) -> str:
    return "test_" + re.sub(r"[^a-z0-9]+", "_", name.lower().replace("'", "")).strip("_")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", default=str(ROOT / "examples" / "em-browser" / "event-model.yaml"))
    ap.add_argument("--chapter", action="append", help="check only these chapters (repeatable)")
    a = ap.parse_args(argv)
    tests = set()
    for path in ROOT.glob("test_*.py"):
        tests.update(re.findall(r"^\s*def (test_\w+)\(", path.read_text(encoding="utf-8"), re.MULTILINE))
    gaps = 0
    for s in yaml.safe_load(Path(a.model).read_text(encoding="utf-8"))["slices"]:
        if a.chapter and s.get("chapter") not in a.chapter:
            continue
        missing = [sc["name"] for sc in (s.get("gwt") or []) + (s.get("gt") or []) if slug(sc["name"]) not in tests]
        gaps += bool(missing)
        print(f"{'✓' if not missing else '✗'} {s['id']}" + "".join(f"\n    missing: {m}" for m in missing))
    return 1 if gaps else 0


if __name__ == "__main__":
    sys.exit(main())
