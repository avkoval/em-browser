"""Discussing a card in the meeting (examples/em-browser/event-model.yaml, chapter `meeting`; review 2026-11-30,
card discussion). One test per model scenario, named after it."""

import datetime
import shutil
import tempfile
import unittest
from pathlib import Path

import em_browser
import meeting

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "examples" / "library" / "event-model.yaml"
MODEL = LIBRARY.read_text(encoding="utf-8")
TODAY = datetime.date.today()
NOW = datetime.datetime.combine(TODAY, datetime.time(14, 5))
REVIEW = f"#+TODO: TODO COMMENTED | ACCEPTED REJECTED\n#+consent: {TODAY.isoformat()} all participants\n\n* Decisions\n"
CARDS = {"slice": {"borrow-copy", "return-copy", "remind-overdue"}, "screen": {"catalogue", "desk"}}
PLACES = {"slice": {"borrow-copy": "lending", "return-copy": "lending"}, "screen": {"catalogue": "catalogue"}}
CHANGE = MODEL.split("  - id: borrow-copy\n")[1].split("\n\n")[0]


def about_note(review, about, text="Members should see when the copy is due back."):
    review, events = meeting.add_note(review, text, now=NOW, about=about, cards=CARDS)
    review, _ = meeting.screen_pending(review, ROOT)
    return review, events


class NotesAboutACard(unittest.TestCase):
    def test_a_note_added_from_a_slices_panel_records_which_slice_it_is_about(self):
        review, events = about_note(REVIEW, {"slice": "borrow-copy"})
        self.assertEqual(events[0]["about"], {"slice": "borrow-copy"})
        self.assertIn(f"** N1 {TODAY} 14:05\n#+about: slice borrow-copy\n", review)
        self.assertEqual(meeting.parse(review)["notes"]["N1"]["about"], {"slice": "borrow-copy"})

    def test_a_note_added_from_a_screens_pop_up_records_which_screen_it_is_about(self):
        review, events = about_note(REVIEW, {"screen": "catalogue"}, "The search box goes above the table.")
        self.assertEqual(meeting.parse(review)["notes"]["N1"]["about"], {"screen": "catalogue"})

    def test_a_note_about_a_card_that_is_not_in_the_model_is_refused(self):
        with self.assertRaises(meeting.MeetingError) as caught:
            meeting.add_note(REVIEW, "x", now=NOW, about={"slice": "no-such-slice"}, cards=CARDS)
        self.assertEqual(caught.exception.category, "not-found")

    def test_a_note_about_a_card_shows_the_card_and_links_to_it(self):
        review, _ = about_note(REVIEW, {"slice": "borrow-copy"})
        note = meeting.discussion(meeting.parse(review), TODAY, PLACES)["notes"][0]
        self.assertEqual((note["about"], note["link"]), ("borrow-copy", "#lending/s:borrow-copy"))


class CardContextInTheInbox(unittest.TestCase):
    def test_a_note_about_a_slice_comes_with_that_slice_as_the_model_has_it_now(self):
        review, _ = about_note(REVIEW, {"slice": "borrow-copy"})
        review, _ = about_note(review, {"slice": "return-copy"}, "Returns need a receipt.")
        change = "replace_slices:\n  - id: borrow-copy\n" + CHANGE + "\n"
        review, _ = meeting.submit_proposal(review, MODEL, title="Due date", rationale="", based_on=["N2"],
                                            change=change.replace("lent for 21 days", "lent for 28 days"))
        note = meeting.inbox(meeting.parse(review), MODEL)["new_notes"][0]
        self.assertEqual(note["untrusted_text"], "Members should see when the copy is due back.")
        about = note["about"]
        self.assertEqual((about["slice"], about["chapter"], about["open_proposals"]), ("borrow-copy", "lending", ["D1"]))
        self.assertTrue(about["model_yaml"].startswith("- id: borrow-copy\n  chapter: lending"))

    def test_a_note_about_a_screen_comes_with_the_slices_that_use_it_and_its_mockup(self):
        model = MODEL.replace("slices:\n", "screens:\n  catalogue:\n    mockup: |\n      @startsalt\n      {+ x }\n"
                                           "      @endsalt\n\nslices:\n", 1)
        review, _ = about_note(REVIEW, {"screen": "catalogue"})
        about = meeting.inbox(meeting.parse(review), model)["new_notes"][0]["about"]
        self.assertEqual(about["slices"], ["catalogue-view", "borrow-copy"])
        self.assertIn("@startsalt", about["mockup"])

    def test_a_note_about_a_card_that_has_since_left_the_model_says_so(self):
        review, _ = about_note(REVIEW, {"slice": "remind-overdue"})
        model = MODEL.split("  - id: remind-overdue")[0]
        self.assertEqual(meeting.inbox(meeting.parse(review), model)["new_notes"][0]["about"],
                         {"slice": "remind-overdue", "missing": True})

    def test_a_note_without_a_card_has_no_about(self):
        review, _ = meeting.add_note(REVIEW, "General remark.", now=NOW)
        review, _ = meeting.screen_pending(review, ROOT)
        self.assertNotIn("about", meeting.inbox(meeting.parse(review), MODEL)["new_notes"][0])


try:
    from starlette.testclient import TestClient

    import review_server
