"""Screens and approval (examples/em-browser/event-model.yaml, chapter `screens` and the review chapter's approval
slices; review 2026-11-30). One test per model scenario, named after it.
"""

import datetime
import hashlib
import os
import re
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import em_browser
import meeting
import screens

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "examples" / "library" / "event-model.yaml"
SALT = "@startsalt\n{+\n  <b>Catalogue\n  Search | \"pragmatic   \"\n  [Borrow] | [Back]\n}\n@endsalt\n"
HAS_PLANTUML = shutil.which("plantuml") is not None


def project(extra_yaml: str = "", files: dict | None = None):
    directory = tempfile.TemporaryDirectory()
    root = Path(directory.name)
    (root / ".git").mkdir()
    (root / "model").mkdir()
    text = LIBRARY.read_text(encoding="utf-8")
    if extra_yaml:
        text = text.replace("slices:\n", extra_yaml + "\nslices:\n", 1)
    (root / "model" / "event-model.yaml").write_text(text, encoding="utf-8")
    for name, content in (files or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content, encoding="utf-8")
    return directory, root


def screen_views(root, proposals=None):
    model = root / "model" / "event-model.yaml"
    cfg, base = em_browser.load_config(model, None)
    data = em_browser.build_model_data(model, cfg, base, "en", proposals=proposals)
    return {s["name"]: s for s in em_browser.page_data(data, None, None, cfg["_root"])["screenViews"]}


def page(root, review=None):
    model = root / "model" / "event-model.yaml"
    cfg, base = em_browser.load_config(model, None)
    return em_browser.build(model, cfg, base, "en", str(review) if review else None)[0]


def inline(mockup: str) -> str:
    return "screens:\n  catalogue:\n    mockup: |\n" + "".join(f"      {line}\n" for line in mockup.splitlines())


def fake_plantuml(root: Path, body: str) -> str:
    script = root / "fake-plantuml"
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


class RenderScreenMockup(unittest.TestCase):
    def setUp(self):
        self.directory, self.root = project(inline(SALT))
        self.addCleanup(self.directory.cleanup)

    @unittest.skipUnless(HAS_PLANTUML, "needs plantuml")
    def test_a_salt_mockup_is_rendered_to_svg_when_the_page_is_generated(self):
        mockup = screen_views(self.root)["catalogue"]["mockup"]
        self.assertTrue(mockup["svg"].startswith("<svg"))
        self.assertIn('class="mockup"><svg', page(self.root))

    @unittest.skipUnless(HAS_PLANTUML, "needs plantuml")
    def test_a_mockup_file_in_the_project_is_rendered_like_an_inline_mockup(self):
        directory, root = project("screens:\n  catalogue: {mockup_file: screens/catalogue.puml}\n",
                                  {"model/screens/catalogue.puml": SALT})
        self.addCleanup(directory.cleanup)
        self.assertTrue(screen_views(root)["catalogue"]["mockup"]["svg"].startswith("<svg"))

    def test_a_mockup_file_outside_the_project_is_refused(self):
        directory, root = project("screens:\n  catalogue: {mockup_file: ../../outside.puml}\n")
        self.addCleanup(directory.cleanup)
        mockup = screen_views(root)["catalogue"]["mockup"]
        self.assertIsNone(mockup["svg"])
        self.assertIn("outside project", mockup["error"])

    @unittest.skipUnless(HAS_PLANTUML, "needs plantuml")
    def test_an_unchanged_mockup_comes_from_the_cache(self):
        self.assertFalse(screen_views(self.root)["catalogue"]["mockup"]["cached"])
        with mock.patch("screens.subprocess.run") as run:
            self.assertTrue(screen_views(self.root)["catalogue"]["mockup"]["cached"])
        run.assert_not_called()
        digest = hashlib.sha256(SALT.strip("\n").encode()).hexdigest()
        self.assertTrue((self.root / ".em-browser" / "cache" / "mockups" / f"{digest}.svg").exists())

    def test_without_plantuml_the_mockup_source_is_shown_instead(self):
        with mock.patch("screens.plantuml", return_value=None):
            mockup = screens.render(SALT, None)
        self.assertEqual((mockup["svg"], mockup["error"]), (None, "PlantUML not found (Arch: pacman -S plantuml)"))
        self.assertIn("[Borrow]", mockup["source"])

    @unittest.skipUnless(HAS_PLANTUML, "needs plantuml")
    def test_a_mockup_plantuml_cannot_read_shows_its_error_next_to_the_source(self):
        mockup = screens.render("@startsalt\n{+ [Borrow\n@endsalt", None)
        self.assertIsNone(mockup["svg"])
        self.assertTrue(mockup["error"].startswith("PlantUML could not read the mockup"))
        self.assertIn("[Borrow", mockup["source"])

    def test_a_rendered_mockup_carries_no_scripts_or_outside_links(self):
        svg = ('<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(2)'
               '</script><a href="https://x.example"><rect onclick="go()" width="1"/></a><use href="#local"/>'
               '<foreignObject><div>x</div></foreignObject><?plantuml 1?></svg>')
        with mock.patch.dict(os.environ, {"EM_BROWSER_PLANTUML": fake_plantuml(self.root, f"cat <<'EOF'\n{svg}\nEOF")}):
            clean = screens.render(SALT, None)["svg"]
        for bad in ("<script", "onload", "onclick", "https://x.example", "foreignObject", "<?"):
            self.assertNotIn(bad, clean)
        self.assertIn('href="#local"', clean)

    def test_a_mockup_that_takes_too_long_is_stopped(self):
        with mock.patch.dict(os.environ, {"EM_BROWSER_PLANTUML": fake_plantuml(self.root, "sleep 30")}), \
                mock.patch("screens.TIMEOUT", 0.5):
            mockup = screens.render(SALT, None)
        self.assertEqual(mockup["error"], "PlantUML took longer than 0.5 s")


