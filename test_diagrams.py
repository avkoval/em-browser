"""Diagrams next to the event model (review examples/em-browser/review-2026-12-03-diagrams.org; chapter `diagrams` and
a scenario on submit-proposal). One test per model scenario, named after it.

The renderers are fakes (one small script answering as plantuml, d2, dot, mmdc or drawio), so the tests do not depend
on what is installed; RealTools at the end renders with the real ones when they are there.
"""

import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import diagrams
import em_browser
import meeting
from em_browser_ui import render_detail

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "examples" / "library" / "event-model.yaml"

FAKE = r'''#!{python}
import json, os, pathlib, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(os.environ["FAKE_DIAGRAM_LOG"], "a") as log:
    log.write(json.dumps([name] + args) + "\n")
if args and args[0] in ("--version", "-version", "-V"):
    print(name + " version 9.8.7")
    sys.exit(0)
svg = lambda text: '<svg xmlns="http://www.w3.org/2000/svg"><text>%s:%d</text><script>alert(1)</script></svg>' % (name, len(text))
if name in ("drawio", "mmdc"):
    out = args[args.index("-o") + 1]
    src = args[-1] if name == "drawio" else args[args.index("-i") + 1]
    text = pathlib.Path(src).read_text()
    pathlib.Path(out).write_text('<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div>%s label</div>'
                                 '<iframe src="https://x.example"></iframe></foreignObject><script>x</script></svg>' % name)
elif name == "plantuml" and args[0] == "-tsvg" and args[1:2] != ["-pipe"]:
    for file in args[1:]:
        pathlib.Path(file).with_suffix(".svg").write_text(svg(pathlib.Path(file).read_text()))
else:
    text = sys.stdin.read()
    if "SYNTAX ERROR" in text:
        print("Syntax error in line 2", file=sys.stderr)
        sys.exit(1)
    print(svg(text))
'''


class Fakes:
    """Fake renderers on EM_BROWSER_<TOOL>; ``missing`` names tools that are not installed."""

    def __init__(self, testcase, missing=(), derived=True):
        folder = Path(tempfile.mkdtemp())
        testcase.addCleanup(shutil.rmtree, folder, True)
        self.log = folder / "calls.jsonl"
        env = {"FAKE_DIAGRAM_LOG": str(self.log), "EM_BROWSER_DERIVED_DIAGRAMS": "1" if derived else "0"}
        for tool in ("plantuml", "d2", "dot", "mmdc", "drawio"):
            exe = folder / tool
            exe.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
            exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
            env[f"EM_BROWSER_{tool.upper()}"] = "" if tool in missing else str(exe)
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        testcase.addCleanup(patcher.stop)
        diagrams._versions.clear()
        testcase.addCleanup(diagrams._versions.clear)

    def calls(self):
        return [json.loads(l) for l in self.log.read_text().splitlines()] if self.log.exists() else []


def project(testcase, section="", files=None, model=None):
    directory = tempfile.TemporaryDirectory()
    testcase.addCleanup(directory.cleanup)
    root = Path(directory.name)
    (root / ".git").mkdir()
    (root / "model").mkdir()
    text = (model or LIBRARY.read_text(encoding="utf-8"))
    if section:
        text = text.replace("slices:\n", section + "\nslices:\n", 1)
    (root / "model" / "event-model.yaml").write_text(text, encoding="utf-8")
    for name, content in (files or {}).items():
        (root / "model" / name).parent.mkdir(parents=True, exist_ok=True)
        (root / "model" / name).write_text(content, encoding="utf-8")
    return root / "model" / "event-model.yaml"


def data_of(model):
    cfg, base = em_browser.load_config(model, None)
    data = em_browser.build_model_data(model, cfg, base, "en")
    return em_browser.page_data(data, None, None, cfg["_root"])


def page_of(model):
    cfg, base = em_browser.load_config(model, None)
    return em_browser.build(model, cfg, base, "en")[0]


