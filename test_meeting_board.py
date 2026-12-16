"""The meeting board (examples/em-browser/event-model.yaml, chapter `meeting`; review 2026-12-16, meeting board).

One test per model scenario, named after it (tools/model_check.py matches them): show-meeting-board,
expand-meeting-board, show-model-change-log, and the new scenarios of change-review-decision and
apply-accepted-proposal. The read models are checked on the domain functions and the served HTML; what only happens in
a browser (the m key, Escape, the remembered board, a card link) is driven with Playwright when it is installed.
"""

import datetime
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import em_browser
import meeting
from em_browser_ui import render_meeting_body
from test_meeting import CANCEL, MODEL, NOW, REVIEW, TODAY, borrow_copy_replacement, screened

try:
    from starlette.testclient import TestClient

    import review_server
except ImportError:          # the [server] extra
    TestClient = None

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

PLACES = {"slice": {"borrow-copy": "lending", "return-copy": "lending", "remind-overdue": "lending"},
          "screen": {"catalogue": "lending"}}
PREVIEW = {"slice": {**PLACES["slice"], "cancel-reservation": "lending"}, "screen": PLACES["screen"]}


def propose(review, notes, change=CANCEL, title="Add slice cancel-reservation"):
    review, events = meeting.submit_proposal(review, MODEL, title=title, rationale="Members asked for it.",
                                             based_on=notes, change=change)
    return review, events[0]["decision"]


def decide(review, decision, state):
    return review.replace(f"** TODO {decision} ", f"** {state} {decision} ", 1)


def applied(review, decision, at=NOW):
    review = decide(review, decision, "ACCEPTED")
    review, _, _ = meeting.apply_accepted(review, MODEL, today=at.date(), now=at)
    return review


def board(review, places=PLACES, preview=PREVIEW):
    state = meeting.parse(review)
    result = meeting.board(state, places, preview)
    result["notes"] = meeting.board_notes(meeting.discussion(state, TODAY, places)["notes"])
    return result


def panel(review: str, model: str = MODEL) -> str:
    """The Meeting panel's body as the server renders it, for a review and model in a temporary project."""
    folder = Path(tempfile.mkdtemp())
    (folder / "event-model.yaml").write_text(model, encoding="utf-8")
    (folder / "review.org").write_text(review, encoding="utf-8")
    cfg, base = em_browser.load_config(folder / "event-model.yaml", None)
    data = em_browser.preview_proposals(folder / "event-model.yaml", cfg, base, "en",
                                        em_browser.build_model_data(folder / "event-model.yaml", cfg, base, "en"),
                                        folder / "review.org")
    view, _ = em_browser.meeting_panel(data, folder / "review.org", None, "en")
    return render_meeting_body(view, lang="en")


