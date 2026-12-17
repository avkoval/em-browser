"""Tick all slices (review 2026-12-17; model slice `check-all-review-slices`). One test per scenario, named after it.

The button is a form of hidden `slice:<id>=true` fields posted through the review editor's existing save, so the
server side is the same one-save path as a single tick; the browser's own confirm() asks first.
"""

import os
import re
import tempfile
import unittest
from pathlib import Path

import em_browser
from test_check_gate import MODEL

try:
    from starlette.testclient import TestClient

    import review_server
except ImportError:
    TestClient = None

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

REVIEW = """#+TODO: TODO COMMENTED | ACCEPTED REJECTED
#+TODO: OPEN | DECIDED

* Decisions

** ACCEPTED D1 Loans last 21 days

* Slices to review [1/3]

- [ ] =borrow-copy= — lending
- [X] =return-copy= — returning
- [ ] =remind-overdue= — reminders
"""
FORM = re.compile(r'<form class="review-tick-all".*?</form>', re.S)


class Project:
    def __init__(self, test, review=REVIEW):
        directory = tempfile.TemporaryDirectory()
        test.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.model = self.folder / "event-model.yaml"
        self.model.write_text(MODEL, encoding="utf-8")
        self.review = self.folder / "review.org"
        self.review.write_text(review, encoding="utf-8")
        cfg, base = em_browser.load_config(self.model, None)
        self.client = TestClient(review_server.create_app(self.model, cfg, base, "en", self.review))

    def form(self):
        found = FORM.search(self.client.get("/").text)
        return found.group(0) if found else None

    def tick_all(self, sha=None):
        fields = dict(re.findall(r'name="(slice:[^"]+)" value="(true)"', self.form()))
        sha = sha or em_browser.load_review(self.review, [])["sha256"]
        return self.client.post("/api/review", data={"expected_sha256": sha, **fields},
                                headers={"Datastar-Request": "true"})

    def ticks(self):
        return {sid: mark for mark, sid in re.findall(r"- \[([ X])\] =([^=]+)=", self.review.read_text(encoding="utf-8"))}


@unittest.skipIf(TestClient is None, "needs the [server] extra")
class CheckAllReviewSlices(unittest.TestCase):
    def test_one_click_ticks_every_unticked_slice_of_the_checklist_in_one_save(self):
        p = Project(self)
        self.assertIn("Tick all 2 unticked slices?", p.form())
        self.assertEqual(p.tick_all().status_code, 200)
        self.assertEqual(re.findall(r"- \[(.)\] =", p.review.read_text()), ["X", "X", "X"])
        self.assertEqual(len(list(p.folder.glob("review.org.~*~"))), 1)          # one save, one backup
        self.assertEqual(em_browser.load_review(p.review, ["borrow-copy", "return-copy", "remind-overdue"])["summary"]["checked"], 3)

    def test_a_checklist_slice_missing_from_the_model_is_left_unticked_and_keeps_blocking(self):
        p = Project(self, REVIEW + "- [ ] =no-such-slice= — gone\n")
        self.assertNotIn("slice:no-such-slice", p.form())
        p.tick_all()
        ticks = re.findall(r"- \[(.)\] =([^=]+)=", p.review.read_text())
        self.assertIn((" ", "no-such-slice"), ticks)
        data = em_browser.build_model_data(p.model, {"_root": p.folder}, p.folder, "en")
        self.assertEqual(em_browser.load_review(p.review, data["slices"])["status"], "BLOCKED")

    def test_the_button_asks_first_and_does_nothing_when_the_question_is_declined(self):
        p = Project(self)
        self.assertRegex(p.form(), r"confirm\(\"Tick all 2 unticked slices\?\"\) &amp;&amp; @post|"
                                   r"confirm\(\"Tick all 2 unticked slices\?\"\) && @post")
        Browser.check(self, p)

    def test_a_review_file_changed_meanwhile_is_refused_like_any_save(self):
        p = Project(self)
        before = p.review.read_text()
        response = p.tick_all(sha="0" * 64)
        self.assertIn("review file changed", response.text.lower())
        self.assertEqual(p.review.read_text(), before)

    def test_with_every_slice_ticked_the_button_is_not_offered(self):
        p = Project(self, REVIEW.replace("- [ ]", "- [X]"))
        self.assertIsNone(p.form())

    def test_the_offline_page_has_no_button(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "event-model.yaml").write_text(MODEL, encoding="utf-8")
            (folder / "review.org").write_text(REVIEW, encoding="utf-8")
            page, _, _ = em_browser.build(folder / "event-model.yaml", {"_root": folder}, folder, "en",
                                          folder / "review.org", None, False)
        self.assertNotIn("review-tick-all", page.split("</style>", 1)[1])


class Browser:
    """The confirm() question in Chromium: declined, nothing changes; accepted, all are ticked."""

    @staticmethod
    def check(test, p):
        if sync_playwright is None:
            return
        import socket
        import threading
        import time

        import uvicorn
        cfg, base = em_browser.load_config(p.model, None)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(review_server.create_app(p.model, cfg, base, "en", p.review),
                                               host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.05)
        try:
            with sync_playwright() as pw:
                executable = os.environ.get("EM_BROWSER_CHROMIUM")
                try:
                    browser = pw.chromium.launch(**({"executable_path": executable} if executable else {}))
                except Exception as exc:
                    test.skipTest(f"no Chromium: {str(exc).splitlines()[0]}")
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{port}/#!review")
                page.locator("[role=tab]", has_text="Slices").first.click()
                button = page.locator(".review-tick-all button")
                page.once("dialog", lambda d: d.dismiss())
                button.click()
                page.wait_for_timeout(800)
                test.assertEqual(p.ticks()["borrow-copy"], " ")
                page.once("dialog", lambda d: d.accept())
                button.click()
                page.wait_for_function("!document.querySelector('.review-tick-all')", timeout=8000)
                test.assertEqual(set(p.ticks().values()), {"X"})
                browser.close()
        finally:
            server.should_exit = True
            thread.join(5)


if __name__ == "__main__":
    unittest.main()
