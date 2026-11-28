"""Line-preserving edits for the small Org review convention."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DECISION_STATES = {"TODO", "COMMENTED", "ACCEPTED", "REJECTED"}
DECISION_HEADING = re.compile(r"^(\*+\s+)(TODO|COMMENTED|ACCEPTED|REJECTED)(\s+)(\S+)(.*?)(\r?\n)?$", re.IGNORECASE)
CHECKLIST_LINE = re.compile(r"^(\s*-\s+\[)([ Xx])(\]\s+=)([^=]+)(=.*)$")
QUESTION_LINE = re.compile(r"^(\s*)(\d+)([.)]\s+)(.*?)(\r?\n)?$")


class ReviewEditError(ValueError):
    """The requested review edit is invalid."""


class ReviewConflictError(ReviewEditError):
    """The Org file changed after the browser loaded it."""


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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

    def apply(self, payload: dict) -> dict:
        if not self.path.exists():
            raise ReviewEditError(f"review file not found: {self.path}")
        expected = payload.get("expected_sha256")
        if not expected:
            raise ReviewEditError("expected_sha256 is required")
        with file_lock(self.path):
            current_hash = file_sha256(self.path)
            if current_hash != expected:
                raise ReviewConflictError("the review file changed; reload it before saving")
            original = self.path.read_text(encoding="utf-8")
            updated = self.apply_text(original, payload)
            if updated == original:
                return {"changed": False, "sha256": current_hash, "backup": None}
            backup = self._backup()
            self._atomic_write(updated)
            return {"changed": True, "sha256": file_sha256(self.path), "backup": str(backup)}

    def apply_text(self, text: str, payload: dict) -> str:
        lines = text.splitlines(keepends=True)
        decisions = self._decision_lines(lines)
        checklists = self._checklist_lines(lines)
        questions = self._question_lines(lines)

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
            comment = " ".join(str(update.get("comment", "")).split())
            if not comment:
                continue
            previous = " ".join(str(update.get("previous_comment", "")).split())
            comment_line = f"Web review comment: {comment}\n"
            first_comment = line_number + 2
            if previous and lines[first_comment:first_comment + 1] == [f"Web review comment: {previous}\n"]:
                lines[first_comment] = comment_line
            elif not previous and lines[first_comment:first_comment + 1] == [comment_line]:
                continue
            else:
                lines.insert(line_number + 1, f"\n{comment_line}")
                decisions = self._decision_lines(lines)
                checklists = self._checklist_lines(lines)
                questions = self._question_lines(lines)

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
            if number not in questions:
                raise ReviewEditError(f"unknown open question: {number}")
            if not answer:
                raise ReviewEditError(f"answer is required for open question: {number}")
            line_number = questions[number]
            line = lines[line_number]
            decided = re.search(r"\bDECIDED\b.*?(?=\r?\n?$)", line, re.IGNORECASE)
            if decided:
                line = f"{line[:decided.start()]}DECIDED: {answer}{line[decided.end():]}"
            else:
                line = line.rstrip("\r\n") + f" DECIDED: {answer}" + ("\n" if line.endswith("\n") else "")
            lines[line_number] = line

        return "".join(lines)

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
        for number, line in enumerate(lines):
            match = CHECKLIST_LINE.match(line)
            if match:
                result[match.group(4).strip()] = number
        return result

    @staticmethod
    def _question_lines(lines: list[str]) -> dict[str, int]:
        result = {}
        in_questions = False
        for number, line in enumerate(lines):
            if re.match(r"^\*+\s+Open questions\b", line, re.IGNORECASE):
                in_questions = True
                continue
            if in_questions and re.match(r"^\*+\s+", line):
                break
            if in_questions:
                match = QUESTION_LINE.match(line)
                if match:
                    result[match.group(2)] = number
        return result

    def _backup(self) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup = self.path.with_name(f"{self.path.name}.bak-{timestamp}")
        shutil.copy2(self.path, backup)
        return backup

    def _atomic_write(self, text: str) -> None:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=self.path.parent,
                                             prefix=f".{self.path.name}.", suffix=".tmp", delete=False) as file:
                temporary = Path(file.name)
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary and temporary.exists():
                temporary.unlink()
