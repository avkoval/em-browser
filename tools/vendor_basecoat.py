"""Vendor the Basecoat rules em-browser uses into em_browser_ui/static/basecoat.css.

Basecoat's CDN build is a whole compiled Tailwind v4 stylesheet (~295 KB, with a global reset). The generated page
inlines its CSS into every offline file, so this keeps only:

- the shadcn theme tokens (``:root`` / ``.dark`` with ``--background``, ``--primary`` …);
- component rules whose selectors start with one of COMPONENTS (with their @media / @supports wrappers);
  for ``.input`` only the plain checkbox;
- the Tailwind theme variables and ``@property`` registrations those rules use, followed transitively.

Usage (pinned version; needs network once):

    uv run --no-project --with tinycss2 python tools/vendor_basecoat.py 1.3.0
"""

from __future__ import annotations

import re
import sys
import urllib.request
from pathlib import Path

import tinycss2

COMPONENTS = ("btn", "button-group", "badge", "tabs", "textarea", "input", "alert")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "em_browser_ui" / "static" / "basecoat.css"
NAMES = "|".join(re.escape(c) for c in COMPONENTS)
SUBJECT = re.compile(rf"(?:^|[,(\s>])\.(?:{NAMES})(?![\w-])")
VAR = re.compile(r"var\(\s*(--[\w-]+)")


def wanted(selector: str) -> bool:
    """A component rule we use. ``.input`` styles every input type; only its plain checkbox is used here."""
    names = set(re.findall(rf"\.({NAMES})(?![\w-])", selector))
    if names == {"input"}:
        return "type=checkbox" in selector and "role=switch" not in selector
    return bool(names) and bool(SUBJECT.search(selector))


def blocks(rules, wrappers=()):
    """Yield (wrappers, rule) for every qualified rule, keeping the @layer/@media/@supports chain around it."""
    for rule in rules:
        if rule.type == "qualified-rule":
            yield wrappers, rule
        elif rule.type == "at-rule" and rule.content is not None and rule.at_keyword in ("layer", "media", "supports",
                                                                                          "container"):
            inner = tinycss2.parse_blocks_contents(rule.content, skip_whitespace=True, skip_comments=True)
            prelude = tinycss2.serialize(rule.prelude).strip()
            yield from blocks(inner, wrappers + (f"@{rule.at_keyword} {prelude}",))


def declarations(rule) -> dict[str, str]:
    result = {}
    for decl in tinycss2.parse_blocks_contents(rule.content, skip_whitespace=True, skip_comments=True):
        if decl.type == "declaration":
            result[decl.name if decl.name.startswith("--") else decl.lower_name] = tinycss2.serialize(decl.value).strip()
    return result


def main(version: str) -> None:
    url = f"https://cdn.jsdelivr.net/npm/basecoat-css@{version}/dist/basecoat.cdn.min.css"
    css = urllib.request.urlopen(url, timeout=30).read().decode()
    sheet = tinycss2.parse_stylesheet(css, skip_whitespace=True, skip_comments=True)

    theme_vars: dict[str, str] = {}          # --name: value, from @layer theme :root
    tokens: list[tuple[tuple, object]] = []  # shadcn token rules (:root/.dark defining --background …)
    kept: list[tuple[tuple, object]] = []
    properties = {}                          # --tw-*: @property rule text
    for rule in sheet:
        if rule.type == "at-rule" and rule.at_keyword == "property":
            properties[tinycss2.serialize(rule.prelude).strip()] = tinycss2.serialize([rule])
    for wrappers, rule in blocks(sheet):
        selector = tinycss2.serialize(rule.prelude).strip()
        decls = declarations(rule)
        if wrappers[:1] == ("@layer theme",):
            theme_vars.update({k: v for k, v in decls.items() if k.startswith("--")})
        elif "--background" in decls or "--primary" in decls:
            tokens.append((wrappers, rule))
        elif wrappers[:1] == ("@layer components",) and wanted(selector):
            kept.append((wrappers, rule))

    # Theme variables and @property registrations the kept rules need, followed through var() chains.
    used, queue = set(), [tinycss2.serialize(r.content) for _, r in kept + tokens]
    while queue:
        for name in VAR.findall(queue.pop()):
            if name not in used:
                used.add(name)
                if name in theme_vars:
                    queue.append(theme_vars[name])

    def emit(items):
        out = []
        for wrappers, rule in items:
            text = tinycss2.serialize([rule]).strip()
            for wrapper in reversed(wrappers):
                text = f"{wrapper}{{{text}}}"
            out.append(text)
        return out

    theme = ";".join(f"{name}:{theme_vars[name]}" for name in sorted(used) if name in theme_vars)
    parts = [
        f"/*! Basecoat {version} (MIT, https://basecoatui.com) — subset vendored by tools/vendor_basecoat.py:",
        f"    components {', '.join(COMPONENTS)}; shadcn tokens; the theme variables they use. No global reset. */",
        "@layer theme,base,components;",
        f"@layer theme{{:root,:host{{{theme}}}}}",
        *emit(tokens),
        *emit(kept),
        *(properties[name] for name in sorted(properties) if name in used),
    ]
    OUT.write_text("\n".join(parts) + "\n", encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {OUT.stat().st_size} bytes, {len(kept)} component rules, {len(tokens)} token "
          f"rules, {sum(1 for n in used if n in theme_vars)} theme variables")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "1.3.0")
