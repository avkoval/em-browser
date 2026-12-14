"""Decision pop-ups and switching review files (review examples/em-browser/review-2026-12-02-decision-popup.org;
slices announce-new-decision, list-review-files, switch-review-file, and new scenarios on change-review-decision and
start-review-server). One test per model scenario, named after it.

The stream's per-page comparison is ``review_server.popup_events``, tested here directly; the live stream itself is
checked in the browser.
"""

import datetime
import io
import os
import re
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import em_browser
import meeting
import voice
from test_meeting import CANCEL, MODEL
from test_voice import REVIEW, model_preview, NOW

try:
    from starlette.testclient import TestClient

    import review_server
except ImportError:      # the [server] extra is not installed
    TestClient = review_server = None

OLD_REVIEW = REVIEW.replace("#+title: library: voice review", "#+title: library: older review").replace(
    "#+consent: 2026-12-02 all participants\n", "#+date: 2026-11-30\n")
NEW_REVIEW = REVIEW.replace("#+consent: 2026-12-02 all participants\n",
                            "#+date: 2026-12-02\n#+consent: 2026-12-02 all participants\n")


def items_of(review):
    return meeting.announcements(meeting.parse(review))


def project():
    directory = tempfile.TemporaryDirectory()
    root = Path(directory.name)
    (root / ".git").mkdir()
    (root / "model").mkdir()
    (root / "model" / "event-model.yaml").write_text(MODEL, encoding="utf-8")
    (root / "model" / "review-2026-11-30-older.org").write_text(OLD_REVIEW, encoding="utf-8")
    (root / "model" / "review-2026-12-02-popup.org").write_text(NEW_REVIEW, encoding="utf-8")
    (root / "model" / "notes.org").write_text("* Notes\nnot a review\n", encoding="utf-8")
    return directory, root


def submitted(review, title="Members cancel reservations"):
    state = meeting.parse(review)
    review, _ = meeting.add_note(review, "Members cancel reservations themselves.", now=NOW)
    review, _ = meeting.screen_pending(review, Path("/"))
    review, events = meeting.submit_proposal(review, MODEL, title=title, rationale="", based_on="N1", change=CANCEL)
    return review, events[0]["decision"]


def patches(seen_review, new_review, popped=(), known=frozenset(), names=frozenset(), switched=False):
    events, seen, popped, known = review_server.popup_events(items_of(seen_review), set(popped), set(known),
                                                             items_of(new_review), set(names), switched=switched,
                                                             lang="en")
    return "".join(events), seen, popped, known