def attached(model):
    return {d["id"]: d for d in data_of(model)["diagramViews"]["attached"]}


C4 = """diagrams:
  lending-c4:
    title: Lending containers
    kind: c4
    file: diagrams/lending-c4.puml
    about: ['chapter:lending', 'slice:borrow-copy']
"""


class ShowAttachedDiagram(unittest.TestCase):
    def test_an_attached_diagram_is_rendered_and_listed_in_the_diagrams_view_and_on_the_cards_it_is_about(self):
        Fakes(self)
        model = project(self, C4, {"diagrams/lending-c4.puml": "@startuml\nLending -> DB\n@enduml\n"})
        data = data_of(model)
        d = data["diagramViews"]["attached"][0]
        self.assertEqual((d["title"], d["format"]), ("Lending containers", "plantuml"))
        self.assertIn("<text>plantuml:", d["rendered"]["svg"])
        self.assertNotIn("<script", d["rendered"]["svg"])
        page = page_of(model)
        self.assertIn('<a href="#!diagrams/lending-c4">Lending containers</a>', page)    # the Diagrams view
        self.assertIn("""data-class:open='$route == "!diagrams/lending-c4"'""", page)       # its pop-up, by URL
        self.assertIn('<a class="pill" href="#lending">', page)                            # the chapter it is about
        panel = render_detail(data, None, "s:borrow-copy", lang="en")
        self.assertIn('<a class="pill" href="#!diagrams/lending-c4">Lending containers</a>', panel)

    def test_a_d2_diagram_is_rendered_with_the_local_d2_like_a_plantuml_one_with_plantuml(self):
        fakes = Fakes(self, derived=False)
        model = project(self, """diagrams:
  lending-containers: {title: Lending containers, format: d2, source: "web -> lending: loan/start"}
""")
        d = attached(model)["lending-containers"]
        self.assertIn("<text>d2:", d["rendered"]["svg"])
        self.assertNotIn("<script", d["rendered"]["svg"])
        self.assertIn(["d2", "-", "-"], fakes.calls())

    def test_the_format_comes_from_the_file_extension_when_it_is_not_given(self):
        formats = {name: diagrams.format_of({"file": f"diagrams/x{ext}"})
                   for name, ext in [("a", ".puml"), ("b", ".d2"), ("c", ".dot"), ("d", ".mmd"), ("e", ".drawio")]}
        self.assertEqual(formats, {"a": "plantuml", "b": "d2", "c": "graphviz", "d": "mermaid", "e": "drawio"})
        self.assertEqual(diagrams.format_of({"file": "x.puml", "format": "d2"}), "d2")      # an explicit format wins
        sniffed = {text: diagrams.format_of({"source": text}) for text in
                   ("@startuml\nA -> B\n@enduml", "digraph G { a -> b }", "flowchart LR\n A-->B",
                    "<mxfile><diagram/></mxfile>", "web -> lending")}
        self.assertEqual(list(sniffed.values()), ["plantuml", "graphviz", "mermaid", "drawio", "d2"])

    def test_a_draw_io_file_is_rendered_with_the_local_draw_io_and_stays_editable_in_draw_io(self):
        fakes = Fakes(self, derived=False)
        model = project(self, "diagrams:\n  flow: {title: Lending flow, file: diagrams/lending.drawio}\n",
                        {"diagrams/lending.drawio": "<mxfile><diagram/></mxfile>"})
        d = attached(model)["flow"]
        call = next(c for c in fakes.calls() if c[0] == "drawio")
        self.assertEqual(call[1:5], ["-x", "-f", "svg", "-o"])
        svg = d["rendered"]["svg"]
        self.assertIn("<div>drawio label</div>", svg)                    # labels kept (they live in foreignObject)
        self.assertNotIn("<script", svg)
        self.assertNotIn("<iframe", svg)
        self.assertEqual(diagrams.TIMEOUTS["drawio"], 60)
        self.assertIn("edit in draw.io: <code>diagrams/lending.drawio</code>", page_of(model))

    def test_mermaid_is_rendered_with_draw_io_when_the_mermaid_cli_is_missing(self):
        Fakes(self, missing=("mmdc",), derived=False)
        self.assertEqual(diagrams.renderer("mermaid"), "drawio")
        result = diagrams.render("mermaid", "graph TD; A-->B", None)
        self.assertEqual((result["tool"], result["error"]), ("drawio", None))

    def test_a_format_whose_tool_is_not_installed_shows_the_source_with_how_to_install_it(self):
        Fakes(self, missing=("mmdc", "drawio"), derived=False)
        result = diagrams.render("mermaid", "graph TD; A-->B", None)
        self.assertIsNone(result["svg"])
        self.assertEqual(result["source"], "graph TD; A-->B")
        self.assertIn("Mermaid needs mmdc or drawio, not found here", result["error"])
        self.assertIn("npm install -g @mermaid-js/mermaid-cli", result["error"])
        self.assertIsNotNone(diagrams.render("d2", "a -> b", None)["svg"])              # the others still render

    def test_an_unknown_format_is_refused_with_the_list_of_formats(self):
        Fakes(self, derived=False)
        model = project(self, "diagrams:\n  x: {title: X, format: visio, source: 'shapes'}\n")
        self.assertEqual(attached(model)["x"]["rendered"]["error"],
                         "format is one of plantuml, d2, graphviz, mermaid, drawio")

    def test_a_diagram_drawn_elsewhere_is_a_link_with_its_kind_and_cards(self):
        fakes = Fakes(self, derived=False)
        model = project(self, """diagrams:
  board: {title: Workshop board, kind: other, image: 'https://miro.com/app/board/x', about: ['slice:borrow-copy']}
""")
        d = attached(model)["board"]
        self.assertEqual((d["image"], d["rendered"], d["kind"]), ("https://miro.com/app/board/x", None, "other"))
        self.assertIn('<a href="https://miro.com/app/board/x" target="_blank" rel="noopener">', page_of(model))
        drawn = [c for c in fakes.calls() if c[1] not in ("--version", "-version", "-V")
                 and c != ["dot", "-Tsvg"]]           # the chapter graph of the offline page (review 2026-12-17, D1)
        self.assertEqual(drawn, [])                                                         # never fetched or drawn

    def test_a_diagram_can_be_written_inline_in_the_model_instead_of_a_file(self):
        Fakes(self, derived=False)
        model = project(self, """diagrams:
  loan-flow:
    title: Loan flow
    kind: activity
    source: |
      @startuml
      start
      :Borrow;
      stop
      @enduml
""")
        d = attached(model)["loan-flow"]
        self.assertIn("<text>plantuml:", d["rendered"]["svg"])
        self.assertIn(":Borrow;", d["rendered"]["source"])                                  # the source on request

    def test_a_diagram_file_outside_the_project_is_refused(self):
        Fakes(self, derived=False)
        model = project(self, "diagrams:\n  x: {title: X, file: ../../shared/x.puml}\n")
        d = attached(model)["x"]
        self.assertEqual((d["rendered"]["error"], d["rendered"]["svg"]), ("outside project", None))

    def test_without_plantuml_the_diagram_source_is_shown_instead(self):
        Fakes(self, missing=("plantuml",), derived=False)
        model = project(self, C4, {"diagrams/lending-c4.puml": "@startuml\nA -> B\n@enduml\n"})
        r = attached(model)["lending-c4"]["rendered"]
        self.assertIsNone(r["svg"])
        self.assertIn("PlantUML needs plantuml, not found here (Arch: pacman -S plantuml", r["error"])
        self.assertIn("A -> B", r["source"])

    def test_an_about_reference_to_a_card_that_is_not_in_the_model_is_a_warning(self):
        Fakes(self, derived=False)
        model = project(self, """diagrams:
  lending-c4: {title: C4, source: '@startuml\\nA -> B\\n@enduml', about: ['slice:borrow-copy', 'slice:lend-ebook']}
""")
        warnings = data_of(model)["diagramViews"]["warnings"]
        self.assertEqual(warnings, ["diagram lending-c4: slice lend-ebook is not in the model"])
        self.assertIn("diagram lending-c4: slice lend-ebook is not in the model", page_of(model))

    def test_a_message_named_in_a_diagram_that_the_model_does_not_have_is_flagged_as_possibly_stale(self):
        Fakes(self, derived=False)
        model = project(self, """diagrams:
  flow: {title: Flow, format: d2, source: "Borrower -> Lending: loan/start\\nLending -> Bus: loan/begun"}
""")
        self.assertEqual(attached(model)["flow"]["stale"], ["loan/begun"])
        self.assertIn("mentions loan/begun, which the model does not have (renamed?)", page_of(model))
        self.assertEqual(diagrams.stale_names("see model/event-model.yaml and loan/started", {"loan/started"}), [])


