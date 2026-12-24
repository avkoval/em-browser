"""Excel workbooks shared by the CLI and the review server: a saved Org review, and the test cases for QA."""

import io
import re
import textwrap
from pathlib import Path

from xlsxwriter import Workbook

from em_browser_ui import basis_text, proposal_text
from em_browser_ui.labels import LABELS

WORKBOOK_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DECISION_STATUSES = ("TODO", "COMMENTED", "ACCEPTED", "REFUSED")


def question_text(question):
    if question["layout"] == "list":
        return re.split(r"\bDECIDED\b", question["text"], maxsplit=1, flags=re.IGNORECASE)[0].strip()
    return "\n\n".join(filter(None, (question["title"], question["raw"].strip())))


def write_sheet(workbook, name, headers, widths, rows, heading, cell):
    sheet = workbook.add_worksheet(name)
    for column, width in enumerate(widths):
        sheet.set_column(column, column, width)
    for column, header in enumerate(headers):
        sheet.write_string(0, column, header, heading)
    sheet.set_row(0, 25)
    for index, row in enumerate(rows, 1):
        for column, value in enumerate(row):
            # Org content is text, including strings Excel could interpret as formulas or hyperlinks.
            sheet.write_string(index, column, value, cell)
        line_count = max(
            sum(max(1, len(textwrap.wrap(line, width=max(5, int(width * 0.85))))) for line in value.split("\n"))
            for value, width in zip(row, widths)
        )
        sheet.set_row(index, min(400, max(24, line_count * 15 + 6)))
    sheet.freeze_panes(1, 1)
    sheet.autofilter(0, 0, len(rows), len(headers) - 1)
    return sheet


def workbook_bytes(review, lang):
    labels = LABELS.get(lang, LABELS["en"])
    open_rows, closed_rows = [], []
    for question in review["open_questions"]:
        row = (question["number"], question_text(question))
        if question["decided"]:
            closed_rows.append((*row, question["answer"], question["ack"], question["notes"]))
        else:
            open_rows.append((*row, question["notes"]))
    decisions = [
        (decision["id"], decision["title"], "REFUSED" if decision["state"] == "REJECTED" else decision["state"],
         proposal_text(decision["body"].splitlines())[0])
        for decision in review["decisions"]
    ]

    output = io.BytesIO()
    with Workbook(output, {"in_memory": True}) as workbook:
        workbook.set_properties({"title": Path(review["path"]).name})
        workbook.set_custom_property("Review revision", review["sha256"])
        heading = workbook.add_format({"bold": True, "bg_color": "#E8EEF7", "valign": "vcenter"})
        cell = workbook.add_format({"text_wrap": True, "valign": "top"})
        question_headers = ("ID", labels["export_question"])
        notes = labels["export_notes"]
        write_sheet(workbook, labels["open_questions"], (*question_headers, notes), (10, 105, 18),
                    open_rows, heading, cell)
        write_sheet(workbook, labels["export_closed_questions"],
                    (*question_headers, labels["answer"], labels["export_ack"], notes), (10, 66, 52, 66, 18),
                    closed_rows, heading, cell)
        sheet = write_sheet(workbook, labels["decisions"],
                            ("ID", labels["export_decision"], labels["export_status"], labels["export_rationale"]),
                            (10, 44, 16, 92), decisions, heading, cell)
        if decisions:
            sheet.data_validation(1, 2, len(decisions), 2, {"validate": "list", "source": list(DECISION_STATUSES)})
    return output.getvalue()


def tests_workbook_bytes(data, lang):
    """Test cases for QA, one row per step, and the coverage of every requirement, card and scenario (review
    2026-12-23, D11). ``data`` is the page's model data with ``tests``."""
    labels = LABELS.get(lang, LABELS["en"])
    steps, coverage = [], []
    for case in data["tests"]["cases"]:
        basis = basis_text(case["basis"], labels) if "basis" in case else ""
        for n, step in enumerate(case["steps"], 1):
            cards = list(step.get("checks") or {})
            codes = dict.fromkeys(code for sid in cards if sid in data["slices"] for code in data["slices"][sid]["_req"])
            steps.append((case["id"], case["title"], *((basis, "\n".join(case["before"])) if n == 1 else ("", "")),
                          str(n), step["do"], step["expect"], ", ".join(cards), ", ".join(codes), "", ""))
    for item in data["tests"]["coverage"]:
        shown = (", ".join(item["cases"]) or (f"{labels['tests_automated']}: {item['reason']}" if item["reason"]
                                              else labels["tests_none"]))
        coverage += [(code, item["slice"], item["scenario"], shown) for code in item["req"] or [""]]
    coverage += [(code, labels["requirement_unlinked"], "", "")
                 for code in data["tests"]["gaps"]["requirements_without_cards"]]
    coverage.sort(key=lambda row: (row[0] == "", row[0]))

    output = io.BytesIO()
    with Workbook(output, {"in_memory": True}) as workbook:
        workbook.set_properties({"title": f"{data['title']}: {labels['tests']}"})
        heading = workbook.add_format({"bold": True, "bg_color": "#E8EEF7", "valign": "vcenter"})
        cell = workbook.add_format({"text_wrap": True, "valign": "top"})
        write_sheet(workbook, labels["tests"],
                    [labels[key] for key in ("test_case", "test_title", "test_basis", "test_before", "test_step", "test_do",
                                             "test_expect", "test_card", "requirement_text", "test_result", "test_bug")],
                    (10, 32, 40, 32, 7, 46, 46, 24, 16, 14, 16), steps, heading, cell)
        write_sheet(workbook, labels["tests_coverage"],
                    [labels[key] for key in ("requirement_text", "test_card", "test_scenario", "tests")],
                    (16, 32, 70, 40), coverage, heading, cell)
    return output.getvalue()
