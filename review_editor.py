"""Line-preserving edits for the small Org review convention."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

DECISION_STATES = {"TODO", "COMMENTED", "ACCEPTED", "REJECTED"}
DECISION_HEADING = re.compile(r"^(\*+\s+)(TODO|COMMENTED|ACCEPTED|REJECTED)(\s+)(\S+)(.*?)(\r?\n)?$", re.IGNORECASE)
CHECKLIST_LINE = re.compile(r"^(\s*-\s+\[)([ Xx])(\]\s+=)([^=]+)(=.*)$")
KEPT_BACKUPS = 5  # newest Emacs numbered backups kept next to the review file
APPROVED_LINE = re.compile(r"^\s*Approved(?:\s+\d{4}-\d{2}-\d{2})?\s*$", re.IGNORECASE)
FINAL_LINE = re.compile(r"^#\+final:", re.IGNORECASE)
QUESTION_LINE = re.compile(r"^(\s*)(\d+)([.)]\s+)(.*?)(\r?\n)?$")


QUESTIONS_SECTION = re.compile(r"^(\*+)\s+Open questions\b", re.IGNORECASE)
SLICES_SECTION = re.compile(r"^(\*+)\s+Slices to review\b", re.IGNORECASE)


def checklist_scope(lines: list[str]) -> range:
    """The lines whose ``- [ ] =id=`` items are the slice checklist: the ``Slices to review`` section (with its
    sub-headings), so checkboxes inside a decision are that decision's sub-items. A file without the heading keeps the
    old reading: the whole file (review 2026-12-17, checklist section)."""
    for index, line in enumerate(lines):
        if match := SLICES_SECTION.match(line):
            level = len(match.group(1))
            end = next((j for j in range(index + 1, len(lines))
                        if (h := ANY_HEADING.match(lines[j])) and len(h.group(1)) <= level), len(lines))
            return range(index + 1, end)
    return range(len(lines))
QUESTION_HEADING = re.compile(r"^(\*+\s+)(OPEN|DECIDED)(\s+)(\S+)\s+(.*?)[ \t]*(\r?\n)?$", re.IGNORECASE)
ANSWER_HEADING = re.compile(r"^(\*+)\s+Answer\s*$", re.IGNORECASE)
ANY_HEADING = re.compile(r"^(\*+)\s")


def parse_questions(lines: list[str]) -> list[dict]:
    """Open questions in either layout, with the line positions the editor needs.

    Heading layout (preferred, exports cleanly)::

        * Open questions
        ** OPEN Q1 Theme toggle
        Question text.
        *** Answer
        The answer.

    Legacy layout: a numbered list item whose text contains ``DECIDED: <answer>``.
    """
    questions, section_level, question, in_answer = [], None, None, False
    for index, raw in enumerate(lines):
        line = raw.rstrip("\r\n")
        heading = ANY_HEADING.match(line)
        if heading and QUESTIONS_SECTION.match(line):
            section_level, question, in_answer = len(heading.group(1)), None, False
            continue
        if section_level is None:
            continue
        if heading and len(heading.group(1)) <= section_level:
            break
        if question and question["layout"] == "heading" and heading and len(heading.group(1)) <= question["level"]:
            question = None
        match = QUESTION_HEADING.match(line)
        if match:
            question = {"number": match.group(4), "title": match.group(5), "text": match.group(5), "body": "", "raw": "",
                        "decided": match.group(2).upper() == "DECIDED", "answer": "", "layout": "heading",
                        "line": index, "answer_line": None, "end": index + 1, "level": len(match.group(1).strip())}
            questions.append(question)
            in_answer = False
            continue
        if question and question["layout"] == "heading":
            question["end"] = index + 1
            if ANSWER_HEADING.match(line):
                question["answer_line"], in_answer = index, True
            elif line.startswith("#+"):
                key, _, value = line[2:].partition(":")
                if key.lower() in ("notes", "ack"):
                    question[key.lower()] = value.strip()
            elif not in_answer:
                question["raw"] = f"{question['raw']}\n{line}" if question["raw"] else line
                if line.strip():
                    question["body"] = f"{question['body']} {line.strip()}".strip()
                    question["text"] = f"{question['title']} {question['body']}"
            elif line.strip():
                question["answer"] = f"{question['answer']} {line.strip()}".strip()
            continue
        match = QUESTION_LINE.match(raw)
        if match:
            text = match.group(4).strip()
            question = {"number": match.group(2), "text": text, "layout": "list", "line": index}
            questions.append(question)
        elif question and line.strip() and not heading:
            question["text"] = f"{question['text']} {line.strip()}".strip()
    for question in questions:
        if question["layout"] == "list":
            decided = re.search(r"\bDECIDED\b:?\s*(.*)$", question["text"], re.IGNORECASE)
            question["decided"] = bool(decided)
            question["answer"] = decided.group(1).strip() if decided else ""
    return questions


class ReviewEditError(ValueError):
    """The requested review edit is invalid."""


class ReviewConflictError(ReviewEditError):
    """The Org file changed after the browser loaded it."""


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_write(path: Path, text: str) -> None:
    """Replace a file in one step, so a reader (or a crash) never sees half of it."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


