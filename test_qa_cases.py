"""Test cases for QA (review 2026-12-23; model chapter `testing`, and its scenarios on browse-model,
browse-business-requirements and install-agent-skill). One test per scenario, named after it."""

import html
import io
import json
import re
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import em_browser
import testcases
import voice
from em_browser_ui import render_detail
from meeting import MeetingError
from test_render import generate
from test_review_export import inspect_workbook

MODEL = """model: library
chapters: [{id: catalogue, title: Catalogue}, {id: lending, title: Lending}]
slices:
  - id: add-copy
    chapter: catalogue
    type: state-change
    req: [R-02]
    command: copy/add
    events: [copy/added]
    gwt: [{name: a copy is added, given: [], when: {type: copy/add, copy: c-1}, then: [{type: copy/added, copy: c-1}]}]
  - id: borrow-copy
    chapter: lending
    type: state-change
    req: [R-04]
    command: loan/start
    events: [loan/started]
    gwt:
      - {name: an available copy is lent for 21 days, given: [], when: {type: loan/start, copy: c-1},
         then: [{type: loan/started, copy: c-1, due: 2026-12-15}]}
      - {name: a copy already out is a conflict, given: [{type: loan/started, copy: c-1}],
         when: {type: loan/start, copy: c-1}, then_error: conflict}
  - id: return-copy
    chapter: lending
    type: state-change
    req: [R-05]
    command: loan/return
    events: [loan/returned]
    gwt: [{name: a returned copy closes the loan, given: [], when: {type: loan/return}, then: [{type: loan/returned}]}]
  - id: overdue-loans
    chapter: lending
    type: state-view
    read_model: overdue-loans
    events: [loan/started]
    gt: [{name: a late loan is overdue, given: [], then: {loans: [l-1]}}]
"""
REGISTER = ("code,text\nR-02,Staff add copies.\nR-04,A member borrows an available copy for 21 days.\n"
            "R-05,Staff record a return.\nR-07,Members pay fines.\n")
LENT, OUT = "an available copy is lent for 21 days", "a copy already out is a conflict"
RETURNED, LATE = "a returned copy closes the loan", "a late loan is overdue"


def case(title="Borrow a book", checks=None, **more):
    return {"title": title, "steps": [{"do": "Press Borrow", "expect": "The due date is 21 days from today",
                                       "checks": checks or {"borrow-copy": [LENT]}}], **more}


