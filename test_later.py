"""Slices for later (review examples/em-browser/review-2026-12-02-later-slices.org): new scenarios on browse-model,
check-review-gate, submit-proposal, export-eventmodelers-json and import-eventmodelers-json. One test per model
scenario, named after it.
"""

import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import em_browser
import eventmodelers
import meeting
from test_exchange import CART, SCHEMA, jsonschema
from test_meeting import CANCEL, MODEL, REVIEW, screened

ROOT = Path(__file__).resolve().parent
REASON = "after the pilot; needs the payment provider"
LATER_MODEL = MODEL.replace("  - id: borrow-copy\n", f"  - id: borrow-copy\n    later: {REASON}\n", 1)


def project(model_text=LATER_MODEL, review=None):
    directory = tempfile.TemporaryDirectory()
    root = Path(directory.name)
    (root / ".git").mkdir()
    (root / "model").mkdir()
    (root / "model" / "event-model.yaml").write_text(model_text, encoding="utf-8")
    if review:
        (root / "model" / "review.org").write_text(review, encoding="utf-8")
    return directory, root / "model" / "event-model.yaml"


def page(model):
    cfg, base = em_browser.load_config(model, None)
    return em_browser.build(model, cfg, base, "en")[0]


class BrowseModel(unittest.TestCase):
    def test_a_slice_for_later_is_drawn_faded_with_a_later_mark_and_its_reason(self):
        directory, model = project()
        self.addCleanup(directory.cleanup)
        html = page(model)
        self.assertIn('class="card state-change later"', html)                          # the slice's cards are faded
        self.assertIn('class="card screen later"', html)
        self.assertIn('class="card state-change"', html)                                # the other slices are not
        head = re.search(r'<a href="#lending/s:borrow-copy" class="colhead">(.*?)</a>', html, re.DOTALL).group(1)
        notes = re.findall(r'class="colnote later-note">([^<]*)</text>', head)
        self.assertEqual(" ".join(notes), f"later: {REASON}")
        self.assertTrue(all(len(n) <= 38 for n in notes))
        self.assertIn(f"<b>For later:</b> {REASON}", html)                             # the slice panel
        self.assertIn('<span class="meta">(1 for later)</span>', html)                   # the chapters table

    def test_a_later_key_without_a_reason_is_shown_as_a_model_warning(self):
        directory, model = project(MODEL.replace("  - id: borrow-copy\n", "  - id: borrow-copy\n    later: ''\n", 1))
        self.addCleanup(directory.cleanup)
        html = page(model)
        self.assertIn("Model: borrow-copy: later needs a reason (later: why and until when)", html)
        self.assertNotIn('class="card state-change later"', html)


class CheckReviewGate(unittest.TestCase):
    def test_the_check_lists_the_slices_for_later_which_are_not_to_be_implemented_now(self):
        approved = REVIEW.replace("* Decisions", "Approved 2026-12-02\n\n* Decisions").replace(
            "** OPEN Q1 Which branches?", "** DECIDED Q1 Which branches?\n*** Answer\nall").replace(
            "- [ ] =borrow-copy=", "- [X] =borrow-copy=")
        directory, model = project(review=approved)
        self.addCleanup(directory.cleanup)
        out = io.StringIO()
        with redirect_stdout(out):
            code = em_browser.check([str(model), "--review", str(model.parent / "review.org")])
        self.assertEqual(code, 0, out.getvalue())                                      # the exit code is unchanged
        self.assertIn(f"for later, do not implement: borrow-copy ({REASON})", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            em_browser.check([str(model), "--review", str(model.parent / "review.org"), "--json"])
        self.assertEqual(json.loads(out.getvalue())["later"], [f"borrow-copy ({REASON})"])


class SubmitProposal(unittest.TestCase):
    def test_a_proposal_may_mark_a_slice_for_later_or_bring_it_back(self):
        review, (nid,) = screened(REVIEW, "Cancelling can wait until after the pilot.")
        later = CANCEL.replace("    type: state-change\n", "    type: state-change\n    later: after the pilot\n", 1)
        review, events = meeting.submit_proposal(review, MODEL, title="Cancelling after the pilot", rationale="",
                                                 based_on=nid, change=later)
        self.assertEqual(events[0]["change"], {"add_slices": ["cancel-reservation"]})
        applied = meeting.apply_change(MODEL, meeting.parse_change(later))
        self.assertIn("    later: after the pilot\n", applied)
        back = meeting.apply_change(applied, meeting.parse_change(CANCEL.replace("add_slices", "replace_slices")))
        self.assertNotIn("later:", back)                                               # brought back
        with self.assertRaises(meeting.MeetingError) as caught:
            meeting.validate_change(later.replace("later: after the pilot", "later: ''"), MODEL)
        self.assertIn("later needs a reason", str(caught.exception))


class ExportEventmodelersJson(unittest.TestCase):
    def test_a_slice_for_later_is_exported_as_planned_with_its_reason_in_the_description(self):
        directory, model = project()
        self.addCleanup(directory.cleanup)
        cfg, base = em_browser.load_config(model, None)
        doc, _ = eventmodelers.export_model(model, cfg, base)
        by_title = {s["title"]: s for s in doc["slices"]}
        later = by_title["Borrow Copy"]
        self.assertEqual(later["status"], "Planned")
        self.assertEqual(later["commands"][0]["description"], f"For later: {REASON}")
        self.assertEqual({s["status"] for t, s in by_title.items() if t != "Borrow Copy"}, {"Created"})
        if jsonschema is not None:
            jsonschema.validate(doc, SCHEMA)


class ImportEventmodelersJson(unittest.TestCase):
    def test_a_planned_slice_is_imported_as_a_slice_for_later_with_the_reason_from_its_description(self):
        directory, model = project()
        self.addCleanup(directory.cleanup)
        cfg, base = em_browser.load_config(model, None)
        doc, _ = eventmodelers.export_model(model, cfg, base)
        imported, _ = eventmodelers.import_model(doc)
        by_id = {s["id"]: s for s in imported["slices"]}
        self.assertEqual(by_id["borrow-copy"]["later"], REASON)
        self.assertNotIn("later", by_id["return-copy"])

    def test_a_planned_slice_without_a_later_reason_is_imported_as_an_ordinary_slice(self):
        doc = json.loads(CART.read_text(encoding="utf-8"))
        self.assertTrue(all(s.get("status") == "Planned" for s in doc["slices"]))
        imported, _ = eventmodelers.import_model(doc)
        self.assertFalse([s["id"] for s in imported["slices"] if "later" in s])


if __name__ == "__main__":
    unittest.main()
