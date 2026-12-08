"""Excel snapshot of a saved Org review, shared by the CLI and the review server."""

import io
import re
import textwrap
from pathlib import Path

from xlsxwriter import Workbook

from em_browser_ui import proposal_text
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