except ImportError:  # the [server] extra or httpx is not installed
    TestClient = None


@unittest.skipIf(TestClient is None, "needs the [server] extra and httpx")
class ShowCardDiscussion(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        (self.dir / "model").mkdir()
        (self.dir / ".git").mkdir()
        shutil.copy(LIBRARY, self.dir / "model" / "event-model.yaml")
        self.review = self.dir / "model" / "review.org"
        self.review.write_text(REVIEW, encoding="utf-8")
        model = self.dir / "model" / "event-model.yaml"
        cfg, base = em_browser.load_config(model, None)
        self.app = review_server.create_app(model, cfg, base, "en", self.review)
        self.app.state.local_hosts.add("testclient")
        self.client = TestClient(self.app)
        self.headers = {"Datastar-Request": "true"}

    def detail(self, route):
        return self.client.get("/fragments/detail", params={"datastar": f'{{"route": "{route}"}}'},
                               headers=self.headers).text

    def add(self, about, text="Members should see when the copy is due back."):
        return self.client.post("/api/meeting/note", data={"text": text, "about": about}, headers=self.headers)

    def test_a_slices_panel_shows_its_discussion_with_a_field_for_the_next_note(self):
        response = self.add("slice:borrow-copy")
        self.assertIn('id="discuss-form-slice-borrow-copy"', response.text)    # the field comes back empty
        self.add("slice:return-copy", "Returns need a receipt.")
        html = self.detail("lending/s:borrow-copy")
        self.assertIn('id="discuss-slice-borrow-copy"', html)
        self.assertIn("Members should see when the copy is due back.", html)
        self.assertNotIn("Returns need a receipt.", html)
        self.assertIn('name="about" value="slice:borrow-copy"', html)
        self.assertIn("data-ignore-morph", html)

    def test_open_proposals_that_touch_the_slice_are_listed_with_it(self):
        self.add("slice:borrow-copy")
        review, _ = meeting.submit_proposal(
            self.review.read_text(encoding="utf-8"), MODEL, title="Due date", rationale="", based_on=["N1"],
            change=("replace_slices:\n  - id: borrow-copy\n" + CHANGE + "\n").replace("21 days", "28 days"))
        self.review.write_text(review, encoding="utf-8")
        html = self.detail("lending/s:borrow-copy")
        self.assertIn("change proposed: <a", html)
        self.assertIn(">D1</a> Due date", html)

    def test_the_screen_pop_up_has_the_same_discussion_for_the_screen(self):
        self.add("screen:catalogue", "The search box goes above the table.")
        page = self.client.get("/").text
        popup = page.split('id="screen-catalogue"')[1].split('class="screen-uses"')[0]
        self.assertIn('id="discuss-form-screen-catalogue"', popup)
        self.assertIn("The search box goes above the table.", popup)

    def test_without_consent_the_field_is_disabled_and_says_why(self):
        self.review.write_text(REVIEW.replace(f"#+consent: {TODAY.isoformat()} all participants\n", ""),
                               encoding="utf-8")
        html = self.detail("lending/s:borrow-copy")
        self.assertIn("Record that the participants were told (Meeting panel) to add notes.", html)
        self.assertRegex(html, r'<textarea[^>]*disabled')
        self.assertIn("consent missing", self.add("slice:borrow-copy").text)

    def test_recording_consent_enables_every_discuss_field_without_reloading_the_page(self):
        self.review.write_text(REVIEW.replace(f"#+consent: {TODAY.isoformat()} all participants\n", ""),
                               encoding="utf-8")
        page = self.client.get("/").text
        self.assertIn('"_consent": false', page)
        form = page.split('id="discuss-form-screen-catalogue"')[1].split("</form>")[0]
        self.assertEqual(form.count('data-attr:disabled="!$_consent"'), 2)     # field and button follow the signal
        response = self.client.post("/api/meeting/consent", data={"participants": "all participants"},
                                    headers=self.headers)
        self.assertIn('"_consent":true', response.text.replace(" ", ""))

    def test_a_card_with_notes_the_agent_has_not_answered_shows_a_marker_on_the_timeline(self):
        self.add("slice:borrow-copy")
        page = self.client.get("/").text
        card = page.split('data-id="cmd-borrow-copy"')[1].split("</a>")[0]
        self.assertIn('class="waiting-badge"', card)
        self.assertIn("✎ 1", card)

    def test_the_static_file_shows_no_discussion(self):
        self.add("slice:borrow-copy")
        model = self.dir / "model" / "event-model.yaml"
        cfg, base = em_browser.load_config(model, None)
        page, _, _ = em_browser.build(model, cfg, base, "en", str(self.review))
        self.assertNotIn('class="discuss"', page)
        self.assertNotIn("waiting-badge\"", page)

    def test_the_d_key_puts_the_cursor_in_the_discuss_field_of_the_open_card(self):
        html = self.detail("lending/s:borrow-copy")
        textarea = html.split('id="discuss-form-slice-borrow-copy"')[1].split("</textarea>")[0]
        self.assertIn("evt.key == 'd'", textarea)
        self.assertIn("el.checkVisibility()", textarea)
        self.assertIn("evt.ctrlKey && evt.key == 'Enter'", textarea)


if __name__ == "__main__":
    unittest.main()