def library_slices():
    cfg, base = em_browser.load_config(LIBRARY, None)
    return em_browser.build_model_data(LIBRARY, cfg, base, "en")["slices"]


class DeriveContextMap(unittest.TestCase):
    def test_the_contexts_of_the_model_and_the_flows_between_them_are_drawn_from_message_names(self):
        found, flows, shared = diagrams.contexts(library_slices())
        self.assertEqual(found["loan"]["commands"], ["loan/start", "loan/return"])
        self.assertIn("loan/started", found["loan"]["events"])
        self.assertEqual(found["reminder"], {"commands": ["reminder/send"], "events": ["reminder/sent"],
                                             "external": False})
        self.assertIn({"from": "loan", "to": "reminder", "via": "remind-overdue (automation)"}, flows)
        text = diagrams.context_map_d2(library_slices())
        self.assertIn('loan -> reminder: "remind-overdue (automation)"', text)
        whole = diagrams.context_map_d2(library_slices(), detail=False)     # the whole model: counts, not every name
        self.assertIn('loan: "loan\\n2 commands · 2 events"', whole)
        self.assertNotIn("loan/start", whole)

    def test_an_external_system_is_a_context_of_its_own_outside_the_boundary(self):
        slices = {"import-catalogue": {"id": "import-catalogue", "type": "translation", "command": "catalogue/import",
                                       "events": ["title/added"]}}
        found, flows, _ = diagrams.contexts(slices)
        self.assertTrue(found["catalogue"]["external"])
        self.assertEqual(flows, [{"from": "catalogue", "to": "title", "via": "import-catalogue"}])
        self.assertIn('label: "catalogue (external)"', diagrams.context_map_d2(slices))
        self.assertIn("style.stroke-dash: 4", diagrams.context_map_d2(slices))

    def test_the_context_map_is_drawn_with_d2_when_it_is_installed_and_with_plantuml_otherwise(self):
        Fakes(self)
        self.assertEqual(data_of(project(self))["diagramViews"]["contextMap"]["format"], "d2")
        Fakes(self, missing=("d2",))
        shown = data_of(project(self))["diagramViews"]["contextMap"]
        self.assertEqual(shown["format"], "plantuml")
        self.assertIn("@startuml", shown["source"])

    def test_each_chapter_has_its_own_context_map_and_the_diagrams_view_has_the_whole_one(self):
        Fakes(self)
        model = project(self)
        dv = data_of(model)["diagramViews"]
        self.assertEqual(sorted(dv["chapterMaps"]), ["catalogue", "lending"])
        page = page_of(model)
        whole = page.index('<a href="#!diagrams/context-map">Context map (whole model)</a>')
        self.assertLess(whole, page.index('<a href="#!diagrams/context-map-lending">'))