class ShowScreen(unittest.TestCase):
    def setUp(self):
        self.directory, self.root = project()
        self.addCleanup(self.directory.cleanup)

    def test_clicking_a_screen_card_opens_the_screen_not_the_slice(self):
        html = page(self.root)
        self.assertIn('href="#lending/screen:catalogue" class="card screen"', html)
        self.assertIn("""id="screen-catalogue" data-show='$target == "screen:catalogue"'""", html)

    def test_a_screen_used_by_several_slices_shows_what_it_sends_and_what_it_shows(self):
        s = screen_views(self.root)["catalogue"]
        self.assertEqual(s["sends"], [{"command": "loan/start", "slice": "borrow-copy"}])
        self.assertEqual(s["shows"], [{"read_model": "titles-with-availability", "slice": "catalogue-view"}])
        self.assertEqual(s["channels"], ["web", "mobile"])

    def test_a_screen_without_a_mockup_gets_a_sketch_drawn_from_the_model(self):
        s = screen_views(self.root)["catalogue"]
        form, view = s["sketch"]["forms"][0], s["sketch"]["views"][0]
        self.assertEqual([f"{i['name']} (date)" if i["kind"] == "date" else i["name"] for i in form["inputs"]],
                         ["loan", "copy", "member", "on (date)"])
        self.assertEqual(form["button"], "Loan Start")
        self.assertEqual((view["read_model"], view["kind"], [r[0]["text"] for r in view["rows"]]),
                         ("titles-with-availability", "fields", ["isbn", "copies", "available"]))
        self.assertEqual((s["mockup"], s["tabs"]), (None, ["sketch"]))

    def test_a_salt_mockup_is_shown_first_and_the_sketch_is_a_second_tab(self):
        directory, root = project(inline(SALT))
        self.addCleanup(directory.cleanup)
        self.assertEqual(screen_views(root)["catalogue"]["tabs"], ["mockup", "sketch"])
        html = page(root)
        self.assertIn(">Mockup</button>", html)
        self.assertIn(">From the model</button>", html)

    def test_an_image_link_is_shown_next_to_the_mockup_or_the_sketch(self):
        directory, root = project("screens:\n  catalogue: {image: 'https://example.org/catalogue.png'}\n"
                                  "  desk: {image: 'javascript:alert(1)'}\n")
        self.addCleanup(directory.cleanup)
        views = screen_views(root)
        self.assertEqual(views["catalogue"]["image"], "https://example.org/catalogue.png")
        self.assertIsNone(views["desk"]["image"])
        html = page(root)
        self.assertIn('<a href="https://example.org/catalogue.png" target="_blank" rel="noopener">', html)
        self.assertNotIn("<img", html)

    def test_the_static_file_shows_screens_offline(self):
        html = page(self.root)
        self.assertIn('id="screens"', html)
        self.assertIn("Loan Start</button>", html)
        self.assertNotIn("<script src", html)

    def test_escape_or_clicking_outside_closes_the_pop_up(self):
        html = page(self.root)
        self.assertIn('<div class="screen-backdrop" data-on:click="location.hash = $chap"></div>', html)
        self.assertIn("evt.key == 'Escape'", html)


