"""The review gate on the command line: which review `em-browser check` reads (review 2026-12-17, check picks the
review; model slice `check-review-gate`). One test per scenario, named after it."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import em_browser

ROOT = Path(__file__).resolve().parent
MODEL = (ROOT / "examples" / "library" / "event-model.yaml").read_text(encoding="utf-8")


def review(date: str, approved: bool) -> str:
    """A review file about borrow-copy, finished and approved, or with one decision still open."""
    return (f"#+title: library\n#+date: {date}\n#+TODO: TODO COMMENTED | ACCEPTED REJECTED\n#+TODO: OPEN | DECIDED\n\n"
            + (f"Approved {date}\n\n" if approved else "")
            + f"* Decisions\n\n** {'ACCEPTED' if approved else 'TODO'} D1 Loans last 21 days\n\n"
            + f"* Slices to review [{1 if approved else 0}/1]\n\n- [{'X' if approved else ' '}] =borrow-copy= — lending\n\n"
            + "* Open questions\n")


def project(test, reviews: dict[str, bool]) -> Path:
    directory = tempfile.TemporaryDirectory()
    test.addCleanup(directory.cleanup)
    folder = Path(directory.name)
    (folder / "event-model.yaml").write_text(MODEL, encoding="utf-8")
    for name, approved in reviews.items():
        (folder / name).write_text(review(name[7:17], approved), encoding="utf-8")
    return folder / "event-model.yaml"


def check(*argv) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = em_browser.check([str(a) for a in argv])
    return code, out.getvalue()


class CheckPicksTheReview(unittest.TestCase):
    def test_without_review_the_newest_unapproved_review_file_next_to_the_model_is_checked(self):
        model = project(self, {"review-2026-12-02-lending.org": True, "review-2026-12-16-reservations.org": False})
        code, out = check(model)
        self.assertEqual(code, 1, out)
        self.assertIn("review-2026-12-16-reservations.org: NEEDS REVIEW, not approved", out)

    def test_when_every_review_file_is_approved_the_newest_one_is_checked(self):
        model = project(self, {"review-2026-12-02-lending.org": True, "review-2026-12-10-fines.org": True})
        code, out = check(model, "--json")
        self.assertEqual(code, 0, out)
        result = json.loads(out)
        self.assertTrue(result["review"].endswith("review-2026-12-10-fines.org"))
        self.assertTrue(result["approved"])

    def test_other_open_review_files_are_named_but_do_not_change_the_exit_code(self):
        model = project(self, {"review-2026-12-02-lending.org": True, "review-2026-12-16-title-rules.org": False})
        code, out = check(model, "--review", model.parent / "review-2026-12-02-lending.org")
        self.assertEqual(code, 0, out)
        self.assertIn("  also open: review-2026-12-16-title-rules.org (not checked here)", out)
        code, out = check(model, "--review", model.parent / "review-2026-12-02-lending.org", "--json")
        self.assertEqual(json.loads(out)["also_open"], ["review-2026-12-16-title-rules.org"])

    def test_without_any_review_file_only_the_model_is_checked_and_the_check_says_so(self):
        model = project(self, {})
        code, out = check(model)
        self.assertEqual(code, 0, out)
        self.assertIn("no review file next to the model: only the model was checked", out)
        code, out = check(model, "--json")
        self.assertIsNone(json.loads(out)["review"])


if __name__ == "__main__":
    unittest.main()