@unittest.skipIf(review_server is None, "needs the [server] extra")
class AnnounceNewDecision(unittest.TestCase):
    def test_a_new_decision_pops_up_on_every_open_page_with_its_title_state_and_origin(self):
        review, decision = submitted(REVIEW)
        html, _, popped, _ = patches(REVIEW, review)
        self.assertEqual(popped, {decision})
        self.assertIn("selector #popups", html)
        self.assertIn("mode prepend", html)
        self.assertIn(f'id="popup-{decision}"', html)
        self.assertIn(f"<b>{decision} Members cancel reservations</b>", html)
        self.assertIn(">TODO</span>", html)
        self.assertIn("agent proposal (N1)", html)
        self.assertIn("<code>adds cancel-reservation</code>", html)
        self.assertIn(f'href="#!review/{decision}"', html)
        # every page has its own stream, so every open page gets the same patch; the stack is on every page
        directory, root = project()
        self.addCleanup(directory.cleanup)
        model = root / "model" / "event-model.yaml"
        cfg, base = em_browser.load_config(model, None)
        app = review_server.create_app(model, cfg, base, "en", root / "model" / "review-2026-12-02-popup.org")
        page = TestClient(app).get("/").text
        self.assertIn('<div id="popups" class="popups" aria-live="polite"></div>', page)

    def test_a_change_heard_by_voice_shows_the_words_it_came_from_and_that_it_was_applied(self):
        review, _, _ = voice.apply(REVIEW, MODEL, model_preview(), confirmed_by="terminal", now=NOW)
        html, _, popped, _ = patches(REVIEW, review)
        self.assertIn("heard [12:40] Them: reserved copies are for that member only", html)
        self.assertIn(">ACCEPTED</span> · applied to the model", html)
        self.assertNotIn("Accept</button>", html)

    def test_decisions_that_existed_when_the_page_was_opened_do_not_pop_up(self):
        review, _ = submitted(REVIEW)
        html, _, popped, _ = patches(review, review)
        self.assertEqual((html, popped), ("", set()))

    def test_several_new_decisions_arrive_as_one_stack_newest_first(self):
        review = REVIEW
        for title in ("One", "Two", "Three", "Four"):
            review, _ = submitted(review, title)
        html, _, popped, _ = patches(REVIEW, review)
        self.assertEqual(len(popped), 4)
        self.assertEqual(html.count("mode prepend"), 4)         # each new one goes on top of the stack
        self.assertIn("$_pops.slice(0, 3).includes(", html)     # three shown at a time
        page = TestClient(self.app()).get("/").text
        self.assertIn("data-show=\"$_pops.length > 3\"", page)
        self.assertIn("'+' + ($_pops.length - 3) + ' more'", page)

    def app(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        model = root / "model" / "event-model.yaml"
        cfg, base = em_browser.load_config(model, None)
        app = review_server.create_app(model, cfg, base, "en", root / "model" / "review-2026-12-02-popup.org")
        app.state.local_hosts.add("testclient")
        self.root = root
        return app

    def test_a_pop_up_closes_with_its_button_or_escape_and_does_not_come_back(self):
        review, decision = submitted(REVIEW)
        html, _, _, _ = patches(REVIEW, review)
        closing = f"$_pops = $_pops.filter(x => x != '{decision}'); $_popclosed = [...$_popclosed, '{decision}']"
        self.assertIn(closing, html)
        self.assertIn(f"$_popclosed.includes('{decision}') ||", html)      # a closed one is not added again
        page = TestClient(self.app()).get("/").text
        self.assertIn("$_pops.length ? ($_popclosed = [...$_popclosed, $_pops[0]], $_pops = $_pops.slice(1))", page)

    def test_the_static_file_shows_no_pop_ups(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        model = root / "model" / "event-model.yaml"
        cfg, base = em_browser.load_config(model, None)
        html = em_browser.build(model, cfg, base, "en", str(root / "model" / "review-2026-12-02-popup.org"))[0]
        self.assertNotIn('id="popups"', html)

    def test_a_todo_proposals_pop_up_has_accept_and_reject_next_to_the_link(self):
        review, decision = submitted(REVIEW)
        html, _, _, _ = patches(REVIEW, review)
        self.assertIn(f'name="decision:{decision}" value="ACCEPTED"', html)
        self.assertIn(f'name="decision:{decision}" value="REJECTED"', html)
        self.assertIn(">Accept</button>", html)
        self.assertIn(">Reject</button>", html)
        self.assertIn(f'href="#!review/{decision}">Open</a>', html)

    def test_a_decision_made_elsewhere_updates_the_pop_up_and_removes_its_buttons(self):
        review, decision = submitted(REVIEW)
        accepted = review.replace(f"** TODO {decision} ", f"** ACCEPTED {decision} ")
        html, _, _, _ = patches(review, accepted, popped={decision})
        self.assertIn(f'id="popup-{decision}"', html)
        self.assertNotIn("mode prepend", html)                 # morphed in place
        self.assertIn(">ACCEPTED</span>", html)
        self.assertNotIn(">Accept</button>", html)
        html, _, _, _ = patches(review, accepted, popped=set())   # a page without that pop-up gets nothing
        self.assertEqual(html, "")

    def test_a_pop_up_stays_until_it_is_closed(self):
        review, _, _ = voice.apply(REVIEW, MODEL, model_preview(), confirmed_by="terminal", now=NOW)
        html, _, _, _ = patches(REVIEW, review)
        self.assertNotIn("setTimeout", html)
        self.assertNotIn("__delay", html)

    def test_a_new_open_question_pops_up_with_a_link_to_answer_it(self):
        review, _ = meeting.add_note(REVIEW, "Whether staff can cancel depends on the branch.", now=NOW)
        review, _ = meeting.screen_pending(review, Path("/"))
        review, _ = meeting.ask_question(review, "May staff cancel any reservation?", "N1")
        html, _, popped, _ = patches(REVIEW, review)
        self.assertEqual(popped, {"Q3"})
        self.assertIn("New question", html)
        self.assertIn("agent question (N1)", html)
        self.assertIn('href="#!review/Q3"', html)
        self.assertNotIn(">Accept</button>", html)


@unittest.skipIf(review_server is None, "needs the [server] extra")
class ChangeReviewDecision(unittest.TestCase):
    def test_a_proposal_accepted_from_its_pop_up_is_saved_and_applied_like_a_click_on_the_review_screen(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        path = root / "model" / "review-2026-12-02-popup.org"
        review, decision = submitted(NEW_REVIEW)
        path.write_text(review, encoding="utf-8")
        model = root / "model" / "event-model.yaml"
        cfg, base = em_browser.load_config(model, None)
        client = TestClient(review_server.create_app(model, cfg, base, "en", path))
        sha = em_browser.load_review(path, [])["sha256"]
        response = client.post("/api/review", data={"expected_sha256": sha, f"decision:{decision}": "ACCEPTED"},
                               headers={"Datastar-Request": "true"})
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"** ACCEPTED {decision} Members cancel reservations", path.read_text(encoding="utf-8"))
        self.assertIn("id: cancel-reservation", model.read_text(encoding="utf-8"))
        self.assertTrue(list((root / "model").glob("review-2026-12-02-popup.org.~*~")))
        stale = client.post("/api/review", data={"expected_sha256": sha, f"decision:{decision}": "REJECTED"},
                            headers={"Datastar-Request": "true"})
        self.assertIn(f'id="popup-error-{decision}"', stale.text)     # the reason shows in the pop-up too


@unittest.skipIf(review_server is None, "needs the [server] extra")
class ReviewFiles(unittest.TestCase):
    def setUp(self):
        self.directory, self.root = project()
        self.addCleanup(self.directory.cleanup)
        self.model = self.root / "model" / "event-model.yaml"
        cfg, base = em_browser.load_config(self.model, None)
        self.app = review_server.create_app(self.model, cfg, base, "en",
                                            self.root / "model" / "review-2026-12-02-popup.org")
        self.app.state.local_hosts.add("testclient")
        self.client = TestClient(self.app)

    def switch(self, name):
        return self.client.post("/api/review/switch", data={"file": name}, headers={"Datastar-Request": "true"})

    def test_the_review_files_next_to_the_model_are_listed_newest_first_with_their_state(self):
        files = em_browser.review_files(self.root / "model")
        self.assertEqual([f["file"] for f in files], ["review-2026-12-02-popup.org", "review-2026-11-30-older.org"])
        page = self.client.get("/").text
        self.assertIn("Review files (2)", page)
        self.assertIn("<b>review-2026-12-02-popup.org</b> <span class=\"meta\">current</span>", page)
        self.assertIn('value="review-2026-11-30-older.org"><button type="submit" class="link">', page)
        self.assertNotIn("notes.org", page)

    def test_a_decisions_heading_with_more_words_or_decisions_under_other_headings_make_a_review_file(self):
        folder = self.root / "model"
        (folder / "review-2026-12-03-words.org").write_text(
            "#+DATE: 2026-12-03\n* Decisions built into the model — approve or change\n** TODO D1 One\n",
            encoding="utf-8")
        (folder / "review-2026-12-04-parts.org").write_text(
            "#+DATE: 2026-12-04\n* Part A — cost\n** TODO D1 One\n* Part B — robustness\n** ACCEPTED D2 Two\n",
            encoding="utf-8")
        (folder / "todo.org").write_text("* Notes\n- TODO is not a heading\n", encoding="utf-8")
        names = [f["file"] for f in em_browser.review_files(folder)]
        self.assertEqual(names[:2], ["review-2026-12-04-parts.org", "review-2026-12-03-words.org"])  # #+DATE: counts
        self.assertNotIn("todo.org", names)
        self.assertNotIn("notes.org", names)

    def test_a_review_file_that_appears_while_the_reviewer_runs_is_offered_on_every_open_page(self):
        names = {"review-2026-12-02-popup.org"}
        html, _, _, known = patches(REVIEW, REVIEW, known=names, names=names | {"review-2026-12-03-search.org"})
        self.assertIn('id="popup-file-review-2026-12-03-search"', html)
        self.assertIn("New review", html)
        self.assertIn('name="file" value="review-2026-12-03-search.org"', html)
        self.assertIn("Open it</button>", html)
        self.assertIn("review-2026-12-03-search.org", known)

    def test_picking_another_review_file_switches_the_reviewer_without_a_restart(self):
        response = self.switch("review-2026-11-30-older.org")
        self.assertEqual(response.status_code, 200)
        self.assertIn("review-2026-11-30-older.org", response.text)
        page = self.client.get("/").text
        self.assertIn("<b>review-2026-11-30-older.org</b> <span class=\"meta\">current</span>", page)
        self.assertIn("review-2026-11-30-older.org", self.app.state.watch_names)
        # every page follows: its stream compares the new review's items without popping them up
        _, seen, popped, _ = patches(REVIEW, OLD_REVIEW, popped={"D9"}, switched=True)
        self.assertEqual((popped, set(seen)), (set(), set(items_of(OLD_REVIEW))))

    def test_a_file_that_is_not_a_review_file_next_to_the_model_is_refused(self):
        for name in ("../other/review.org", "notes.org", "missing.org"):
            response = self.client.post("/api/review/switch", data={"file": name})
            self.assertEqual((response.status_code, response.json()["error"]), (409, "not-found"))

    def test_switching_from_another_computer_is_refused(self):
        self.app.state.local_hosts.discard("testclient")
        response = self.client.post("/api/review/switch", data={"file": "review-2026-11-30-older.org"})
        self.assertEqual((response.status_code, response.json()["error"]), (409, "forbidden"))

    def test_an_agent_running_for_the_previous_review_keeps_running_for_it(self):
        import agent_runner
        with mock.patch.object(agent_runner, "running",
                               side_effect=lambda root, review: {"pid": 1} if review.stem.endswith("popup") else None):
            (self.root / ".em-browser").mkdir(exist_ok=True)
            (self.root / ".em-browser" / "agent-review-2026-12-02-popup.pid").write_text("{}")
            self.switch("review-2026-11-30-older.org")
            page = self.client.get("/").text
        self.assertIn("(still running for review-2026-12-02-popup.org)", page)


class StartReviewServer(unittest.TestCase):
    def test_without_a_review_option_the_newest_review_file_next_to_the_model_is_opened(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        started = {}

        def fake_start(argv, root_, host, port, review_path, model_path):
            started["review"] = review_path
            return 0
        import server_control
        with mock.patch.object(server_control, "start_background", side_effect=fake_start):
            em_browser.serve_review([str(root / "model" / "event-model.yaml"), "--background"])
        self.assertEqual(started["review"].name, "review-2026-12-02-popup.org")

    def started_review(self, root, argv, cwd=None):
        started = {}

        def fake_start(argv_, root_, host, port, review_path, model_path):
            started.update(review=review_path, model=model_path)
            return 0
        import server_control
        with mock.patch.object(server_control, "start_background", side_effect=fake_start), \
                mock.patch.object(Path, "cwd", return_value=cwd or root):
            em_browser.serve_review([*argv, "--background"])
        return started

    def test_without_a_review_option_the_newest_unapproved_review_file_is_opened(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        newest = root / "model" / "review-2026-12-02-popup.org"
        newest.write_text(newest.read_text(encoding="utf-8").replace("\n* ", "\nApproved 2026-12-03\n\n* ", 1),
                          encoding="utf-8")
        started = self.started_review(root, [str(root / "model" / "event-model.yaml")])
        self.assertEqual(started["review"].name, "review-2026-11-30-older.org")

    def test_when_every_review_file_is_approved_the_newest_one_is_opened(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        for f in (root / "model").glob("review-*.org"):
            f.write_text(f.read_text(encoding="utf-8").replace("\n* ", "\nApproved\n\n* ", 1), encoding="utf-8")
        started = self.started_review(root, [str(root / "model" / "event-model.yaml")])
        self.assertEqual(started["review"].name, "review-2026-12-02-popup.org")

    def test_without_a_model_argument_the_model_is_found_from_the_current_folder_up_to_the_repository(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        (root / "docs" / "deep").mkdir(parents=True)
        for cwd in (root, root / "model", root / "docs" / "deep"):
            started = self.started_review(root, [], cwd=cwd)
            self.assertEqual(started["model"], (root / "model" / "event-model.yaml").resolve())

    def test_without_a_model_argument_and_no_model_in_the_repository_the_start_says_so(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        (root / "model" / "event-model.yaml").unlink()
        with mock.patch.object(Path, "cwd", return_value=root), self.assertRaises(SystemExit), \
                mock.patch("sys.stderr"):
            em_browser.serve_review([])
        self.assertIsNone(em_browser.find_model(root))

    def test_without_a_review_option_and_without_review_files_the_start_says_what_is_missing(self):
        directory, root = project()
        self.addCleanup(directory.cleanup)
        for f in (root / "model").glob("review-*.org"):
            f.unlink()
        with self.assertRaises(SystemExit) as caught:
            em_browser.serve_review([str(root / "model" / "event-model.yaml")])
        self.assertEqual(str(caught.exception),
                         "no review file next to the model; give --review or `review` in em-browser.yaml")


if __name__ == "__main__":
    unittest.main()
