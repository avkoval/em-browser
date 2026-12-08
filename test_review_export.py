import io
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from em_browser import load_config
from review_export import WORKBOOK_MIME

REVIEW = """#+date: 2026-12-08
* Decisions
** REJECTED D1 Use the old format
=1+1
* Open questions
** OPEN Q1 Which format?
#+notes: N1
Compare the options.
** DECIDED Q2 Source of truth
#+ack: Recorded in D2.
*** Answer
The Org review.
"""
PROGRAM = Path(__file__).with_name("em_browser.py")
NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def inspect_workbook(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        names = [element.get("name") for element in workbook.findall("x:sheets/x:sheet", NS)]
        strings = ["".join(element.itertext()) for element in ET.fromstring(archive.read("xl/sharedStrings.xml"))]
        sheets = [ET.fromstring(archive.read(f"xl/worksheets/sheet{index}.xml"))
                  for index in range(1, len(names) + 1)]
    rows = [[[strings[int(cell.findtext("x:v", namespaces=NS))] for cell in row.findall("x:c", NS)]
             for row in sheet.findall("x:sheetData/x:row", NS)] for sheet in sheets]
    return names, rows, sheets


@pytest.fixture
def project(tmp_path):
    model = tmp_path / "event-model.yaml"
    model.write_text("slices: [{id: export-review, type: state-change, command: review/export}]\n", encoding="utf-8")
    review = tmp_path / "current.org"
    review.write_text(REVIEW, encoding="utf-8")
    return model, review


def run_cli(project, *args):
    model, _ = project
    return subprocess.run([sys.executable, str(PROGRAM), "review", model.name, *args], cwd=model.parent,
                          capture_output=True, text=True)


def test_the_review_command_exports_the_selected_org_file_without_starting_the_server(project):
    _, review = project
    result = run_cli(project, "--review", review.name, "--export-xlsx", "export.xlsx")
    assert result.returncode == 0, result.stderr
    output = review.with_name("export.xlsx")
    assert Path(result.stdout.strip()) == output
    assert review.read_text(encoding="utf-8") == REVIEW
    names, rows, sheets = inspect_workbook(output.read_bytes())
    assert names == ["Open questions", "Closed questions", "Decisions"]
    assert rows[0][1:] == [["Q1", "Which format?\n\nCompare the options.", "N1"]]
    assert rows[1][1:] == [["Q2", "Source of truth", "The Org review.", "Recorded in D2.", ""]]
    assert rows[2][1:] == [["D1", "Use the old format", "REFUSED", "=1+1"]]
    validation = sheets[2].find("x:dataValidations/x:dataValidation", NS)
    assert validation.get("sqref") == "C2"
    assert validation.findtext("x:formula1", namespaces=NS) == '"TODO,COMMENTED,ACCEPTED,REFUSED"'
    assert sheets[2].find(".//x:f", NS) is None


def test_the_review_command_uses_the_usual_review_discovery_and_defaults_the_workbook_name(project):
    _, review = project
    review.write_text(REVIEW.split("* Open questions\n")[0] + "* Open questions\n1. Is this legacy? DECIDED: Yes.\n",
                      encoding="utf-8")
    result = run_cli(project, "--lang", "uk", "--export-xlsx")
    assert result.returncode == 0, result.stderr
    names, rows, _ = inspect_workbook(review.with_suffix(".xlsx").read_bytes())
    assert names == ["Відкриті питання", "Закриті питання", "Рішення"]
    assert rows[1][1:] == [["1", "Is this legacy?", "Yes.", "", ""]]


def test_the_review_command_refuses_an_output_path_outside_the_project(project):
    result = run_cli(project, "--export-xlsx", "../outside.xlsx")
    assert result.returncode != 0
    assert "outside project" in result.stderr


def test_the_review_panel_downloads_a_workbook_from_the_active_reviews_saved_state(project):
    pytest.importorskip("datastar_py")
    pytest.importorskip("starlette.testclient")
    from starlette.testclient import TestClient

    from review_server import create_app

    model, review = project
    other = review.with_name("second.org")
    other.write_text(REVIEW, encoding="utf-8")
    cfg, base = load_config(model, None)
    app = create_app(model, cfg, base, "en", review)
    app.state.local_hosts.add("testclient")
    with TestClient(app) as client:
        page = client.get("/").text
        assert 'href="/api/review/export.xlsx" download>Download Excel</a>' in page
        assert client.post("/api/review/switch", data={"file": other.name}).status_code == 200
        updated = REVIEW.replace("The Org review.", "The second saved review.")
        other.write_text(updated, encoding="utf-8")
        response = client.get("/api/review/export.xlsx")
    assert response.status_code == 200
    assert response.headers["content-type"] == WORKBOOK_MIME
    assert response.headers["content-disposition"] == 'attachment; filename="second.xlsx"'
    _, rows, _ = inspect_workbook(response.content)
    assert rows[1][1][2] == "The second saved review."
    assert other.read_text(encoding="utf-8") == updated
    assert review.read_text(encoding="utf-8") == REVIEW