class Project(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "library"
        self.root.mkdir()
        (self.root / ".git").mkdir()
        self.model, self.tests = self.root / "event-model.yaml", self.root / "test-cases.yaml"
        self.model.write_text(MODEL, encoding="utf-8")
        (self.root / "reqs.csv").write_text(REGISTER, encoding="utf-8")
        self.config("requirements: [reqs.csv]\n")

    def config(self, text):
        (self.root / "em-browser.yaml").write_text(text, encoding="utf-8")

    def change_model(self, old, new):
        self.assertIn(old, self.model.read_text())
        self.model.write_text(self.model.read_text().replace(old, new), encoding="utf-8")

    def data(self):
        cfg, base = em_browser.load_config(self.model, None)
        return em_browser.build_model_data(self.model, cfg, base, "en")

    def write(self, *cases, **change):
        """Write through the domain function; returns the events."""
        text = self.tests.read_text(encoding="utf-8") if self.tests.exists() else ""
        text, events = testcases.write(text, json.dumps({"cases": list(cases), **change}), self.data()["slices"])
        self.tests.write_text(text, encoding="utf-8")
        return events

    def refused(self, category, *cases, **change):
        before = self.tests.read_text() if self.tests.exists() else None
        with self.assertRaises(MeetingError) as caught:
            self.write(*cases, **change)
        self.assertEqual(caught.exception.category, category)
        self.assertEqual(self.tests.read_text() if self.tests.exists() else None, before)
        return str(caught.exception)

    def cli(self, *args, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
            code = testcases.cli([str(self.model), *args])
        return code, out.getvalue(), err.getvalue()

    def gaps(self):
        code, out, err = self.cli("--todo", "--json")
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)


class ListTraceabilityGaps(Project):
    def test_a_scenario_no_test_case_checks_is_listed_for_the_agent(self):
        self.write(case())
        found = self.gaps()["not_covered"]
        self.assertIn({"slice": "borrow-copy", "scenario": OUT, "req": ["R-04"]}, found)
        self.assertNotIn(LENT, [g["scenario"] for g in found])

    def test_a_scenario_changed_after_its_test_case_was_written_makes_the_case_outdated(self):
        self.write(case())
        self.assertEqual(self.gaps()["outdated"], [])
        self.change_model("due: 2026-12-15", "due: 2026-12-08")
        self.assertEqual(self.gaps()["outdated"], [{"case": "TC-1", "slice": "borrow-copy", "scenario": LENT}])

    def test_a_test_case_whose_scenario_is_gone_or_renamed_is_listed_and_not_deleted(self):
        self.write(case(checks={"borrow-copy": [OUT]}), case("Return", {"return-copy": [RETURNED]}))
        self.change_model(OUT, "a lent copy is refused")
        self.change_model("id: return-copy", "id: give-back")
        gaps = self.gaps()
        self.assertCountEqual(gaps["scenario_missing"], [
            {"case": "TC-1", "slice": "borrow-copy", "scenario": OUT},
            {"case": "TC-2", "slice": "return-copy", "scenario": RETURNED}])
        self.assertEqual({c["id"] for c in self.data()["tests"]["cases"]}, {"TC-1", "TC-2"})
        self.assertIn('id="test-TC-2"', generate(self.model))       # and the page still renders it

    def test_a_scenario_checked_by_several_test_cases_is_listed_as_repeated(self):
        self.write(case(), case("Borrow again"))
        self.assertEqual(self.gaps()["repeated"],
                         [{"slice": "borrow-copy", "scenario": LENT, "cases": ["TC-1", "TC-2"]}])

    def test_requirements_without_a_card_and_cards_without_a_requirement_are_listed_too(self):
        gaps = self.gaps()
        self.assertEqual(gaps["requirements_without_cards"], ["R-07"])
        self.assertEqual(gaps["cards_without_requirement"], ["overdue-loans"])

    def test_without_a_requirements_register_only_the_test_case_gaps_are_listed(self):
        self.config("title: Library\n")
        gaps = self.gaps()
        self.assertIn({"slice": "overdue-loans", "scenario": LATE, "req": []}, gaps["not_covered"])
        self.assertEqual((gaps["requirements_without_cards"], gaps["cards_without_requirement"]), ([], []))

    def test_a_slice_for_later_needs_no_test_cases_yet(self):
        self.change_model("  - id: overdue-loans\n", "  - id: overdue-loans\n    later: after the pilot\n")
        gaps = self.gaps()
        self.assertNotIn("overdue-loans", [g["slice"] for g in gaps["not_covered"]])
        self.assertEqual(gaps["cards_without_requirement"], [])


class WriteTestCases(Project):
    def test_the_agent_writes_one_flow_that_checks_scenarios_of_several_cards(self):
        flow = {"title": "Borrow a book and return it", "before": ["Ann and Bob are members"], "steps": [
            {"do": "As Ann press Borrow", "expect": "Lent", "checks": {"borrow-copy": [LENT]}},
            {"do": "As Bob press Borrow", "expect": "Refused", "checks": {"borrow-copy": [OUT]}},
            {"do": "Return the copy", "expect": "Closed", "checks": {"return-copy": [RETURNED]}}]}
        change = self.root / "cases.yaml"
        change.write_text(json.dumps({"cases": [flow]}), encoding="utf-8")
        code, out, err = self.cli("--write", str(change))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("TC-1", out)
        written = self.data()["tests"]["cases"][0]
        self.assertEqual((written["id"], written["cards"], written["requirements"], written["changed"]),
                         ("TC-1", ["borrow-copy", "return-copy"], ["R-04", "R-05"], []))

    def test_rewriting_an_outdated_test_case_keeps_its_number(self):
        self.write(case())
        self.change_model("due: 2026-12-15", "due: 2026-12-08")
        events = self.write(case(id="TC-1", title="Borrow for 14 days"))
        self.assertEqual((events[0]["case"], events[0]["replaced"]), ("TC-1", True))
        self.assertEqual(self.gaps()["outdated"], [])
        self.refused("not-found", case(id="TC-9"))

    def test_a_removed_test_cases_number_is_not_used_again(self):
        self.write(case(), case("Return", {"return-copy": [RETURNED]}))
        events = self.write(case("Borrow and return", {"return-copy": [RETURNED]}), remove=["TC-2"])
        self.assertEqual([(e["type"], e["case"]) for e in events],
                         [("test/case-removed", "TC-2"), ("test/case-written", "TC-3")])
        self.write(remove=["TC-3"])
        self.assertEqual(self.write(case("Return", {"return-copy": [RETURNED]}))[0]["case"], "TC-4")

    def test_a_scenario_no_tester_can_check_by_hand_is_recorded_as_automated_only_with_a_reason(self):
        entry = {"slice": "overdue-loans", "scenario": LATE, "reason": "runs at night"}
        self.write(automated_only=[entry])
        self.assertNotIn(LATE, [g["scenario"] for g in self.gaps()["not_covered"]])
        self.refused("invalid", automated_only=[{**entry, "reason": ""}])
        self.write(case("Late", {"overdue-loans": [LATE]}))         # a test case takes the scenario over
        self.assertEqual(testcases.parse(self.tests.read_text())["automated_only"], [])
        self.refused("conflict", automated_only=[entry])

    def test_a_test_case_can_say_why_it_exists_with_its_source_and_an_open_question_for_the_ba(self):
        self.write(case(basis=BASIS), case("Only why", basis={"why": "A regression"}))
        self.assertEqual([c["basis"] for c in self.data()["tests"]["cases"]], [BASIS, {"why": "A regression"}])

    def test_a_basis_that_does_not_say_why_the_test_case_exists_is_refused(self):
        text = self.refused("invalid", case("Borrow", basis={"source": "R-04"}))
        self.assertEqual(text, "invalid: Borrow: basis does not say why the test case exists")
        for basis in ("R-04", {}, {"why": "x", "ticket": "LIB-42"}, {"why": "x", "source": ["R-04"]}):
            with self.subTest(basis=basis):
                self.refused("invalid", case(basis=basis))

    def test_a_test_case_for_a_scenario_the_model_does_not_have_is_refused_and_nothing_is_written(self):
        self.refused("not-found", case(), case("Two copies", {"borrow-copy": ["Ann borrows two copies"]}))
        self.refused("not-found", case("Unknown card", {"no-such-card": [LENT]}))

    def test_a_step_without_an_expected_result_is_refused(self):
        text = self.refused("invalid", {"title": "Borrow", "steps": [{"do": "Press Borrow",
                                                                     "checks": {"borrow-copy": [LENT]}}]})
        self.assertEqual(text, "invalid: Borrow, step 1 has no expected result")

    def test_a_test_case_that_checks_no_scenario_is_refused(self):
        text = self.refused("invalid", {"title": "Look around", "steps": [{"do": "Open the page", "expect": "It opens"}]})
        self.assertEqual(text, "invalid: Look around checks no scenario")

    def test_a_test_case_with_a_secret_in_it_is_refused(self):
        self.refused("secret", case(before=["token ghp_0123456789abcdefghijABCDEFGHIJ"]))

    def test_malformed_changes_are_refused_with_a_reason_and_not_a_traceback(self):
        for change in ("cases: [oops", "[]", "cases: {a: 1}", "cases: [text]", "cases: [{title: T, steps: [{do: a}]}]",
                       "cases: [{title: T, steps: [{do: a, expect: b, checks: [x]}]}]", "{}", "casse: []"):
            with self.subTest(change=change):
                code, _, err = self.cli("--write", "-", stdin=change)
                self.assertEqual(code, 1)
                self.assertIn("error: invalid", err)
        self.assertFalse(self.tests.exists())


def section(page, element_id):
    return re.search(rf'<(\w+) id="{re.escape(element_id)}".*?</\1>', page, re.DOTALL).group()


def basis_on(page):
    return html.unescape(re.search(r'<p class="test-basis">(.*?)</p>', page, re.DOTALL).group(1))


def table_of(page):
    """The Test cases table with the lists under it: everything before the first test case's own page."""
    return re.search(r'<div id="tests-table".*?(?=<article|</section>)', page, re.DOTALL).group()


BASIS = {"why": "The due date was <wrong> once", "source": "R-04 & LIB-42", "question": "Do holidays extend the loan?"}


class BrowseTestCases(Project):
    def test_the_table_shows_each_test_case_with_its_requirements_and_cards_in_the_order_of_the_model(self):
        self.write({"title": "Borrow a book and return it", "steps": [
            {"do": "a", "expect": "b", "checks": {"borrow-copy": [LENT], "return-copy": [RETURNED]}}]},
            case("Add a copy", {"add-copy": ["a copy is added"]}))
        table = table_of(generate(self.model))
        rows = re.findall(r'<tr data-show.*?</tr>', table, re.DOTALL)
        self.assertIn("Add a copy", rows[0])
        self.assertIn('href="#!requirements/R-02"', rows[0])
        for link in ('href="#!tests/TC-1"', 'href="#!requirements/R-04"', 'href="#!requirements/R-05"',
                     'href="#lending/cmd-borrow-copy"', 'href="#lending/cmd-return-copy"'):
            self.assertIn(link, rows[1])

    def test_a_scenario_without_a_test_case_is_listed_under_the_table_and_not_hidden(self):
        self.write(case())
        table = table_of(generate(self.model))
        self.assertIn("No test case yet (4)", table)
        self.assertIn(LATE, table)

    def test_an_automated_only_scenario_is_listed_with_its_reason(self):
        self.write(automated_only=[{"slice": "overdue-loans", "scenario": LATE, "reason": "runs at night"}])
        table = table_of(generate(self.model))
        self.assertIn("Automated only (1)", table)
        self.assertIn("runs at night", table)
        self.assertEqual(table.count(LATE), 1)
        detail = render_detail(em_browser.page_data(self.data(), None, None), None, "s:overdue-loans", lang="en")
        self.assertIn("Automated only", detail)             # the card does not call it a gap either
        self.assertNotIn("no test case yet", detail)

    def test_a_card_without_a_requirement_has_a_test_case_with_no_requirement(self):
        self.write(case("See late loans", {"overdue-loans": [LATE]}))
        found = self.data()["tests"]["cases"][0]
        self.assertEqual((found["requirements"], found["cards"]), ([], ["overdue-loans"]))

    def test_the_table_can_be_narrowed_to_one_chapter(self):     # the click itself: test_browser.py
        self.write(case(), case("Add a copy", {"add-copy": ["a copy is added"]}))
        table = table_of(generate(self.model))
        self.assertIn('data-bind:_testchapter', table)
        self.assertIn("""data-show='!$_testchapter || ["lending"].includes($_testchapter)'""", table)

    def test_the_offline_file_has_the_test_cases_and_all_their_links(self):
        self.write(case())
        page = generate(self.model)
        self.assertIn('id="test-TC-1"', page)
        self.assertNotIn("/api/tests", page)

    def test_without_a_test_cases_file_the_header_has_no_test_cases_view(self):
        self.assertNotIn('href="#!tests', generate(self.model))

    def test_a_test_cases_file_that_cannot_be_read_is_a_model_warning_and_the_model_is_still_shown(self):
        for text in ("cases: [oops", "cases: [{title: no id}]", "- a list"):
            with self.subTest(text=text):
                self.tests.write_text(text, encoding="utf-8")
                self.assertIn("test-cases.yaml cannot be read", " ".join(self.data()["modelWarnings"]))
                page = generate(self.model)
                self.assertIn("borrow-copy", page)
                self.assertNotIn('href="#!tests', page)
                self.assertEqual(self.cli("--todo")[0], 1)

    def test_a_saved_test_cases_file_refreshes_the_open_page(self):
        from starlette.testclient import TestClient

        from review_server import create_app
        review = self.root / "review-2026-12-23-x.org"
        review.write_text("* Decisions\n\n* Slices to review [0/0]\n", encoding="utf-8")
        cfg, base = em_browser.load_config(self.model, None)
        app = create_app(self.model, cfg, base, "en", review)
        self.assertIn("test-cases.yaml", app.state.watch_names)
        client = TestClient(app)
        before = self.data()
        self.assertNotIn('href="#!tests"', client.get("/").text)
        self.assertEqual(client.get("/api/tests/export.xlsx").status_code, 404)
        self.write(case())
        after = self.data()
        self.assertEqual(before["modelRevision"], after["modelRevision"])
        self.assertNotEqual(before["requirementsRevision"], after["requirementsRevision"])    # what the stream compares
        self.assertIn('href="#!tests/TC-1"', client.get("/").text)
        from em_browser_ui import render_model_fragments
        patched = "".join(render_model_fragments(em_browser.page_data(after, None, None), None, lang="en"))
        self.assertIn('id="tests-view"', patched)
        response = client.get("/api/tests/export.xlsx")
        self.assertIn("library-test-cases.xlsx", response.headers["content-disposition"])
        self.assertEqual(inspect_workbook(response.content)[0], ["Test cases", "Coverage"])


class ShowTestCase(Project):
    def test_every_step_links_to_the_card_it_checks_and_the_case_to_its_requirements(self):
        self.write(case(before=["Ann is a member"]))
        page = section(generate(self.model), "test-TC-1")
        for text in ("Ann is a member", "Press Borrow", "The due date is 21 days from today", LENT,
                     'href="#lending/cmd-borrow-copy"', 'href="#!requirements/R-04"',
                     "A member borrows an available copy for 21 days."):
            self.assertIn(text, page)

    def test_forward_and_backward_go_through_the_test_cases_in_the_order_of_the_table(self):
        self.write(case(), case("Add a copy", {"add-copy": ["a copy is added"]}),
                   case("Return", {"return-copy": [RETURNED]}))
        page = section(generate(self.model), "test-TC-1")
        self.assertRegex(page, r'title="previous test case" href="#!tests/TC-2"')
        self.assertRegex(page, r'title="next test case" href="#!tests/TC-3"')
        self.assertIn("2 of 3", page)

    def test_the_basis_for_testing_is_shown_apart_from_the_preconditions(self):
        self.write(case(basis=BASIS, before=["Ann is a member"]))
        for lang, heading in (("en", "Basis for testing"), ("uk", "Підстава перевірки")):
            with self.subTest(lang=lang):
                page = section(generate(self.model, lang=lang), "test-TC-1")
                self.assertIn(f"<h3>{heading}</h3>", page)
                self.assertNotIn("Ann is a member", basis_on(page))
                self.assertIn(BASIS["question"], basis_on(page))

    def test_a_test_case_without_a_basis_has_no_basis_section(self):
        self.write(case())
        self.assertNotIn("basis", self.tests.read_text())
        page = section(generate(self.model), "test-TC-1")
        self.assertIn("Press Borrow", page)
        self.assertNotIn("Basis for testing", page)

    def test_an_outdated_test_case_says_which_scenario_changed(self):
        self.write(case())
        self.assertNotIn("Changed after", section(generate(self.model), "test-TC-1"))
        self.change_model("due: 2026-12-15", "due: 2026-12-08")
        page = section(generate(self.model), "test-TC-1")
        self.assertIn("Changed after this test case was written:", page)
        self.assertIn("Press Borrow", page)


class ExportTestCases(Project):
    def workbook(self):
        code, out, err = self.cli("--export-xlsx")
        self.assertEqual((code, err), (0, ""))
        return Path(out.strip()), *inspect_workbook(Path(out.strip()).read_bytes())[:2]

    def test_the_workbook_has_one_row_per_step_with_empty_result_and_bug_columns_for_qa(self):
        self.write(case(before=["Ann is a member"]))
        _, names, rows = self.workbook()
        self.assertEqual(names, ["Test cases", "Coverage"])
        self.assertEqual(rows[0], [
            ["Test case", "Title", "Basis for testing", "Before", "Step", "Do", "Expected", "Card", "Requirement", "Result", "Bug"],
            ["TC-1", "Borrow a book", "", "Ann is a member", "1", "Press Borrow", "The due date is 21 days from today",
             "borrow-copy", "R-04", "", ""]])

    def test_the_workbook_shows_the_same_basis_text_as_the_page(self):
        flow = case(basis=BASIS)
        self.write({**flow, "steps": flow["steps"] * 2})
        for lang, heading, source in (("en", "Basis for testing", "Source"), ("uk", "Підстава перевірки", "Джерело")):
            with self.subTest(lang=lang):
                self.config(f"lang: {lang}\nrequirements: [reqs.csv]\n")
                header, first, second = self.workbook()[2][0]
                self.assertEqual((header[2], second[2]), (heading, ""))
                self.assertEqual(first[2], basis_on(section(generate(self.model, lang=lang), "test-TC-1")))
                self.assertIn(f"{BASIS['why']}\n{source}: {BASIS['source']}\n", first[2])

    def test_the_coverage_sheet_lists_every_requirement_card_and_scenario_with_its_test_cases(self):
        self.write(case())
        _, _, rows = self.workbook()
        for row in (["R-04", "borrow-copy", LENT, "TC-1"], ["R-04", "borrow-copy", OUT, "no test case yet"],
                    ["R-07", "No linked cards", "", ""], ["", "overdue-loans", LATE, "no test case yet"]):
            self.assertIn(row, rows[1])

    def test_the_tests_command_writes_the_workbook_next_to_the_model_without_a_server(self):
        self.write(case())
        self.assertEqual(self.workbook()[0], self.root / "test-cases.xlsx")

    def test_the_tests_command_refuses_a_workbook_path_outside_the_project(self):
        self.write(case())
        code, _, err = self.cli("--export-xlsx", str(self.root.parent / "qa.xlsx"))
        self.assertEqual(code, 1)
        self.assertIn("outside project", err)

    def test_without_test_cases_there_is_nothing_to_export(self):
        code, _, err = self.cli("--export-xlsx")
        self.assertEqual(code, 1)
        self.assertIn("not-found", err)


class LinksFromOtherViews(Project):
    def test_a_card_shows_for_each_scenario_the_test_cases_that_check_it(self):
        self.write(case())
        detail = render_detail(em_browser.page_data(self.data(), None, None), None, "s:borrow-copy", lang="en")
        first, second = detail.index(LENT), detail.index(OUT)
        self.assertIn('href="#!tests/TC-1"', detail[first:second])
        self.assertIn("no test case yet", detail[second:second + 300])

    def test_a_requirement_shows_the_test_cases_that_check_its_cards(self):
        self.write(case())
        page = generate(self.model)
        row = lambda code: re.search(rf'<tr id="!requirements/{code}".*?</tr>', page, re.DOTALL).group()
        self.assertIn('href="#!tests/TC-1"', row("R-04"))
        self.assertIn("no test case yet", row("R-05"))
        self.write(automated_only=[{"slice": "return-copy", "scenario": RETURNED, "reason": "no screen"}])
        page = generate(self.model)
        self.assertIn("Automated only", row("R-05"))
        self.assertNotIn("no test case yet", row("R-05"))

    def test_without_test_cases_the_register_has_no_test_column(self):
        self.assertNotIn("Test cases", section(generate(self.model), "requirements-view"))

    def test_the_test_case_skill_is_installed_together_with_the_voice_skill(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(voice.skill_cli(["skill", str(self.model), "--install"]), 0)
        for folder in (".claude", ".agents"):
            for skill in ("em-browser-voice", "em-browser-qa"):
                self.assertIn(f"name: {skill}", (self.root / folder / "skills" / skill / "SKILL.md").read_text())
        (self.root / ".claude/skills/em-browser-voice/SKILL.md").write_text("edited", encoding="utf-8")
        shutil.rmtree(self.root / ".claude/skills/em-browser-qa")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(voice.skill_cli(["skill", str(self.model), "--install"]), 1)
        self.assertIn("was edited", err.getvalue())
        self.assertTrue((self.root / ".claude/skills/em-browser-qa/SKILL.md").exists())


if __name__ == "__main__":
    unittest.main()