class ShowMeetingBoard(unittest.TestCase):
    def test_the_board_has_one_column_per_step_of_a_note_in_the_order_a_note_travels(self):
        review, (n1, n2) = screened(REVIEW, "Members cancel reservations themselves.", "Depends on the branch.")
        review, d = propose(review, [n1])
        review, _ = meeting.ask_question(review, "Per branch or global?", [n2])
        html = panel(review)
        order = [html.index(f'id="board-col-{key}"') for key in ("notes", "proposals", "questions", "changes", "voice")]
        self.assertEqual(order, sorted(order))
        b = board(review)
        self.assertEqual([(n["note"], n["status"]) for n in b["notes"]["answered"]],
                         [(n2, "question Q2"), (n1, f"proposal {d}")])
        self.assertEqual([(p["decision"], p["state"]) for p in b["proposals"]], [(d, "TODO")])
        for option in ("TODO", "COMMENTED", "ACCEPTED", "REJECTED"):
            self.assertIn(f'name="decision:{d}" value="{option}"', html)
        self.assertIn('id="board-Q2"', html)

    def test_in_the_side_panel_the_same_columns_are_sections_one_under_another(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, _ = propose(review, [n1])
        html = panel(review)
        # one layout in the HTML; only main.board (the expanded board) turns the sections into columns
        self.assertEqual(html.count('class="board-col"'), 5)
        self.assertIn('Proposals <span class="review-tab-count">1</span>', html)
        css = (Path(em_browser.__file__).parent / "em_browser_ui" / "static" / "page.css").read_text()
        self.assertIn("main.board .meeting-board { display: grid; grid-template-columns: repeat(5", css)

    def test_a_notes_status_links_to_the_proposal_or_question_it_became(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, d = propose(review, [n1])
        self.assertEqual(board(review)["notes"]["answered"][0]["status_link"], d)
        html = panel(review)
        self.assertIn(f"getElementById('board-{d}')", html)
        self.assertIn(f'id="board-{d}"', html)

    def test_a_proposal_card_says_what_it_changes_and_links_to_its_dashed_cards_on_the_model(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, d = propose(review, [n1], change=CANCEL + borrow_copy_replacement())
        p = board(review)["proposals"][0]
        self.assertEqual(p["changes"], "adds cancel-reservation; changes borrow-copy")
        self.assertEqual([(c["kind"], c["name"], c["link"]) for c in p["cards"]],
                         [("added", "cancel-reservation", "#lending/s:cancel-reservation"),
                          ("changed", "borrow-copy", "#lending/s:borrow-copy")])
        html = panel(review)
        self.assertIn('href="#lending/s:cancel-reservation"', html)     # the dashed card, drawn before acceptance

    def test_an_accepted_proposal_leaves_the_proposals_column_and_appears_under_changes(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, d = propose(review, [n1])
        b = board(applied(review, d))
        self.assertEqual(b["proposals"], [])
        self.assertEqual([c["decision"] for c in b["changes"]], [d])

    def test_a_commented_proposal_stays_in_the_column_and_shows_the_comment_the_agent_is_answering(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, d = propose(review, [n1])
        review = decide(review, d, "COMMENTED").replace(
            "#+proposal:", "Web review comment: only before pickup\n#+proposal:", 1)
        p = board(review)["proposals"][0]
        self.assertEqual((p["decision"], p["state"], p["comments"]), (d, "COMMENTED", ["only before pickup"]))
        self.assertIn("only before pickup</textarea>", panel(review))

    def test_a_question_is_answered_on_the_board_and_the_answer_is_saved_to_the_review_file(self):
        html = panel(REVIEW)
        # the board's answer field posts the review editor's own field, under its own id
        self.assertIn('id="board-question:Q1"', html)
        self.assertIn('name="question:Q1"', html)
        if TestClient is None:
            self.skipTest("needs the [server] extra")
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "event-model.yaml").write_text(MODEL, encoding="utf-8")
            path = folder / "review.org"
            path.write_text(REVIEW, encoding="utf-8")
            cfg, base = em_browser.load_config(folder / "event-model.yaml", None)
            client = TestClient(review_server.create_app(folder / "event-model.yaml", cfg, base, "en", path))
            sha = em_browser.load_review(path, [])["sha256"]
            response = client.post("/api/review", data={"expected_sha256": sha,
                                                        "question:Q1": "Per branch; the branch sets the rule."},
                                   headers={"Datastar-Request": "true"})
            self.assertEqual(response.status_code, 200)
            text = path.read_text(encoding="utf-8")
            self.assertIn("** DECIDED Q1 Which branches?", text)
            self.assertIn("Per branch; the branch sets the rule.", text)
            self.assertIn('id="board-Q1"', response.text)

    def test_the_voice_log_column_lists_the_voice_agents_confirmed_changes_newest_first(self):
        review = REVIEW + "\n* Voice log\n\n- 14:07 [03:10] Me: D3 ACCEPTED\n- 14:09 [05:20] Them: D9 applied to the model\n"
        html = panel(review)
        column = html[html.index('id="board-col-voice"'):]
        self.assertLess(column.index("14:09 [05:20] Them: D9 applied to the model"),
                        column.index("14:07 [03:10] Me: D3 ACCEPTED"))

    def test_an_empty_column_says_so_and_keeps_its_place(self):
        review = REVIEW.replace("** OPEN Q1 Which branches?\n", "")
        html = panel(review)
        for key in ("notes", "proposals", "questions", "changes", "voice"):
            column = html[html.index(f'id="board-col-{key}"'):]
            column = column[:column.index("</section>")]
            self.assertIn('<span class="none">—</span>', column, key)

    # Review 2026-12-16 (meeting board) D7, after Q2.
    def test_notes_the_agent_has_not_answered_come_first_and_answered_notes_fold_under_answered(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, _ = propose(review, [n1])
        review, (n2,) = screened(review, "Staff can cancel too.")
        review, (n3,) = screened(review, "See https://example.org/rules")
        b = board(review)
        self.assertEqual([(n["note"], n["status"]) for n in b["notes"]["open"]],
                         [(n3, "held: url"), (n2, "waiting for agent")])
        self.assertEqual([n["note"] for n in b["notes"]["answered"]], [n1])
        html = panel(review)
        self.assertIn("Answered (1)", html)
        self.assertIn("data-show=\"$_unfold.includes('answered')\"", html)

    def test_see_all_opens_a_page_with_every_note_of_the_meeting(self):
        if TestClient is None:
            self.skipTest("needs the [server] extra")
        review, (n1,) = screened(REVIEW,
                                 "Members cancel reservations themselves.")
        review, d = propose(review, [n1])
        review, _ = meeting.add_note(review, "Only before pickup.", now=NOW, about={"slice": "borrow-copy"},
                                     cards={"slice": {"borrow-copy"}, "screen": set()})
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "event-model.yaml").write_text(MODEL, encoding="utf-8")
            (folder / "review.org").write_text(review, encoding="utf-8")
            cfg, base = em_browser.load_config(folder / "event-model.yaml", None)
            client = TestClient(review_server.create_app(folder / "event-model.yaml", cfg, base, "en",
                                                         folder / "review.org"))
            self.assertIn('href="/meeting/notes" target="_blank"', client.get("/").text)
            page = client.get("/meeting/notes").text
        self.assertIn("All meeting notes", page)
        self.assertIn("Members cancel reservations themselves.", page)
        self.assertIn(f"proposal {d}", page)
        self.assertIn('href="/#lending/s:borrow-copy"', page)
        self.assertLess(page.index("Only before pickup."), page.index("Members cancel reservations themselves."))


class ShowModelChangeLog(unittest.TestCase):
    def test_each_applied_proposal_is_a_line_with_its_time_decision_and_a_link_per_card_it_changed(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, d = propose(review, [n1], change=CANCEL + borrow_copy_replacement())
        review = applied(review, d, datetime.datetime.combine(datetime.date.today(), datetime.time(14, 5)))
        c = board(review, places=PREVIEW)["changes"][0]
        self.assertEqual((c["time"], c["decision"], c["title"]), ("14:05", d, "Add slice cancel-reservation"))
        self.assertEqual([(x["kind"], x["name"], x["link"]) for x in c["cards"]],
                         [("added", "cancel-reservation", "#lending/s:cancel-reservation"),
                          ("changed", "borrow-copy", "#lending/s:borrow-copy")])

    def test_changes_are_listed_newest_first(self):
        review, (n1, n2) = screened(REVIEW, "Members cancel reservations themselves.", "Remove reminders.")
        review, first = propose(review, [n1])
        review, second = propose(review, [n2], change="remove_slices: [remind-overdue]\n", title="No reminders")
        review = applied(review, second, datetime.datetime(2026, 12, 16, 14, 5))
        review = applied(review, first, datetime.datetime(2026, 12, 16, 14, 20))
        self.assertEqual([c["decision"] for c in board(review)["changes"]], [first, second])

    def test_a_removed_slice_is_named_without_a_link_crossed_out(self):
        review, (n1,) = screened(REVIEW, "Remove reminders.")
        review, d = propose(review, [n1], change="remove_slices: [remind-overdue]\n", title="No reminders")
        review = applied(review, d)
        self.assertEqual(board(review)["changes"][0]["cards"], [{"kind": "removed", "name": "remind-overdue", "link": None}])
        self.assertIn('class="board-card-ref removed"', panel(review))

    def test_screen_mockups_glossary_and_chapter_entries_are_named_in_the_line(self):
        cards = meeting.change_cards({"screens": {"catalogue": {"mockup": "…"}}, "glossary": {"hold": "…"},
                                      "chapters": [{"id": "fines", "title": "Fines"}]}, PLACES)
        self.assertEqual(cards, [{"kind": "mockup", "name": "catalogue", "link": "#lending/screen:catalogue"},
                                 {"kind": "glossary", "name": "hold", "link": None},
                                 {"kind": "chapter", "name": "fines", "link": None}])

    def test_a_proposal_that_could_not_be_applied_is_shown_with_its_reason(self):
        review, (n1,) = screened(REVIEW, "Reserved copies too.")
        review, d = propose(review, [n1], change=borrow_copy_replacement(), title="Borrow reserved copies")
        edited = MODEL.replace("a copy already out is a conflict", "a copy that is out is a conflict")   # changed since
        review, _, _ = meeting.apply_accepted(decide(review, d, "ACCEPTED"), edited, today=TODAY, now=NOW)
        b = board(review)
        self.assertEqual(b["changes"][0]["failed"], "borrow-copy changed since the proposal")
        self.assertEqual([p["decision"] for p in b["proposals"]], [d])      # still before the group
        self.assertIn("not applied: borrow-copy changed since the proposal", panel(review))

    def test_a_change_the_voice_agent_applied_says_it_was_heard(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, d = propose(review, [n1])
        review = review.replace("#+proposal:", "#+heard: [12:40] Them: members cancel themselves\n#+proposal:", 1)
        review = applied(review, d)
        self.assertEqual(board(review)["changes"][0]["heard"], "[12:40] Them")
        self.assertIn("heard [12:40] Them", panel(review))

    def test_a_proposal_applied_before_times_were_recorded_shows_its_date(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, d = propose(review, [n1])
        review = decide(review, d, "ACCEPTED").replace("#+proposal:", "#+applied: 2026-12-02 model 3f9a1c2b7d40\n#+proposal:", 1)
        self.assertEqual(board(review)["changes"][0]["time"], "2026-12-02")


class ApplyAcceptedProposalTime(unittest.TestCase):
    def test_an_applied_proposal_records_the_date_and_time_it_was_written_into_the_model(self):
        review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
        review, d = propose(review, [n1])
        review = applied(review, d, datetime.datetime(2026, 12, 16, 14, 5))
        self.assertRegex(review, r"#\+applied: 2026-12-16 14:05 model [0-9a-f]{12}")


@unittest.skipIf(TestClient is None, "needs the [server] extra")
class ChangeReviewDecisionFromBoard(unittest.TestCase):
    def test_a_proposal_accepted_on_the_meeting_board_is_saved_and_applied_like_a_click_on_the_review_screen(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            model = folder / "event-model.yaml"
            model.write_text(MODEL, encoding="utf-8")
            path = folder / "review.org"
            review, (n1,) = screened(REVIEW, "Members cancel reservations themselves.")
            review, d = propose(review, [n1])
            path.write_text(review, encoding="utf-8")
            cfg, base = em_browser.load_config(model, None)
            client = TestClient(review_server.create_app(model, cfg, base, "en", path))
            page = client.get("/").text
            board_html = page[page.index('id="board-col-proposals"'):]
            self.assertIn(f'name="decision:{d}" value="ACCEPTED"', board_html)
            sha = em_browser.load_review(path, [])["sha256"]
            response = client.post("/api/review", data={"expected_sha256": sha, f"decision:{d}": "ACCEPTED"},
                                   headers={"Datastar-Request": "true"})
            self.assertEqual(response.status_code, 200)
            self.assertIn(f"** ACCEPTED {d} ", path.read_text(encoding="utf-8"))
            self.assertIn("id: cancel-reservation", model.read_text(encoding="utf-8"))
            self.assertIn(f'id="board-change-{d}"', response.text)       # the Changes column, patched at once


class ExpandMeetingBoardStatic(unittest.TestCase):
    def test_the_static_file_has_no_board(self):
        from test_render import EXAMPLES, generate
        page = generate(*EXAMPLES[0])
        self.assertNotIn('class="meeting-board"', page)
        self.assertNotIn("em-meeting-board", page)
        self.assertNotIn("evt.key == 'm'", page)

    def test_the_board_shows_the_agent_and_voice_status_above_the_columns_and_the_note_field_stays_at_hand(self):
        if TestClient is None:
            self.skipTest("needs the [server] extra")
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "event-model.yaml").write_text(MODEL, encoding="utf-8")
            (folder / "review.org").write_text(REVIEW, encoding="utf-8")
            cfg, base = em_browser.load_config(folder / "event-model.yaml", None)
            page = TestClient(review_server.create_app(folder / "event-model.yaml", cfg, base, "en",
                                                       folder / "review.org")).get("/").text
        self.assertLess(page.index('id="meeting-note-form"'), page.index('class="meeting-board-head"'))
        self.assertLess(page.index('class="meeting-board-head"'), page.index('class="meeting-board"'))
        css = (Path(em_browser.__file__).parent / "em_browser_ui" / "static" / "page.css").read_text()
        self.assertIn("main.board .board-col-body { overflow-y: auto;", css)


@unittest.skipIf(sync_playwright is None or TestClient is None, "needs playwright and the [server] extra")
class ExpandMeetingBoard(unittest.TestCase):
    """The m key, Escape, the header button, card links and the remembered board, in a real browser."""

    @classmethod
    def setUpClass(cls):
        import os

        import uvicorn
        cls.dir = tempfile.TemporaryDirectory()
        folder = Path(cls.dir.name)
        (folder / "event-model.yaml").write_text(MODEL, encoding="utf-8")
        review, (n1,) = screened(REVIEW,
                                 "Members cancel reservations themselves.")
        review, d = propose(review, [n1])
        review, model, _ = meeting.apply_accepted(decide(review, d, "ACCEPTED"), MODEL, today=TODAY, now=NOW)
        (folder / "review.org").write_text(review, encoding="utf-8")
        (folder / "event-model.yaml").write_text(model, encoding="utf-8")
        cfg, base = em_browser.load_config(folder / "event-model.yaml", None)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.server = uvicorn.Server(uvicorn.Config(
            review_server.create_app(folder / "event-model.yaml", cfg, base, "en", folder / "review.org"),
            host="127.0.0.1", port=port, log_level="warning"))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        while not cls.server.started:
            time.sleep(0.05)
        cls.url = f"http://127.0.0.1:{port}/"
        cls.playwright = sync_playwright().start()
        executable = os.environ.get("EM_BROWSER_CHROMIUM")
        cls.browser = cls.playwright.chromium.launch(**({"executable_path": executable} if executable else {}))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.should_exit = True
        cls.thread.join(5)
        cls.dir.cleanup()

    def open(self, hash_="#lending"):
        context = self.browser.new_context(viewport={"width": 1400, "height": 900})
        self.addCleanup(context.close)
        page = context.new_page()
        self.errors = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.goto(self.url + hash_)
        page.wait_for_timeout(400)
        return page

    def expanded(self, page):
        page.wait_for_timeout(150)
        return "board" in (page.locator("main").get_attribute("class") or "")

    def test_the_m_key_opens_the_meeting_panel_expanded_over_the_whole_window(self):
        page = self.open()
        self.assertFalse(page.locator("#meeting-panel").is_visible())
        page.keyboard.press("m")
        self.assertTrue(self.expanded(page))
        self.assertTrue(page.locator("#meeting-panel").is_visible())
        self.assertFalse(page.locator("#canvas").is_visible())
        boxes = [page.locator(f"#board-col-{k}").bounding_box() for k in ("notes", "proposals", "changes")]
        self.assertLess(boxes[0]["x"], boxes[1]["x"])
        self.assertAlmostEqual(boxes[0]["y"], boxes[2]["y"], delta=2)       # side by side
        self.assertEqual(self.errors, [])

    def test_m_again_or_escape_shrinks_the_board_back_to_the_side_panel(self):
        page = self.open()
        page.keyboard.press("m")
        page.keyboard.press("m")
        self.assertFalse(self.expanded(page))
        self.assertTrue(page.locator("#meeting-panel").is_visible())
        page.keyboard.press("m")
        page.keyboard.press("Escape")
        self.assertFalse(self.expanded(page))
        self.assertTrue(page.locator("#meeting-panel").is_visible())
        self.assertTrue(page.locator("#canvas").is_visible())
        self.assertEqual(self.errors, [])

    def test_m_typed_in_a_text_field_is_text_not_the_shortcut(self):
        page = self.open("#!meeting")
        page.evaluate("document.body.insertAdjacentHTML('beforeend', '<textarea id=t></textarea>')")
        page.locator("#t").click()
        page.keyboard.type("m")
        self.assertFalse(self.expanded(page))
        self.assertEqual(page.locator("#t").input_value(), "m")

    def test_a_button_in_the_panel_header_expands_and_shrinks_the_board(self):
        page = self.open("#!meeting")
        button = page.locator(".meeting-title button")
        self.assertEqual(button.inner_text(), "Expand")
        button.click()
        self.assertTrue(self.expanded(page))
        self.assertEqual(button.inner_text(), "Shrink")
        button.click()
        self.assertFalse(self.expanded(page))

    def test_a_card_link_on_the_expanded_board_shrinks_it_and_jumps_to_the_card_on_the_model(self):
        page = self.open()
        page.keyboard.press("m")
        page.locator("#board-col-changes a", has_text="cancel-reservation").click()
        page.wait_for_timeout(300)
        self.assertFalse(self.expanded(page))
        self.assertEqual(page.evaluate("location.hash"), "#lending/s:cancel-reservation")
        self.assertTrue(page.locator("#meeting-panel").is_visible())
        card = page.locator("a.card[data-id=cmd-cancel-reservation]")
        self.assertNotIn("dim", card.get_attribute("class"))                  # the slice stands out, the rest is dimmed
        self.assertGreater(page.locator("a.card.dim").count(), 0)
        self.assertTrue(card.evaluate("e => (r => r.right > 0 && r.left < innerWidth)(e.getBoundingClientRect())"))
        self.assertEqual(self.errors, [])

    # Review 2026-12-16 (meeting board) D6, after Q1.
    def test_the_expanded_board_is_remembered_in_this_browser_and_comes_back_after_a_reload(self):
        page = self.open()
        page.keyboard.press("m")
        self.assertTrue(self.expanded(page))
        self.assertEqual(page.evaluate("localStorage.getItem('em-meeting-board')"), "1")
        page.reload()
        page.wait_for_timeout(400)
        self.assertTrue(self.expanded(page))
        page.keyboard.press("Escape")
        self.assertEqual(page.evaluate("localStorage.getItem('em-meeting-board')"), "0")


if __name__ == "__main__":
    unittest.main()