@contextmanager
def file_lock(path: Path):
    """Serialize local saves using a stable sidecar lock file on Unix."""
    lock_path = path.with_name(f".{path.name}.lock")
    lock_path.touch(exist_ok=True)
    lock_file = lock_path.open("r+", encoding="utf-8")
    try:
        try:
            import fcntl
        except ImportError:  # pragma: no cover - Windows fallback
            yield
        else:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    finally:
        lock_file.close()


class ReviewEditor:
    """Apply narrowly scoped review changes without reserializing Org."""

    def __init__(self, path: Path):
        self.path = path.expanduser().resolve()
        # Revisions in a chain of this editor's own writes. A save based on any of them still applies when nothing
        # else has written the file since: edits only touch their own lines, so quick successive saves don't conflict.
        self.own_revisions: set[str] = set()

    def apply(self, payload: dict) -> dict:
        if not self.path.exists():
            raise ReviewEditError(f"review file not found: {self.path}")
        expected = payload.get("expected_sha256")
        if not expected:
            raise ReviewEditError("expected_sha256 is required")
        with file_lock(self.path):
            current_hash = file_sha256(self.path)
            if current_hash != expected and not {expected, current_hash} <= self.own_revisions:
                raise ReviewConflictError("the review file changed; reload it before saving")
            original = self.path.read_text(encoding="utf-8")
            updated = self.apply_text(original, payload)
            if updated == original:
                return {"changed": False, "sha256": current_hash, "backup": None}
            backup = self._backup()
            atomic_write(self.path, updated)
            revision = file_sha256(self.path)
            self.own_revisions |= {current_hash, revision}
            return {"changed": True, "sha256": revision, "backup": str(backup)}

    def apply_text(self, text: str, payload: dict) -> str:
        lines = text.splitlines(keepends=True)
        decisions = self._decision_lines(lines)
        checklists = self._checklist_lines(lines)

        for update in payload.get("decisions") or []:
            decision_id = str(update.get("id", ""))
            if decision_id not in decisions:
                raise ReviewEditError(f"unknown decision: {decision_id}")
            line_number = decisions[decision_id]
            match = DECISION_HEADING.match(lines[line_number])
            if "state" in update:
                state = str(update["state"]).upper()
                if state not in DECISION_STATES:
                    raise ReviewEditError(f"invalid decision state: {state}")
                lines[line_number] = f"{match.group(1)}{state}{match.group(3)}{match.group(4)}{match.group(5)}{match.group(6) or ''}"
                if state != "REJECTED":     # a final mark belongs only to a rejection (review 2026-12-14, D3)
                    lines = self._set_final(lines, line_number, None)
            if "final" in update:
                lines = self._set_final(lines, line_number, update["final"], decision_id)
                decisions = self._decision_lines(lines)
                checklists = self._checklist_lines(lines)
            comment = " ".join(str(update.get("comment", "")).split())
            if not comment:
                continue
            previous = " ".join(str(update.get("previous_comment", "")).split())
            # a voice-confirmed comment is labelled as such (review 2026-12-02, voice-confirmed changes, D6)
            comment_line = f"{update.get('comment_prefix') or 'Web review comment'}: {comment}\n"
            first_comment = line_number + 2
            replaces_previous = previous and lines[first_comment:first_comment + 1] == [f"Web review comment: {previous}\n"]
            if not previous and lines[first_comment:first_comment + 1] == [comment_line]:
                continue
            # Commenting on an undecided item means it is under discussion; the reviewer can still pick any state later.
            heading = DECISION_HEADING.match(lines[line_number])
            if "state" not in update and heading.group(2).upper() == "TODO":
                lines[line_number] = (f"{heading.group(1)}COMMENTED{heading.group(3)}{heading.group(4)}"
                                      f"{heading.group(5)}{heading.group(6) or ''}")
            if replaces_previous:
                lines[first_comment] = comment_line
            else:
                lines.insert(line_number + 1, f"\n{comment_line}")
                decisions = self._decision_lines(lines)
                checklists = self._checklist_lines(lines)
        
        for update in payload.get("slices") or []:
            slice_id = str(update.get("id", ""))
            if slice_id not in checklists:
                raise ReviewEditError(f"unknown checklist slice: {slice_id}")
            checked = bool(update.get("checked"))
            line_number = checklists[slice_id]
            line = lines[line_number]
            match = CHECKLIST_LINE.match(line)
            lines[line_number] = f"{line[:match.start(2)]}{'X' if checked else ' '}{line[match.end(2):]}"

        for update in payload.get("questions") or []:
            number = str(update.get("number", ""))
            answer = " ".join(str(update.get("answer", "")).split())
            question = next((q for q in parse_questions(lines) if q["number"] == number), None)
            if question is None:
                raise ReviewEditError(f"unknown open question: {number}")
            if not answer:
                raise ReviewEditError(f"answer is required for open question: {number}")
            if question["layout"] == "heading":
                lines = self._answer_heading_question(lines, question, answer)
                continue
            line = lines[question["line"]]
            decided = re.search(r"\bDECIDED\b.*?(?=\r?\n?$)", line, re.IGNORECASE)
            if decided:
                line = f"{line[:decided.start()]}DECIDED: {answer}{line[decided.end():]}"
            else:
                line = line.rstrip("\r\n") + f" DECIDED: {answer}" + ("\n" if line.endswith("\n") else "")
            lines[question["line"]] = line

        if payload.get("approve"):
            lines = self._approve(lines, str(payload["approve"]))
        if payload.get("withdraw"):
            lines = self._withdraw(lines)
        return "".join(lines)

    @staticmethod
    def _set_final(lines: list[str], heading: int, reason, decision_id: str = "") -> list[str]:
        """Write ``#+final: reason`` at the end of a rejected decision's body, replacing an earlier one; ``None``
        removes it. A final rejection needs a reason (review 2026-12-14, D3)."""
        end = next((i for i in range(heading + 1, len(lines)) if lines[i].startswith("*")), len(lines))
        existing = next((i for i in range(heading + 1, end) if FINAL_LINE.match(lines[i])), None)
        if reason is None:
            return lines if existing is None else lines[:existing] + lines[existing + 1:]
        reason = " ".join(str(reason).split())
        if not reason:
            raise ReviewEditError(f"a final rejection needs a reason: {decision_id}")
        if DECISION_HEADING.match(lines[heading]).group(2).upper() != "REJECTED":
            raise ReviewEditError(f"only a rejected decision can be final: {decision_id}")
        line = f"#+final: {reason}\n"
        if existing is not None:
            return lines[:existing] + [line] + lines[existing + 1:]
        at = end
        while at > heading + 1 and not lines[at - 1].strip():
            at -= 1
        if not lines[at - 1].endswith("\n"):
            lines[at - 1] += "\n"
        return lines[:at] + [line] + lines[at:]

    @staticmethod
    def _approve(lines: list[str], date: str) -> list[str]:
        """``Approved DATE`` after the introduction, before the first heading; nothing when already approved."""
        if any(APPROVED_LINE.match(line) for line in lines):
            return lines
        at = next((i for i, line in enumerate(lines) if ANY_HEADING.match(line)), len(lines))
        block = ([] if at == 0 or not lines[at - 1].strip() else ["\n"]) + [f"Approved {date}\n", "\n"]
        if at == len(lines) and lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        return lines[:at] + block + lines[at:]

    @staticmethod
    def _withdraw(lines: list[str]) -> list[str]:
        """Remove the approval line (and the blank line it leaves)."""
        if not any(APPROVED_LINE.match(line) for line in lines):
            raise ReviewEditError("not-found: the review has no Approved line")
        kept = []
        for line in lines:
            if APPROVED_LINE.match(line):
                continue
            if not line.strip() and kept and not kept[-1].strip():
                continue
            kept.append(line)
        return kept

    @staticmethod
    def _decision_lines(lines: list[str]) -> dict[str, int]:
        result = {}
        for number, line in enumerate(lines):
            match = DECISION_HEADING.match(line)
            if match:
                result[match.group(4)] = number
        return result

    @staticmethod
    def _checklist_lines(lines: list[str]) -> dict[str, int]:
        result = {}
        for number in checklist_scope(lines):
            match = CHECKLIST_LINE.match(lines[number])
            if match:
                result.setdefault(match.group(4).strip(), number)
        return result

    @staticmethod
    def _answer_heading_question(lines: list[str], question: dict, answer: str) -> list[str]:
        """Mark the question DECIDED and put the answer in its ``Answer`` sub-heading (replacing an earlier one)."""
        heading = QUESTION_HEADING.match(lines[question["line"]])
        lines[question["line"]] = (f"{heading.group(1)}DECIDED{heading.group(3)}{heading.group(4)} {heading.group(5)}"
                                   f"{heading.group(6) or ''}")
        stars = "*" * (question["level"] + 1)
        if question["answer_line"] is not None:
            # Replace the answer body up to the end of the question's subtree.
            end = question["end"]
            while end > question["answer_line"] + 1 and not lines[end - 1].strip():
                end -= 1
            return lines[:question["answer_line"] + 1] + [f"{answer}\n"] + lines[end:]
        end = question["end"]
        while end > question["line"] + 1 and not lines[end - 1].strip():
            end -= 1
        if end and not lines[end - 1].endswith("\n"):
            lines[end - 1] += "\n"
        return lines[:end] + [f"{stars} Answer\n", f"{answer}\n"] + lines[end:]

    def _backup(self) -> Path:
        """Copy the current file to an Emacs numbered backup (``review.org.~N~``) and prune old ones.

        Dired recognizes these names: ``~`` flags every backup and ``.`` (dired-clean-directory) flags old versions.
        The file's own modification time records when it was made, so the name carries no date.
        """
        numbered = re.compile(rf"^{re.escape(self.path.name)}\.~(\d+)~$")
        versions = sorted(int(m.group(1)) for f in self.path.parent.iterdir() if (m := numbered.match(f.name)))
        backup = self.path.with_name(f"{self.path.name}.~{(versions[-1] if versions else 0) + 1}~")
        shutil.copy2(self.path, backup)
        for old in versions[:max(0, len(versions) + 1 - KEPT_BACKUPS)]:
            self.path.with_name(f"{self.path.name}.~{old}~").unlink(missing_ok=True)
        return backup