class ScreensInProposals(unittest.TestCase):
    REVIEW = "#+TODO: TODO COMMENTED | ACCEPTED REJECTED\n#+consent: 2026-11-30 all\n\n* Decisions\n"
    CHANGE = "screens:\n  catalogue:\n    mockup: |\n      @startsalt\n      {+ Search | \"  \" }\n      @endsalt\n"

    def proposed(self):
        review, _ = meeting.add_note(self.REVIEW, "The search box goes above the table.",
                                     now=datetime.datetime(2026, 11, 30, 10, 0))
        review, _ = meeting.screen_pending(review, ROOT)
        return meeting.submit_proposal(review, LIBRARY.read_text(encoding="utf-8"), title="Search above the table",
                                       rationale="", based_on=["N1"], change=self.CHANGE)

    def test_a_proposal_may_add_or_change_a_screens_mockup(self):
        review, events = self.proposed()
        self.assertEqual(events[0]["change"], {"screens": ["catalogue"]})
        model = LIBRARY.read_text(encoding="utf-8")
        _, applied, _ = meeting.apply_accepted(review.replace("** TODO D1", "** ACCEPTED D1"), model,
                                               today=datetime.date(2026, 11, 30))
        import yaml
        self.assertIn("{+ Search", yaml.load(applied, em_browser.Loader)["screens"]["catalogue"]["mockup"])
        self.assertTrue(applied.endswith(model.split("slices:\n", 1)[1]))

    def test_a_proposed_mockup_is_shown_in_the_screen_pop_up_before_it_is_accepted(self):
        review, _ = self.proposed()
        directory, root = project()
        self.addCleanup(directory.cleanup)
        with mock.patch("screens.plantuml", return_value=None):
            s = screen_views(root, meeting.open_proposals(meeting.parse(review)))["catalogue"]
        self.assertEqual((s["tabs"], s["proposal"]["by"]), (["proposed", "sketch"], "D1"))


try:
    from starlette.testclient import TestClient

    import review_server
except ImportError:  # the [server] extra or httpx is not installed
    TestClient = None

READY = ("#+title: r\n\nIntroduction.\n\n* Decisions\n\n** ACCEPTED D1 Fine\n\n"
         "* Slices to review\n\n- [X] =borrow-copy= — ok\n")


@unittest.skipIf(TestClient is None, "needs the [server] extra and httpx")
class Approval(unittest.TestCase):
    def setUp(self):
        self.directory, self.root = project()
        self.addCleanup(self.directory.cleanup)
        self.review = self.root / "model" / "review.org"
        self.review.write_text(READY, encoding="utf-8")
        model = self.root / "model" / "event-model.yaml"
        cfg, base = em_browser.load_config(model, None)
        self.client = TestClient(review_server.create_app(model, cfg, base, "en", self.review))

    def post(self, **form):
        sha = hashlib.sha256(self.review.read_bytes()).hexdigest()
        return self.client.post("/api/review", data={"expected_sha256": sha, **form},
                                headers={"Datastar-Request": "true"})

    def test_a_ready_review_is_approved_with_one_click(self):
        self.post(approve="1")
        text = self.review.read_text(encoding="utf-8")
        self.assertIn(f"Introduction.\n\nApproved {datetime.date.today().isoformat()}\n\n* Decisions", text)
        self.assertTrue((self.root / "model" / "review.org.~1~").exists())

    def test_a_review_that_is_not_ready_cannot_be_approved(self):
        self.review.write_text(READY.replace("** ACCEPTED D1", "** TODO D1"), encoding="utf-8")
        response = self.post(approve="1")
        self.assertIn("not READY: D1 is still open", response.text)
        self.assertNotIn("Approved", self.review.read_text(encoding="utf-8"))

    def test_an_approval_based_on_an_outdated_file_is_refused(self):
        response = self.client.post("/api/review", data={"expected_sha256": "outdated", "approve": "1"},
                                    headers={"Datastar-Request": "true"})
        self.assertIn("review file changed", response.text)
        self.assertNotIn("Approved", self.review.read_text(encoding="utf-8"))

    def test_approving_an_approved_review_changes_nothing(self):
        self.review.write_text(READY.replace("Introduction.\n", "Introduction.\n\nApproved 2026-11-29\n"),
                               encoding="utf-8")
        before = self.review.read_text(encoding="utf-8")
        self.post(approve="1")
        self.assertEqual(self.review.read_text(encoding="utf-8"), before)

    def test_an_approval_is_withdrawn_by_removing_its_line(self):
        self.post(approve="1")
        self.post(withdraw="1")
        self.assertEqual(self.review.read_text(encoding="utf-8"), READY)

    def test_a_review_without_an_approval_has_nothing_to_withdraw(self):
        response = self.post(withdraw="1")
        self.assertIn("not-found", response.text)

    def test_approve_is_offered_next_to_the_review_title_on_every_tab(self):
        page_html = self.client.get("/").text
        heading = page_html[page_html.index('<div class="review-heading">'):page_html.index('<div class="tabs review-panel-tabs">')]
        self.assertIn(">Approve</button>", heading)
        self.assertEqual(page_html.count(">Approve</button>"), 1)
        self.post(approve="1")
        self.assertIn(">Withdraw approval</button>", self.client.get("/").text)

    def test_the_overview_shows_approve_while_ready_and_withdraw_once_approved(self):
        page_html = self.client.get("/").text
        self.assertIn(">Approve</button>", page_html)
        self.post(approve="1")
        self.assertIn(">Withdraw approval</button>", self.client.get("/").text)


if __name__ == "__main__":
    unittest.main()
