import tempfile
import unittest
from pathlib import Path

from review_editor import ReviewConflictError, ReviewEditError, ReviewEditor, file_sha256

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

    # Review 2026-12-14 (blocked gate explained) D3.
    def test_a_rejected_decision_can_be_marked_final_with_a_reason(self):
        path = self.make_review()
        editor = ReviewEditor(path)
        rejected = editor.apply({"expected_sha256": file_sha256(path), "decisions": [{"id": "D1", "state": "REJECTED"}]})
        final = editor.apply({"expected_sha256": rejected["sha256"],
                              "decisions": [{"id": "D1", "final": "we keep one agent session"}]})
        content = path.read_text(encoding="utf-8")
        self.assertTrue(final["changed"] and final["backup"])
        self.assertEqual(content.count("#+final: we keep one agent session\n"), 1)
        self.assertLess(content.index("Customer notes stay here."), content.index("#+final:"))  # end of the body
        # a new reason replaces the old one; a comment still lands first, where the reviewer reads it
        editor.apply({"expected_sha256": file_sha256(path),
                      "decisions": [{"id": "D1", "final": "not needed", "comment": "Agreed in the call."}]})
        content = path.read_text(encoding="utf-8")
        self.assertEqual((content.count("#+final:"), "#+final: not needed" in content), (1, True))
        self.assertLess(content.index("Web review comment: Agreed in the call."), content.index("#+final:"))
        # back to TODO drops the final mark
        editor.apply({"expected_sha256": file_sha256(path), "decisions": [{"id": "D1", "state": "TODO"}]})
        self.assertNotIn("#+final:", path.read_text(encoding="utf-8"))

    def test_a_final_rejection_needs_a_reason(self):
        path = self.make_review()
        editor = ReviewEditor(path)
        rejected = editor.apply({"expected_sha256": file_sha256(path), "decisions": [{"id": "D1", "state": "REJECTED"}]})
        with self.assertRaisesRegex(ReviewEditError, "needs a reason"):
            editor.apply({"expected_sha256": rejected["sha256"], "decisions": [{"id": "D1", "final": "  "}]})
        with self.assertRaisesRegex(ReviewEditError, "only a rejected decision"):
            editor.apply({"expected_sha256": rejected["sha256"],
                          "decisions": [{"id": "D1", "state": "ACCEPTED", "final": "why"}]})

    def test_comment_moves_todo_to_commented_only(self):
        path = self.make_review()
        editor = ReviewEditor(path)
        saved = editor.apply({"expected_sha256": file_sha256(path),
                              "decisions": [{"id": "D1", "comment": "Which boundary?"}]})
        content = path.read_text(encoding="utf-8")
        self.assertIn("** COMMENTED D1 Choose the source boundary", content)
        self.assertEqual(content.count("Web review comment:"), 1)

        # The reviewer can still decide afterwards; later comments do not undo that decision.
        accepted = editor.apply({"expected_sha256": saved["sha256"], "decisions": [{"id": "D1", "state": "ACCEPTED"}]})
        editor.apply({"expected_sha256": accepted["sha256"],
                      "decisions": [{"id": "D1", "comment": "Agreed.", "previous_comment": "Which boundary?"}]})
        content = path.read_text(encoding="utf-8")
        self.assertIn("** ACCEPTED D1 Choose the source boundary", content)
        self.assertIn("Web review comment: Agreed.\n", content)
        self.assertNotIn("Which boundary?", content)

    def test_backups_are_emacs_numbered_and_pruned(self):
        path = self.make_review()
        editor = ReviewEditor(path)
        sha = file_sha256(path)
        for i in range(7):
            sha = editor.apply({"expected_sha256": sha,
                                "decisions": [{"id": "D1", "state": "ACCEPTED" if i % 2 == 0 else "TODO"}]})["sha256"]
        backups = sorted(p.name for p in path.parent.iterdir() if p.name.startswith("review.org.~"))
        self.assertEqual(backups, [f"review.org.~{n}~" for n in range(3, 8)])

    def test_heading_question_gets_answer_subheading(self):
        path = self.make_review()
        path.write_text(REVIEW.replace("1. [@1] Which repository is authoritative?\n",
                                       "** OPEN Q1 Source of truth\nWhich repository is authoritative?\n\n"
                                       "** OPEN Q2 Owner\nWho owns it?\n"), encoding="utf-8")
        editor = ReviewEditor(path)
        first = editor.apply({"expected_sha256": file_sha256(path),
                              "questions": [{"number": "Q1", "answer": "The wiki repository."}]})
        content = path.read_text(encoding="utf-8")
        self.assertIn("** DECIDED Q1 Source of truth\nWhich repository is authoritative?\n*** Answer\n"
                      "The wiki repository.\n\n** OPEN Q2 Owner", content)

        editor.apply({"expected_sha256": first["sha256"], "questions": [{"number": "Q1", "answer": "Git."}]})
        content = path.read_text(encoding="utf-8")
        self.assertIn("*** Answer\nGit.\n\n** OPEN Q2", content)
        self.assertNotIn("wiki repository", content)

        from em_browser import load_review
        questions = load_review(path, ["source-scan"])["open_questions"]
        self.assertEqual([(q["number"], q["decided"], q["answer"]) for q in questions],
                         [("Q1", True, "Git."), ("Q2", False, "")])

    def test_quick_saves_from_a_stale_revision_apply_until_someone_else_writes(self):
        path = self.make_review()
        path.write_text(REVIEW.replace("* Slices", "** TODO D2 Second\n\n* Slices"), encoding="utf-8")
        editor = ReviewEditor(path)
        loaded = file_sha256(path)
        editor.apply({"expected_sha256": loaded, "decisions": [{"id": "D1", "state": "ACCEPTED"}]})
        editor.apply({"expected_sha256": loaded, "decisions": [{"id": "D2", "state": "REJECTED"}]})
        content = path.read_text(encoding="utf-8")
        self.assertIn("** ACCEPTED D1", content)
        self.assertIn("** REJECTED D2", content)

        path.write_text(content + "\nExternal edit.\n", encoding="utf-8")
        with self.assertRaises(ReviewConflictError):
            editor.apply({"expected_sha256": loaded, "decisions": [{"id": "D1", "state": "TODO"}]})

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