class DeriveSliceSequence(unittest.TestCase):
    def test_a_state_change_becomes_a_sequence_from_the_screen_through_the_command_to_its_events(self):
        text = diagrams.sequence_text(library_slices()["borrow-copy"])
        self.assertIn("actor User", text)
        self.assertIn('User -> "catalogue" : loan/start (loan l-1, copy c-001, …)', text)
        self.assertIn('"catalogue" -> "loan" : loan/start', text)
        self.assertIn('"loan" -> "loan" : loan/started (due 2026-12-15)', text)

    def test_each_refusal_becomes_an_alternative_branch_with_its_error(self):
        text = diagrams.sequence_text(library_slices()["borrow-copy"])
        self.assertIn("alt a copy already out is a conflict\n  \"loan\" --> \"catalogue\" : rejected: conflict\nend",
                      text)

    def test_a_read_model_is_drawn_from_the_events_it_reads_to_the_screen_that_shows_it(self):
        text = diagrams.sequence_text({**library_slices()["overdue-loans"], "screen": "desk"})
        self.assertIn('"loan" -> "overdue-loans" : loan/started', text)
        self.assertIn('"loan" -> "overdue-loans" : loan/returned', text)
        self.assertIn('"overdue-loans" -> "desk" : overdue-loans', text)

    def test_an_automation_is_drawn_from_its_todo_list_through_the_processor_to_the_command(self):
        text = diagrams.sequence_text(library_slices()["remind-overdue"])
        self.assertIn('"overdue-loans" -> processor : todo', text)
        self.assertIn('processor -> "reminder" : reminder/send', text)
        self.assertIn('"reminder" -> "reminder" : reminder/sent', text)

    def test_the_sequence_is_a_tab_of_the_slice_panel_next_to_the_scenarios(self):
        Fakes(self)
        data = data_of(project(self))
        panel = render_detail(data, None, "s:borrow-copy", lang="en")
        self.assertIn("$_slicetab = 'sequence'", panel)
        self.assertIn(">Sequence</button>", panel)
        self.assertIn('<div class="slice-sequence" data-show="$_slicetab == \'sequence\'">', panel)
        self.assertIn("<text>plantuml:", panel)


