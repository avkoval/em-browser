"""A screen's sketch follows what the screen is, and timeline columns stay in their width (review
examples/em-browser/review-2026-12-02-screen-sketches.org; scenarios of `show-screen` and `browse-model`). One test per
model scenario, named after it.
"""

import re
import unittest
from pathlib import Path

import em_browser
import screens
from test_screens import page, project, screen_views

ROOT = Path(__file__).resolve().parent
EM_MODEL = ROOT / "examples" / "em-browser" / "event-model.yaml"


class BrowseModel(unittest.TestCase):
    def test_a_columns_refusals_are_shown_by_their_kind_within_the_column_the_full_texts_on_hover(self):
        cfg, base = em_browser.load_config(EM_MODEL, None)
        html = em_browser.build(EM_MODEL, cfg, base, "en", None)[0]
        head = re.search(r'<a href="#voice/s:apply-heard-model-change" class="colhead">(.*?)</a>', html, re.DOTALL)
        self.assertIsNotNone(head)
        lines = re.findall(r'class="colnote">((?:rejects: )?[^<]*)</text>', head.group(1))[1:]
        self.assertEqual(" ".join(lines), "rejects: conflict, not-found, secret, forbidden")
        title = re.search(r"<title>(.*?)</title>", head.group(1), re.DOTALL).group(1)
        self.assertIn("conflict: the model changed since the preview; preview again and ask again", title)
        self.assertIn("forbidden: in a meeting a heard change is confirmed in the terminal", title)
        for line in re.findall(r'class="colnote">([^<]*)</text>', html):
            self.assertLessEqual(len(line), 38)
            self.assertFalse(line.endswith(":,"), line)     # a long first kind stays on the "rejects:" line


if __name__ == "__main__":
    unittest.main()


def em_slices():
    cfg, base = em_browser.load_config(EM_MODEL, None)
    return em_browser.build_model_data(EM_MODEL, cfg, base, "en")["slices"]


def em_screens():
    cfg, base = em_browser.load_config(EM_MODEL, None)
    data = em_browser.build_model_data(EM_MODEL, cfg, base, "en")
    return {s["name"]: s for s in em_browser.page_data(data, None, None, cfg["_root"])["screenViews"]}


def texts(sketch):
    return [line["text"] for line in sketch["lines"]]


class ShowScreen(unittest.TestCase):
    def test_a_screen_whose_scenarios_give_command_lines_is_sketched_as_a_terminal_session(self):
        sketch = em_screens()["terminal"]["sketch"]
        self.assertEqual(sketch["kind"], "terminal")
        lines = texts(sketch)
        at = lines.index("$ em-browser review --status")
        self.assertTrue(re.match(r"port +pid +url +review", lines[at + 1]))
        self.assertTrue(re.match(r"8765 +41872 +http://127\.0\.0\.1:8765/ +model/review\.org", lines[at + 2]))
        self.assertEqual(sketch["forms"], [])

    def test_a_commands_outcome_and_its_refusals_are_shown_as_the_output_under_its_command_line(self):
        sketch = screens.sketch([{"command": "agent/start", "slice": "start-agent"}], [], em_slices(), "terminal")
        lines = texts(sketch)
        self.assertEqual(lines[:2], ["$ em-browser agent model/event-model.yaml --review model/review.org --start",
                                     "agent started (pid 51230)"])
        self.assertIn("error: consent missing", lines)
        self.assertEqual(len([x for x in lines if x.startswith("error: conflict")]), 1)
        self.assertEqual(len([x for x in lines if x.startswith("agent started")]), 1)  # D6: one line per outcome
        self.assertIn("$ em-browser review model/event-model.yaml --review model/review.org --agent", lines)

    def test_a_command_without_a_command_line_is_listed_by_name_with_its_fields(self):
        slices = {"report": {"id": "report", "command": "voice/report-status", "gwt": [
            {"name": "a", "when": {"type": "voice/report-status", "status": "listening", "source": "meeting",
                                   "agent": "claude"}, "then": []},
            {"name": "b", "when": {"type": "voice/report-status", "status": "dancing"}, "then_error": "invalid"}]}}
        sketch = screens.sketch([{"command": "voice/report-status", "slice": "report"}], [], slices, "terminal")
        self.assertEqual(texts(sketch), ["voice/report-status  status  source  agent", "(nothing changes)",
                                         "error: invalid"])

    def test_the_screens_section_can_set_the_kind_explicitly(self):
        self.assertEqual(em_screens()["agent-cli"]["sketch"]["kind"], "terminal")
        directory, root = project("screens:\n  catalogue: {kind: terminal}\n")
        self.addCleanup(directory.cleanup)
        self.assertEqual(screen_views(root)["catalogue"]["sketch"]["kind"], "terminal")
        self.assertEqual(em_screens()["meeting-panel"]["sketch"]["kind"], "web")

    def test_one_record_of_a_read_model_is_shown_as_fields_and_values_not_as_a_one_row_table(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        view = screen_views(root)["catalogue"]["sketch"]["views"][0]
        self.assertEqual(view["kind"], "fields")
        self.assertEqual([[c["text"] for c in r] for r in view["rows"]],
                         [["isbn", "978-0-13-468599-1"], ["copies", "1"], ["available", "0"]])
        self.assertIn('<dl class="sketch-fields"><dt>isbn</dt><dd>978-0-13-468599-1</dd>', page(root))

    def test_long_values_are_shortened_and_a_wide_table_scrolls_inside_its_box(self):
        record = {f"c{i}": ("x" * 300 if i == 0 else i) for i in range(12)}
        slices = {"v": {"id": "v", "read_model": "wide", "gt": [{"name": "a", "then": {"rows": [record, record]}}]}}
        view = screens.sketch([], [{"read_model": "wide", "slice": "v"}], slices)["views"][0]
        self.assertEqual(len(view["columns"]), 12)
        first = view["rows"][0][0]
        self.assertEqual((len(first["text"]), first["text"][-1], first["full"]), (80, "…", "x" * 300))
        css = (ROOT / "em_browser_ui" / "static" / "page.css").read_text(encoding="utf-8")
        self.assertIn(".sketch-scroll { overflow-x: auto; }", css)
        self.assertIn(".sketch-view { grid-column: 1 / -1;", css)
        directory, root = project()
        self.addCleanup(directory.cleanup)
        self.assertIn('class="sketch-view"', page(root))
