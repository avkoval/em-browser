"""The rendering contract: Python renders every view; the page carries no hand-written JavaScript (review D1, D2, D8)."""

import hashlib
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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


def generate(model, review=None, editable=False, lang="en"):
    cfg, base = em_browser.load_config(model, None)
    page, _, _ = em_browser.build(model, cfg, base, lang, str(review) if review else None, None, editable)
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
        self.assertIn("r == '!review' || r.startsWith('!review/') ? 'review'", page)



class RequirementsMapping(unittest.TestCase):
    def test_the_register_shows_every_requirement_with_links_to_its_model_slices(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            model = folder / "event-model.yaml"
            model.write_text("""slices:
  - id: one
    chapter: tests
    req: [R-01, R-01, R-99]
  - id: two
    chapter: tests
    req: [R-01]
""", encoding="utf-8")
            (folder / "em-browser.yaml").write_text("requirements: [reqs.csv]\n", encoding="utf-8")
            (folder / "reqs.csv").write_text(
                "code,text,reference,source,status\n"
                "R-01,One & two,Task 769,https://example.com/769,For review\n"
                "R-02,Unlinked requirement,,javascript:alert(1),\n", encoding="utf-8",
            )
            page = generate(model)
            def row(code):
                return re.search(rf'<tr id="!requirements/{code}".*?</tr>', page, re.DOTALL).group()

            linked = row("R-01")
            self.assertIn("One &amp; two", linked)
            self.assertEqual(linked.count('href="#tests/s:one"'), 1)
            self.assertIn('href="#tests/s:two"', linked)
            self.assertIn('href="https://example.com/769"', linked)
            self.assertIn("For review", linked)
            self.assertIn("No linked cards", row("R-02"))
            self.assertNotIn('href="javascript:', row("R-02"))
            self.assertIn("Missing from register", row("R-99"))
            self.assertIn('href="#tests/s:one"', row("R-99"))

    def test_a_card_reference_with_no_register_entry_is_visible_as_an_unknown_code(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            model = folder / "event-model.yaml"
            model.write_text("slices:\n  - id: one\n    chapter: tests\n    req: [R-01, R-99]\n", encoding="utf-8")
            (folder / "em-browser.yaml").write_text("requirements: [reqs.csv]\n", encoding="utf-8")
            (folder / "reqs.csv").write_text("code,text\nR-01,Registered\n", encoding="utf-8")
            page = generate(model)
            unknown = re.search(r'<tr id="!requirements/R-99".*?</tr>', page, re.DOTALL).group()
            self.assertIn("Missing from register", unknown)          # the unknown code has its own row
            self.assertIn('href="#tests/s:one"', unknown)            # with the card that refers to it
            self.assertIn('href="#!requirements/R-99"', page)        # and the card links to that row

class OrgMarkup(unittest.TestCase):
    """Review texts are Org: rendered as HTML, escaped first, so a review file cannot inject markup or scripts."""

    def test_org_markup_in_review_texts_is_shown_formatted(self):
        from em_browser_ui import org_html
        html = str(org_html("Export: =loan/started= becomes *one* element; see [[https://example.org][the spec]].\n"
                            "- first\n- second"))
        self.assertEqual(html, '<p>Export: <code>loan/started</code> becomes <b>one</b> element; see '
                               '<a href="https://example.org" target="_blank" rel="noopener">the spec</a>.</p>'
                               '<ul><li>first</li><li>second</li></ul>')

    def test_wrapped_lines_join_and_blank_lines_split_paragraphs(self):
        from em_browser_ui import org_html
        self.assertEqual(str(org_html("one\ntwo\n\nthree")), "<p>one two</p><p>three</p>")

    def test_lists_tables_blocks_and_emphasis(self):
        from em_browser_ui import org_html
        html = str(org_html("1. [@1]  First /idea/ and ~code~.\n   continued\n2. [@2]  Second\n\n"
                            "| Ours | Theirs |\n|------+--------|\n| =task= | ticketNumber |\n\n"
                            "#+begin_src yaml\nmessages:\n  a/b: {x: Int}\n#+end_src\n"
                            "a path /api/review stays, and [[file:event-model.yaml][the model]] is a label"))
        self.assertIn("<ol><li>First <i>idea</i> and <code>code</code>. continued</li><li>Second</li></ol>", html)
        self.assertIn("<table><tr><th>Ours</th><th>Theirs</th></tr><tr><td><code>task</code></td>"
                      "<td>ticketNumber</td></tr></table>", html)
        self.assertIn("<pre><code>messages:\n  a/b: {x: Int}</code></pre>", html)
        self.assertIn("a path /api/review stays, and <span class=\"org-file\">the model</span> is a label", html)

    def test_a_src_block_in_an_ordinary_decision_stays_in_its_text(self):
        from em_browser_ui import View
        review = {"decisions": [{"id": "D9", "state": "TODO", "title": "Typed fields",
                                 "body": "Proposal:\n#+begin_src yaml\nmessages: {}\n#+end_src\nUntil then."}],
                  "slice_checks": []}
        data = {"slices": {}, "chapters": []}
        decision = View(data, review).review_view()["decisions"][0]
        self.assertEqual(decision["change"], "")
        self.assertIn("#+begin_src yaml", decision["text"])

    def test_a_review_text_cannot_inject_html_or_script_links(self):
        from em_browser_ui import org_html
        html = str(org_html("<script>alert(1)</script> [[javascript:alert(1)][click]] =<b>x</b>="))
        self.assertNotIn("<script", html)
        self.assertNotIn("javascript:", html.replace("[[javascript", ""))
        self.assertNotIn('href="javascript', html)
        self.assertIn("<code>&lt;b&gt;x&lt;/b&gt;</code>", html)


class OptionalKeysFromTheExchange(unittest.TestCase):
    """Exchange review D14: storylines, screen images, tables and processors are shown in the browser."""

    def test_storylines_screen_images_tables_and_processors_are_shown(self):
        text = EXAMPLES[0][0].read_text(encoding="utf-8")
        text = text.replace("slices:\n", "storylines:\n  - {id: borrowing, title: Borrowing, slices: [borrow-copy, "
                                          "return-copy]}\n\nslices:\n", 1)
        text = text.replace("    command: loan/start\n", "    command: loan/start\n"
                                                         "    screen_image: https://example.org/catalogue.png\n")
        text = text.replace("    command: loan/return\n", "    command: loan/return\n"
                                                          "    screen_image: javascript:alert(1)\n")
        text = text.replace("    read_model: overdue-loans\n    events:", "    read_model: overdue-loans\n"
                                                                          "    table: overdue_loans\n    events:")
        text = text.replace("    command: reminder/send\n", "    command: reminder/send\n    processor: send-reminders\n")
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "event-model.yaml"
            model.write_text(text, encoding="utf-8")
            page = generate(model)
        self.assertIn('href="#lending/sc-borrow-copy"', page.split('class="storylines"')[1].split("</ul>")[0])
        self.assertIn('<a href="https://example.org/catalogue.png" target="_blank" rel="noopener">', page)
        self.assertNotIn('href="javascript:alert(1)"', page)
        self.assertIn("overdue_loans", page)
        self.assertIn(">send-reminders</text>", page)


class Version(unittest.TestCase):
    def test_the_package_and_the_program_report_the_same_version(self):
        import tomllib
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["version"], em_browser.__version__)


class TopLevelHelp(unittest.TestCase):
    def test_the_top_level_help_lists_every_command(self):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            em_browser.main(["--help"])
        for command in ("em-browser review", "--verbose", "em-browser check", "em-browser export", "em-browser import",
                        "inbox|propose|revise|ack|ask|flag", "em-browser review --help"):
            self.assertIn(command, out.getvalue())


class CheckCommand(unittest.TestCase):
    """`em-browser check`: exit 0 approved and READY, 1 needs work or approval, 2 BLOCKED or unloadable."""

    def run_check(self, review_text=None, model=EXAMPLES[0][0], as_json=True):
        import contextlib
        import io
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # The review must be inside the model's project (review 2026-11-29 D11), so both go into one folder.
        model = Path(shutil.copy(model, directory.name))
        args = [str(model)] + (["--json"] if as_json else [])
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

    SUPERSEDED = ("* Decisions\n\n** REJECTED D13 Not adopted\n#+superseded-by: D14\n\n** ACCEPTED D14 Keep them\n\n"
                  "* Slices\n\n- [X] =borrow-copy= — ok\n\nApproved 2026-11-29\n")

    def test_a_review_whose_only_rejection_is_replaced_by_an_accepted_decision_lets_implementation_start(self):
        code, out = self.run_check(self.SUPERSEDED)
        self.assertEqual(code, 0)
        self.assertIn('"D13 → D14"', out)

    def test_a_rejected_decision_replaced_by_another_one_does_not_block_the_gate(self):
        review = em_browser.load_review(self.review_file(self.SUPERSEDED), {"borrow-copy": {}})
        self.assertEqual((review["status"], review["superseded"]), ("READY", ["D13 → D14"]))
        self.assertEqual(review["blockers"], [])

    # Review 2026-12-14 (blocked gate explained): each cause of BLOCKED is a blocker with its way out (D1-D4).
    def gate(self, text, slices=("borrow-copy",)):
        return em_browser.load_review(self.review_file(text), dict.fromkeys(slices, {}))

    def test_a_plain_rejection_blocks_the_gate_and_says_how_to_settle_it(self):
        review = self.gate(self.SUPERSEDED.replace("#+superseded-by: D14\n", "").replace("D13", "D25"))
        self.assertEqual(review["status"], "BLOCKED")
        [b] = review["blockers"]
        self.assertEqual((b["cause"], b["item"], b["link"]), ("rejected-not-replaced", "D25", "#!review/D25"))
        self.assertEqual(b["text"], "D25 is rejected and no decision replaces it.")
        self.assertEqual(b["way_out"], "Ask the agent for a decision that replaces it (it writes #+superseded-by: Dn "
                                       "under D25), or reject it as final with a reason (#+final: …), or set it back "
                                       "to TODO.")

    def test_a_replacement_that_is_not_a_decision_of_the_review_blocks_the_gate_and_says_how_to_fix_it(self):
        review = self.gate(self.SUPERSEDED.replace("by: D14", "by: D99"))
        self.assertEqual(review["status"], "BLOCKED")
        [b] = review["blockers"]
        self.assertEqual((b["cause"], b["item"], b["link"]), ("replacement-missing", "D13", "#!review/D13"))
        self.assertEqual(b["text"], "D13 names D99 as its replacement, but D99 is not a decision in this review.")
        self.assertEqual(b["way_out"], "Correct the #+superseded-by line under D13, or add D99 to the review.")

    def test_a_checklist_item_missing_from_the_model_blocks_the_gate_and_says_how_to_fix_it(self):
        review = self.gate(self.SUPERSEDED + "- [X] =renew-agent-session= — gone\n")
        self.assertEqual(review["status"], "BLOCKED")
        [b] = review["blockers"]
        self.assertEqual((b["cause"], b["item"], b["link"]),
                         ("checklist-slice-unknown", "renew-agent-session", "#!review/check-renew-agent-session"))
        self.assertEqual(b["text"], "renew-agent-session is in the checklist but is not a slice in the model.")
        self.assertEqual(b["way_out"], "Remove it from the checklist, or add the slice to the model (or correct a "
                                       "misspelt id).")

    def test_a_reference_to_a_slice_missing_from_the_model_blocks_the_gate_and_says_how_to_fix_it(self):
        review = self.gate(self.SUPERSEDED.replace("** ACCEPTED D14 Keep them\n",
                                                   "** ACCEPTED D14 Keep them\n::id: renew-session\n"))
        self.assertEqual(review["status"], "BLOCKED")
        [b] = review["blockers"]
        self.assertEqual((b["cause"], b["item"]), ("reference-unknown", "renew-session"))
        self.assertNotIn("link", b)
        self.assertEqual(b["text"], "The review references renew-session (::id:), but it is not a slice in the model.")
        self.assertEqual(b["way_out"], "Correct the reference, or add the slice to the model.")

    def test_several_causes_are_listed_one_by_one_the_generic_count_warning_is_gone(self):
        review = self.gate("* Decisions\n\n** REJECTED D17 Old\n#+superseded-by: D28\n\n** REJECTED D25 No\n\n"
                           "** ACCEPTED D28 New\n\n* Slices\n\n- [X] =borrow-copy= — ok\n"
                           "- [X] =renew-agent-session= — gone\n")
        self.assertEqual(review["status"], "BLOCKED")
        self.assertEqual([b["item"] for b in review["blockers"]], ["D25", "renew-agent-session"])
        self.assertEqual(review["superseded"], ["D17 → D28"])
        self.assertFalse([w for w in review["warnings"] if "rejected" in w or "missing from the model" in w])

    FINAL = SUPERSEDED.replace("#+superseded-by: D14\n", "#+final: we keep one agent session\n")

    def test_a_rejection_marked_final_does_not_block_the_gate(self):
        review = self.gate(self.FINAL)
        self.assertEqual((review["status"], review["blockers"]), ("READY", []))
        self.assertEqual(review["final_rejections"], ["D13 (we keep one agent session)"])

    def test_a_blocked_review_prints_each_blocker_with_its_way_out_as_the_reviewer_shows_it(self):
        text = self.SUPERSEDED.replace("#+superseded-by: D14\n", "").replace("D13", "D25")
        code, out = self.run_check(text)
        self.assertEqual(code, 2)
        self.assertEqual([(b["cause"], b["item"]) for b in json.loads(out)["blockers"]],
                         [("rejected-not-replaced", "D25")])
        lines = self.run_check(text, as_json=False)[1].splitlines()
        self.assertIn("  blocked: D25 is rejected and no decision replaces it.", lines)
        self.assertIn("    way out: Ask the agent for a decision that replaces it (it writes #+superseded-by: Dn "
                      "under D25), or reject it as final with a reason (#+final: …), or set it back to TODO.", lines)

    def test_a_final_rejection_is_listed_so_the_agent_keeps_it_out_of_the_model(self):
        code, out = self.run_check(self.FINAL.replace("D13", "D25"))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["final_rejections"], ["D25 (we keep one agent session)"])

    def test_the_blocked_by_list_links_its_items_in_the_page_language(self):
        from em_browser_ui import render_review_body
        model = EXAMPLES[0][0]
        cfg, base = em_browser.load_config(model, None)
        data = em_browser.build_model_data(model, cfg, base, "uk")
        review = em_browser.load_review(self.review_file(
            self.SUPERSEDED.replace("#+superseded-by: D14\n", "") + "- [X] =renew-agent-session= — gone\n"),
            data["slices"])
        html = render_review_body(em_browser.page_data(data, review, None), review, lang="uk")
        self.assertIn("Що блокує", html)
        self.assertIn('<a href="#!review/D13">D13</a> відхилено, і жодне рішення його не замінює.', html)
        self.assertIn('<a href="#!review/check-renew-agent-session">renew-agent-session</a> є в чек-листі', html)
        self.assertIn('id="check-renew-agent-session"', html)
        self.assertIn('name="final:D13"', html)            # the rejected decision offers the final mark
        self.assertNotIn('name="final:D14"', html)

    def review_file(self, text):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "review.org"
        path.write_text(text, encoding="utf-8")
        return path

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
        self.assertIn('<div id="detail-body">', response.text)   # morphed into #detail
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


    def test_a_live_register_edit_refreshes_the_mapping_and_the_card_text(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            model = folder / "event-model.yaml"
            model.write_text("slices: [{id: one, chapter: tests, req: [R-01]}]\n", encoding="utf-8")
            review = folder / "review.org"
            review.write_text("* Slices to review [0/1]\n\n- [ ] =one=\n", encoding="utf-8")
            (folder / "em-browser.yaml").write_text("requirements: [reqs.csv]\n", encoding="utf-8")
            register = folder / "reqs.csv"
            register.write_text("code,text\nR-01,Original text\n", encoding="utf-8")
            cfg, base = em_browser.load_config(model, None)
            data = em_browser.build_model_data(model, cfg, base, "en")
            app = review_server.create_app(model, cfg, base, "en", review)

            async def register_changed(*paths, **options):
                self.assertIn(register.parent, paths)
                self.assertTrue(options["watch_filter"](None, str(register)))
                yield {(None, str(register))}

            register.write_text("code,text\nR-01,Updated text\n", encoding="utf-8")
            with TestClient(app) as client, patch("review_server.awatch", register_changed):
                response = client.get("/api/review/stream", params={
                    "model_revision": data["modelRevision"], "requirements_revision": data["requirementsRevision"],
                })
                self.assertIn('id="requirements-view"', response.text)
                self.assertIn("Updated text", response.text)
                self.assertIn(data["modelRevision"], response.text)
                self.assertNotIn("Original text", response.text)
                detail = client.get("/fragments/detail", params={"datastar": '{"route":"tests/s:one"}'},
                                    headers={"Datastar-Request": "true"})
                self.assertIn("Updated text", detail.text)

if __name__ == "__main__":
    unittest.main()


def test_an_implemented_slice_shows_a_done_badge_on_its_cards():
    model = EXAMPLES[0][0]
    source = yaml.safe_load(model.read_text())
    completed, partial, planned = [item for item in source["slices"] if item.get("command")][:3]
    completed["implementation"], partial["implementation"], planned["implementation"] = "implemented", "partial", "planned"
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "event-model.yaml"
        path.write_text(yaml.safe_dump(source))
        page = generate(path)
    for item in (completed, partial, planned):
        identifier = f'cmd-{item["id"]}'
        card = page.split(f'data-id="{identifier}"', 1)[1].split("</a>", 1)[0]
        assert ('class="done-badge"' in card) == (item is completed)