class DeriveModelMindmap(unittest.TestCase):
    def test_the_model_is_drawn_as_a_mind_map_of_chapters_slices_and_their_messages(self):
        cfg, base = em_browser.load_config(LIBRARY, None)
        text = diagrams.mindmap_text(em_browser.build_model_data(LIBRARY, cfg, base, "en"))
        lines = text.splitlines()
        self.assertEqual(lines[:2], ["@startmindmap", "* Library"])
        at = lines.index("*** borrow-copy")
        self.assertEqual(lines[at - 1:at + 3][1:], ["*** borrow-copy", "**** loan/start", "**** loan/started"])
        self.assertTrue(any(line.startswith("** ") and "Lending" in line for line in lines))

    def test_a_slice_for_later_is_marked_in_the_mind_map(self):
        Fakes(self, derived=False)
        model = project(self, model=LIBRARY.read_text(encoding="utf-8").replace(
            "  - id: borrow-copy\n", "  - id: borrow-copy\n    later: after the pilot\n", 1))
        cfg, base = em_browser.load_config(model, None)
        self.assertIn("*** borrow-copy (later)", diagrams.mindmap_text(em_browser.build_model_data(model, cfg, base, "en")))


class ListDiagramTools(unittest.TestCase):
    def test_the_installed_diagram_tools_are_listed_with_their_versions_and_the_formats_they_render(self):
        Fakes(self, missing=("mmdc",))
        listed = {t["format"]: t for t in diagrams.tools()}
        self.assertEqual(list(listed), ["plantuml", "d2", "graphviz", "mermaid", "drawio"])
        self.assertEqual((listed["d2"]["tool"], listed["d2"]["version"], listed["d2"]["installed"]), ("d2", "9.8.7", True))
        self.assertEqual((listed["mermaid"]["installed"], listed["mermaid"]["via"]), (True, "drawio"))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(diagrams.cli(["tools"]), 0)
        self.assertIn("graphviz  dot 9.8.7", out.getvalue())

    def test_a_missing_tool_says_how_to_install_it(self):
        Fakes(self, missing=("d2",))
        d2 = next(t for t in diagrams.tools() if t["format"] == "d2")
        self.assertEqual((d2["installed"], d2["hint"]), (False, "Arch: pacman -S d2; macOS: brew install d2"))

    def test_the_list_is_json_for_agents(self):
        Fakes(self, missing=("d2",))
        out = io.StringIO()
        with redirect_stdout(out):
            diagrams.cli(["tools", "--json"])
        self.assertEqual(json.loads(out.getvalue())["formats_available"], ["plantuml", "graphviz", "mermaid", "drawio"])

    def test_the_reviewer_says_which_diagram_formats_render_when_it_starts(self):
        Fakes(self, missing=("d2",))
        self.assertEqual(diagrams.summary_line(), "diagrams: plantuml, graphviz, mermaid, drawio; missing: d2")
        model = project(self)
        review = model.parent / "review.org"
        review.write_text("* Decisions\n", encoding="utf-8")
        import socket
        import review_server
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        out = io.StringIO()
        with mock.patch.object(review_server.ReviewServer, "run", return_value=None), redirect_stdout(out):
            em_browser.serve_review([str(model), "--review", str(review), "--verbose", "--port", str(port)])
        lines = out.getvalue().splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("em-browser review: http://"))
        # under the address line, after the version and agent line (review 2026-12-16, allowed agents, D4)
        self.assertIn("diagrams: plantuml, graphviz, mermaid, drawio; missing: d2", lines[at + 1:at + 3])

    def test_the_diagrams_view_and_the_meeting_agent_see_the_same_list(self):
        Fakes(self, missing=("d2",))
        page = page_of(project(self))
        self.assertIn("Renders here:", page)
        for fmt in ("plantuml", "graphviz", "mermaid", "drawio"):
            self.assertIn(f'<span class="pill">{fmt}</span>', page)
        self.assertIn("missing: d2", page)
        import agent_runner
        prompt = agent_runner.prompt({}, Path("model.yaml"), Path("review.org"), "claude")
        self.assertIn("Diagram formats that render here: plantuml, graphviz, mermaid, drawio", prompt)


