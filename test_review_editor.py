import tempfile
import unittest
from pathlib import Path

from review_editor import ReviewConflictError, ReviewEditor, file_sha256

REVIEW = """#+TODO: TODO COMMENTED | ACCEPTED REJECTED

** TODO D1 Choose the source boundary

Customer notes stay here.

* Slices to review [0/1]

- [ ] =source-scan= — inspect the repository

* Open questions

1. [@1] Which repository is authoritative?
"""


class ReviewEditorTests(unittest.TestCase):
    def make_review(self):
        directory = tempfile.TemporaryDirectory()
        path = Path(directory.name) / "review.org"
        path.write_text(REVIEW, encoding="utf-8")
        self.addCleanup(directory.cleanup)
        return path

    def test_applies_changes_without_removing_org_content(self):
        path = self.make_review()
        result = ReviewEditor(path).apply({
            "expected_sha256": file_sha256(path),
            "decisions": [{"id": "D1", "state": "ACCEPTED", "comment": "Customer approved this boundary."}],
            "slices": [{"id": "source-scan", "checked": True}],
            "questions": [{"number": "1", "answer": "The repository is authoritative."}],
        })

        content = path.read_text(encoding="utf-8")
        self.assertTrue(result["changed"])
        self.assertIn("** ACCEPTED D1 Choose the source boundary", content)
        self.assertIn("Customer notes stay here.", content)
        self.assertIn("Web review comment: Customer approved this boundary.", content)
        self.assertIn("- [X] =source-scan=", content)
        self.assertIn("DECIDED: The repository is authoritative.", content)
        self.assertTrue(Path(result["backup"]).exists())

    def test_rejects_stale_save(self):
        path = self.make_review()
        expected = file_sha256(path)
        path.write_text(REVIEW + "\nExternal edit.\n", encoding="utf-8")

        with self.assertRaises(ReviewConflictError):
            ReviewEditor(path).apply({
                "expected_sha256": expected,
                "decisions": [{"id": "D1", "state": "ACCEPTED"}],
            })

    def test_toggling_one_check_preserves_separate_checklist_items(self):
        path = self.make_review()
        original = REVIEW.replace("* Open questions", "- [ ] =source-import= — import the repository\n\n* Open questions")
        path.write_text(original, encoding="utf-8")
        editor = ReviewEditor(path)

        checked = editor.apply({
            "expected_sha256": file_sha256(path),
            "slices": [{"id": "source-scan", "checked": True}],
        })
        self.assertEqual(path.read_text(encoding="utf-8"), original.replace("[ ] =source-scan=", "[X] =source-scan="))

        editor.apply({
            "expected_sha256": checked["sha256"],
            "slices": [{"id": "source-scan", "checked": False}],
        })
        self.assertEqual(path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
