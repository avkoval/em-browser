"""The rendering contract: Python renders every view; the page carries no hand-written JavaScript (review D1, D2, D8)."""

import hashlib
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

import em_browser
from em_browser_ui import STATIC

ROOT = Path(__file__).resolve().parent
EXAMPLES = [
    (ROOT / "examples" / "library" / "event-model.yaml", None),
    (ROOT / "examples" / "em-browser" / "event-model.yaml", ROOT / "examples" / "em-browser" / "review-2026-11-28-datastar.org"),
]
SCRIPT = re.compile(r"<script\b[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE)
INLINE_HANDLER = re.compile(r"<[^>]*\son[a-z]+\s*=", re.IGNORECASE)


def generate(model, review=None, editable=False):
    cfg, base = em_browser.load_config(model, None)
    page, _, _ = em_browser.build(model, cfg, base, "en", str(review) if review else None, None, editable)
    return page


class NoHandWrittenJavaScript(unittest.TestCase):
    def assert_only_datastar(self, page):
        scripts = SCRIPT.findall(page)
        self.assertEqual(len(scripts), 1, "the page has exactly one script: the vendored Datastar bundle")
        self.assertEqual(scripts[0].strip(), (STATIC / "datastar.js").read_text(encoding="utf-8").strip())
        self.assertIsNone(INLINE_HANDLER.search(page), "no inline on*= handlers")
        self.assertNotIn("javascript:", page)

    def test_static_pages(self):
        for model, review in EXAMPLES:
            with self.subTest(model=model.parent.name):
                self.assert_only_datastar(generate(model, review))

    def test_vendored_bundle_is_the_pinned_release(self):
        bundle = (STATIC / "datastar.js").read_bytes()
        license_text = (STATIC / "datastar.LICENSE.md").read_text(encoding="utf-8")
        self.assertIn(hashlib.sha256(bundle).hexdigest(), license_text)
        self.assertTrue(bundle.startswith(b"// Datastar v1.0.5"))
        for name in ("datastar.js", "basecoat.css", "page.css"):
            text = (STATIC / name).read_text(encoding="utf-8").lower()
            self.assertNotIn("</script", text, f"{name} can be inlined")
            self.assertNotIn("</style", text, f"{name} can be inlined")


class EveryViewIsRendered(unittest.TestCase):
    def test_static_page_has_a_detail_for_every_slice_event_and_arrow(self):
        for model, review in EXAMPLES:
            with self.subTest(model=model.parent.name):
                page = generate(model, review)
                cfg, base = em_browser.load_config(model, None)
                data = em_browser.build_model_data(model, cfg, base, "en")
                targets = set()
                for match in re.finditer(r"""class="detail" data-show='(\[.*?\])\.includes""", page):
                    targets.update(yaml.safe_load(match.group(1).replace("\\u0027", "'")))
                for sid in data["slices"]:
                    self.assertIn(f"s:{sid}", targets)
                for chapter in data["chapters"]:
                    for node in chapter["nodes"]:
                        self.assertIn(node["id"], targets)
                    for edge in chapter["edges"]:
                        self.assertIn(f"{edge['a']}~{edge['b']}", targets)

    def test_chapter_named_like_a_built_in_view_is_a_chapter(self):
        page = generate(*EXAMPLES[1])
        self.assertIn('"review"', re.search(r'"_chapters": (\[[^\]]*\])', page).group(1))
        self.assertIn("$route == '!review'", page)


class CheckCommand(unittest.TestCase):
    """`em-browser check`: exit 0 approved and READY, 1 needs work or approval, 2 BLOCKED or unloadable."""

    def run_check(self, review_text=None, model=EXAMPLES[0][0]):
        import contextlib
        import io
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # The review must be inside the model's project (review 2026-11-29 D11), so both go into one folder.
        model = Path(shutil.copy(model, directory.name))
        args = [str(model), "--json"]
        if review_text is not None:
            review = Path(directory.name) / "review.org"
            review.write_text(review_text, encoding="utf-8")
            args += ["--review", str(review)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = em_browser.check(args)
        return code, out.getvalue()

    def test_exit_codes(self):
        done = "* Decisions\n\n** ACCEPTED D1 Fine\n\n* Slices\n\n- [X] =borrow-copy= — ok\n"
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual(self.run_check(done + "\nApproved 2026-11-28\n")[0], 0)
        code, out = self.run_check(done)
        self.assertEqual(code, 1)
        self.assertIn("no `Approved", out)
        code, out = self.run_check(done.replace("ACCEPTED", "TODO"))
        self.assertEqual(code, 1)
        self.assertIn('"D1"', out)
        self.assertEqual(self.run_check(done.replace("borrow-copy", "no-such-slice"))[0], 2)

    def test_unloadable_model(self):
        with tempfile.TemporaryDirectory() as directory:
            broken = Path(directory) / "event-model.yaml"
            broken.write_text("slices: [x", encoding="utf-8")
            code, out = self.run_check(model=broken)
        self.assertEqual(code, 2)
        self.assertIn("model cannot be loaded", out)


try:
    from starlette.testclient import TestClient

    import review_server
except ImportError:  # the [server] extra or httpx is not installed
    TestClient = None


@unittest.skipIf(TestClient is None, "needs the [server] extra and httpx")
class ReviewServerFragments(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        model, _ = EXAMPLES[1]
        shutil.copy(model, self.dir / "event-model.yaml")
        self.review = self.dir / "review.org"
        self.review.write_text("* Decisions\n\n** TODO D1 Something\n\n* Slices to review\n\n"
                               "- [ ] =read-review= — read\n\n* Open questions\n\n** OPEN Q1 Theme\nWhich?\n",
                               encoding="utf-8")
        app = review_server.create_app(self.dir / "event-model.yaml", {}, self.dir, "en", self.review)
        self.client = TestClient(app)

    def test_served_page_has_no_hand_written_javascript_and_no_pre_rendered_details(self):
        page = self.client.get("/").text
        NoHandWrittenJavaScript().assert_only_datastar(page)
        self.assertIn("@get('/fragments/detail')", page)
        self.assertNotIn('class="detail"', page)

    def test_detail_is_rendered_on_request(self):
        response = self.client.get("/fragments/detail", params={"datastar": '{"route": "review/s:read-review"}'},
                                   headers={"Datastar-Request": "true"})
        self.assertIn("event: datastar-patch-elements", response.text)
        self.assertIn("selector #detail", response.text)
        self.assertIn("<h2>read-review</h2>", response.text)

    def test_a_form_save_answers_with_fragment_patches(self):
        sha = hashlib.sha256(self.review.read_bytes()).hexdigest()
        response = self.client.post("/api/review", data={"expected_sha256": sha, "decision:D1": "ACCEPTED"},
                                    headers={"Datastar-Request": "true"})
        self.assertIn("** ACCEPTED D1", self.review.read_text(encoding="utf-8"))
        self.assertIn('id="review-panel-body"', response.text)
        self.assertIn("datastar-patch-signals", response.text)
        self.assertTrue((self.dir / "review.org.~1~").exists())

    def test_a_stale_save_shows_the_error_and_the_real_state(self):
        response = self.client.post("/api/review", data={"expected_sha256": "stale", "decision:D1": "ACCEPTED"},
                                    headers={"Datastar-Request": "true"})
        self.assertIn("** TODO D1", self.review.read_text(encoding="utf-8"))
        self.assertIn('id="review-save-error"', response.text)
        self.assertIn("review file changed", response.text)


if __name__ == "__main__":
    unittest.main()
