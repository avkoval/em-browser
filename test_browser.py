"""Browser checks of the generated page: Datastar expressions only fail at runtime, so drive the real thing.

Opt-in: needs Playwright and a Chromium. Run with
    uv run --with playwright pytest test_browser.py
and, to use an already downloaded browser, set EM_BROWSER_CHROMIUM to its executable.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_render import EXAMPLES, generate

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "needs playwright")
class StaticPageInBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.pages = {}
        for model, review in EXAMPLES:
            path = Path(cls.dir.name) / f"{model.parent.name}.html"
            path.write_text(generate(model, review), encoding="utf-8")
            cls.pages[model.parent.name] = path.as_uri()
        cls.playwright = sync_playwright().start()
        executable = os.environ.get("EM_BROWSER_CHROMIUM")
        cls.browser = cls.playwright.chromium.launch(**({"executable_path": executable} if executable else {}))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.dir.cleanup()

    def open(self, name, hash_=""):
        page = self.browser.new_context(viewport={"width": 1400, "height": 900}).new_page()
        self.errors = []
        page.on("console", lambda m: m.type == "error" and self.errors.append(m.text))
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.goto(self.pages[name] + hash_)
        page.wait_for_timeout(300)
        return page

    def visible_detail(self, page):
        page.wait_for_timeout(150)  # let Datastar apply the hash change
        details = page.locator("#side .detail:visible h2")
        return [details.nth(i).inner_text() for i in range(details.count())]

    def test_navigation_selection_and_search(self):
        page = self.open("library")
        self.assertTrue(page.locator("#index").is_visible())
        page.locator("#index table a", has_text="Lending").click()
        self.assertEqual(page.evaluate("location.hash"), "#lending")
        page.locator("a.card[data-id=cmd-borrow-copy]").click()
        self.assertEqual(self.visible_detail(page), ["borrow-copy"])
        self.assertEqual(page.locator("a.card.sel").count(), 1)
        self.assertGreater(page.locator("section.timeline:visible a.card.dim").count(), 0)
        page.keyboard.press("Escape")
        self.assertEqual(self.visible_detail(page), [])
        page.keyboard.press("/")
        page.keyboard.type("loan/start")
        page.locator("#results a:visible").first.click()
        page.wait_for_timeout(150)
        self.assertEqual(page.evaluate("location.hash"), "#lending/cmd-borrow-copy")
        self.assertEqual(self.errors, [])

    def test_a_tester_walks_from_requirement_to_test_case_to_card_and_back(self):
        """The QA hand-over in the offline file (review 2026-12-23): table, filter, previous / next, links both ways."""
        page = self.open("library", "#!requirements/R-04")
        page.locator('tr[id="!requirements/R-04"]').get_by_role("link", name="TC-1").click()
        case = page.locator("#test-TC-1")
        case.wait_for()
        self.assertFalse(page.locator("#tests-table").is_visible())
        self.assertFalse(page.locator("#canvas").is_visible())
        self.assertFalse(page.locator("#requirements-view").is_visible())
        case.get_by_title("previous test case").click()
        page.locator("#test-TC-2").wait_for()
        self.assertFalse(case.is_visible())
        page.keyboard.press("Escape")
        page.locator("#tests-table").wait_for()
        rows = page.locator("#tests-table table").first.locator("tbody tr:visible")
        self.assertEqual(rows.count(), 2)
        page.locator("#tests-table select").select_option("catalogue")
        page.wait_for_timeout(150)
        self.assertEqual(rows.count(), 2)       # TC-1 also checks a card of the catalogue
        page.locator("#tests-table select").select_option("lending")
        page.wait_for_timeout(150)
        self.assertEqual(rows.count(), 1)
        rows.get_by_role("link", name="borrow-copy").click()
        self.assertEqual(self.visible_detail(page), ["borrow-copy"])
        page.locator("#side .detail:visible").get_by_role("link", name="TC-1").first.click()
        case.wait_for()
        self.assertEqual(page.evaluate("location.hash"), "#!tests/TC-1")
        self.assertEqual(self.errors, [])

    def test_a_card_links_directly_to_its_requirement_in_the_register(self):
        page = self.open("library", "#lending/s:borrow-copy")
        page.locator("#side .req a:visible", has_text="R-04").click()
        row = page.locator('tr[id="!requirements/R-04"]')
        row.wait_for()
        self.assertEqual(page.evaluate("location.hash"), "#!requirements/R-04")
        self.assertIn("21 days", row.inner_text())
        self.assertIn("selected", row.get_attribute("class"))
        row.get_by_role("link", name="borrow-copy").click()
        self.assertEqual(self.visible_detail(page), ["borrow-copy"])
        page.locator("header").get_by_role("link", name="Business requirements").click()
        page.locator("#requirements-view").wait_for()
        self.assertEqual(page.locator("#requirements-view tbody tr:visible").count(), 6)
        self.assertEqual(self.errors, [])

    def test_deep_links_theme_and_zoom(self):
        page = self.open("library", "#lending/s:return-copy")
        self.assertEqual(self.visible_detail(page), ["return-copy"])
        page.locator("header button", has_text="+").click()
        page.locator("header button", has_text="◐").click()
        page.wait_for_timeout(150)
        theme = page.evaluate("document.documentElement.dataset.theme")
        again = page.context.new_page()
        again.goto(self.pages["library"] + "#lending")
        again.wait_for_timeout(300)
        self.assertEqual(again.evaluate("document.documentElement.dataset.theme"), theme)
        self.assertEqual(again.locator("header .zoom").inner_text(), "120%")
        self.assertEqual(self.errors, [])

    def test_large_diagram_popups_fit_the_drawing_and_allow_scrolling_at_full_size(self):
        # PlantUML sets inline dimensions. D2 supplies only a viewBox and nests its own SVG.
        mindmap = '<svg viewBox="0 0 966 4766" style="width:966px;height:4766px" preserveAspectRatio="none"></svg>'
        context = '<svg viewBox="0 0 2500 1200"><svg width="2500" height="1200"></svg></svg>'
        maps = {"mindmap": {"svg": mindmap, "source": "map"}, "contextMap": {"svg": context, "source": "map"}}
        path = Path(self.dir.name) / "maps.html"
        with patch("diagrams.views", return_value=maps):
            path.write_text(generate(EXAMPLES[0][0]), encoding="utf-8")
        page = self.browser.new_page(viewport={"width": 800, "height": 600})
        self.addCleanup(page.close)
        for name, width, height in (("mindmap", 966, 4766), ("context-map", 2500, 1200)):
            page.goto(path.as_uri() + "#!diagrams/" + name)
            card = page.locator("#diagram-" + name + ".open")
            viewport = card.locator(".diagram-svg")
            svg = viewport.locator(":scope > svg")
            bounds, drawing = viewport.bounding_box(), svg.bounding_box()
            self.assertLessEqual(drawing["width"], bounds["width"] + 1)
            self.assertLessEqual(drawing["height"], bounds["height"] + 1)
            self.assertAlmostEqual(drawing["width"] / drawing["height"], width / height, places=3)
            toggle = card.get_by_label("Full size")
            toggle.check()
            self.assertAlmostEqual(svg.bounding_box()["width"], width, delta=1)
            self.assertAlmostEqual(svg.bounding_box()["height"], height, delta=1)
            page.mouse.move(bounds["x"] + 40, bounds["y"] + 40)
            page.mouse.wheel(350, 350)
            page.wait_for_function("document.querySelector('.diagram-card.open .diagram-svg').scrollTop > 0")
            if width > bounds["width"]:
                page.wait_for_function("document.querySelector('.diagram-card.open .diagram-svg').scrollLeft > 0")
            toggle.uncheck()
            card.locator("summary").click()
            self.assertEqual(card.locator("pre").inner_text(), "map")
            card.get_by_role("button", name="Close (Esc)").click()

    def test_review_panel_and_chapter_named_review(self):
        page = self.open("em-browser", "#review")
        self.assertEqual(page.locator("section.timeline:visible").get_attribute("data-chapter"), "review")
        self.assertGreater(page.locator("section.timeline:visible circle.review-dot.reviewed").count(), 0)
        page.goto(self.pages["em-browser"] + "#!review")
        page.wait_for_timeout(200)
        self.assertTrue(page.locator("#review-panel").is_visible())
        page.locator("#review-panel-body > .tabs [role=tab]", has_text="Questions").click()
        page.wait_for_timeout(150)
        page.get_by_role("tab", name="Closed questions").click()
        self.assertTrue(page.locator("#review-panel .review-question").first.is_visible())
        self.assertEqual(self.errors, [])

    def test_a_question_reference_opens_a_closed_question(self):
        folder = Path(self.dir.name)
        model = folder / "questions.yaml"
        model.write_text("slices:\n- id: example\n  type: state-view\n  read_model: example\n")
        review = folder / "review-questions.org"
        review.write_text("""* Open questions