class SubmitProposal(unittest.TestCase):
    def test_a_proposal_may_add_or_change_an_attached_diagram(self):
        model = LIBRARY.read_text(encoding="utf-8")
        change = """diagrams:
  lending-c4:
    title: Lending containers
    kind: c4
    format: d2
    source: |
      web -> lending: loan/start
      lending -> payments
    about: ['chapter:lending']
"""
        parsed = meeting.validate_change(change, model)
        self.assertEqual(meeting.change_summary(parsed), {"diagrams": ["lending-c4"]})
        applied = meeting.apply_change(model, parsed)
        import yaml
        entry = yaml.load(applied, em_browser.Loader)["diagrams"]["lending-c4"]
        self.assertEqual((entry["format"], entry["about"]), ("d2", ["chapter:lending"]))
        self.assertIn("lending -> payments", entry["source"])
        for bad in (change.replace("format: d2", "format: visio"), change.replace("kind: c4", "kind: poster"),
                    "diagrams:\n  x: {title: X, file: ../../etc/passwd}\n"):
            with self.assertRaises(meeting.MeetingError):
                meeting.validate_change(bad, model)


@unittest.skipUnless(shutil.which("d2") and shutil.which("plantuml"), "needs d2 and plantuml")
class RealTools(unittest.TestCase):
    def test_the_real_tools_render_the_library_model(self):
        with mock.patch.dict(os.environ, {"EM_BROWSER_DERIVED_DIAGRAMS": "1"}):
            diagrams._versions.clear()
            dv = data_of(project(self))["diagramViews"]
        self.assertTrue(dv["contextMap"]["svg"])
        self.assertTrue(all(r["svg"] for r in dv["sequences"].values()))
        self.assertTrue(dv["mindmap"]["svg"])


if __name__ == "__main__":
    unittest.main()