** OPEN Q1 How does article lookup work?
See Q2 and Q99.

** DECIDED Q2 What happens on a miss?
*** Answer
Open =/wiki/=.
""")
        viewer = folder / "closed-questions.html"
        viewer.write_text(generate(model, review), encoding="utf-8")
        self.pages["closed-questions"] = viewer.as_uri()

        page = self.open("closed-questions", "#!review/Q1")
        closed_tab = page.get_by_role("tab", name="Closed questions")
        open_tab = page.get_by_role("tab", name="Open questions")
        closed = page.locator("#question-Q2")
        open_question = page.locator("#question-Q1")
        self.assertFalse(closed.is_visible())
        self.assertEqual(open_question.get_by_role("link").all_text_contents(), ["Q2"])
        closed_tab.click()
        closed.wait_for()
        open_tab.click()
        closed.wait_for(state="hidden")

        open_question.get_by_role("link", name="Q2").click()
        closed.wait_for()
        self.assertEqual(page.evaluate("location.hash"), "#!review/Q2")
        self.assertEqual(closed_tab.get_attribute("aria-selected"), "true")
        self.assertEqual(closed.locator(".review-answer code").inner_text(), "/wiki/")
        self.assertEqual(self.errors, [])

        open_tab.click()
        closed.wait_for(state="hidden")
        open_question.get_by_role("link", name="Q2").click()
        closed.wait_for()
        self.assertEqual(page.evaluate("location.hash"), "#!review/Q2")

        direct = self.open("closed-questions", "#!review/Q2")
        self.assertTrue(direct.locator("#question-Q2").is_visible())
        self.assertEqual(self.errors, [])

    def test_an_answered_question_stays_in_place_until_the_tab_is_switched(self):
        import socket
        import threading
        import time

        import uvicorn

        import review_server

        folder = Path(tempfile.mkdtemp(dir=self.dir.name))
        model = folder / "event-model.yaml"
        model.write_text("slices:\n- id: example\n  type: state-view\n  read_model: example\n")
        review = folder / "review.org"
        review.write_text("* Open questions\n\n** OPEN Q1 How does lookup work?\n\n** OPEN Q2 What on a miss?\n")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(review_server.create_app(model, {}, folder, "en", review),
                                               host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(setattr, server, "should_exit", True)
        while not server.started:
            time.sleep(0.05)
        self.pages["live-questions"] = f"http://127.0.0.1:{port}/"

        page = self.open("live-questions", "#!review")
        page.locator("#review-panel-body > .tabs [role=tab]", has_text="Questions").click()
        field = page.locator("#question-Q1 textarea")
        field.fill("By title")
        page.wait_for_function("document.querySelector('#question-Q1 textarea').classList.contains('review-comment-saved')",
                               timeout=8000)
        self.assertIn("DECIDED Q1", review.read_text())
        page.wait_for_timeout(1500)     # the file watcher has seen the change too
        self.assertTrue(field.is_visible())
        self.assertEqual(page.locator("#questions-open #question-Q1").count(), 1)
        self.assertEqual(page.locator("#question-Q1 > b").evaluate("e => getComputedStyle(e).textDecorationLine"),
                         "line-through")
        self.assertEqual(page.locator("#question-Q2 > b").evaluate("e => getComputedStyle(e).textDecorationLine"), "none")

        page.get_by_role("tab", name="Closed questions").click()
        page.locator("#questions-closed #question-Q1").wait_for()
        page.get_by_role("tab", name="Open questions").click()
        page.locator("#question-Q2").wait_for()
        self.assertEqual(page.locator("#questions-open #question-Q1").count(), 0)
        self.assertEqual(self.errors, [])

    # Review 2026-12-04 (navigation): views in the header, one side panel with Card | Review | Meeting tabs.
    def test_switching_to_review_keeps_the_selected_card(self):
        page = self.open("em-browser", "#review/s:check-review-slice")
        self.assertEqual(self.visible_detail(page), ["check-review-slice"])
        page.locator("header .panels button", has_text="Review").click()
        page.wait_for_timeout(150)
        self.assertTrue(page.locator("#review-panel").is_visible())
        self.assertEqual(self.visible_detail(page), [])
        self.assertEqual(page.evaluate("location.hash"), "#review/s:check-review-slice")
        page.locator(".side-tabs [role=tab]", has_text="Card").click()
        self.assertEqual(self.visible_detail(page), ["check-review-slice"])
        self.assertFalse(page.locator("#review-panel").is_visible())
        self.assertEqual(self.errors, [])

    def test_a_panel_opened_by_its_route_can_be_switched_and_closed(self):
        page = self.open("em-browser", "#!review/Q1")
        self.assertTrue(page.locator("#review-panel").is_visible())
        page.locator("header .panels button", has_text="Review").click()
        page.wait_for_timeout(150)
        self.assertFalse(page.locator("#side").is_visible())
        self.assertFalse(page.evaluate("location.hash").startswith("#!review"))
        page.locator("header .panels button", has_text="Review").click()
        page.wait_for_timeout(150)
        self.assertTrue(page.locator("#review-panel").is_visible())
        page.locator(".side-tabs .side-close").click()
        page.wait_for_timeout(150)
        self.assertFalse(page.locator("#side").is_visible())
        self.assertEqual(self.errors, [])

    def test_the_review_panel_stays_open_next_to_the_diagrams_view(self):
        page = self.open("em-browser", "#review")
        page.locator("header .panels button", has_text="Review").click()
        page.locator("header .views a", has_text="Diagrams").click()
        page.wait_for_timeout(200)
        self.assertTrue(page.locator("#diagrams-view").is_visible())
        self.assertTrue(page.locator("#review-panel").is_visible())
        self.assertFalse(page.locator("header .model-nav").is_visible())
        page.locator("header .views a", has_text="Event model").click()
        page.wait_for_timeout(200)
        self.assertEqual(page.evaluate("location.hash"), "#review")
        self.assertTrue(page.locator("#review-panel").is_visible())
        self.assertEqual(self.errors, [])

    def test_a_slash_typed_into_a_text_field_stays_in_the_field(self):
        page = self.open("library")
        page.evaluate("document.body.insertAdjacentHTML('beforeend', '<textarea id=t></textarea>')")
        page.locator("#t").click()
        page.keyboard.type("a/b")
        self.assertEqual(page.locator("#t").input_value(), "a/b")
        self.assertEqual(page.evaluate("document.activeElement.id"), "t")
        page.locator("#t").blur()
        page.keyboard.press("/")
        self.assertEqual(page.evaluate("document.activeElement.id"), "q")
        self.assertEqual(page.locator("#q").input_value(), "")
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
