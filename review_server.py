"""Local Starlette server for the interactive Org review gate."""

from __future__ import annotations

from html import escape
from pathlib import Path

from datastar_py.starlette import DatastarResponse, ServerSentEventGenerator
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from em_browser import build, load_review
from review_editor import (
    ReviewConflictError,
    ReviewEditError,
    ReviewEditor,
    file_sha256,
)


def create_app(model_path: Path, cfg: dict, base: Path, lang: str, review_path: Path, diagram_path: Path | None = None):
    editor = ReviewEditor(review_path)

    async def index(request: Request):
        page, _, _ = build(model_path, cfg, base, lang, review_path, diagram_path, True, "/api/review")
        return HTMLResponse(page)

    async def review_api(request: Request):
        if request.method == "GET":
            review = load_review(review_path, _model_slice_ids(model_path))
            review["sha256"] = file_sha256(review_path) if review_path.exists() else None
            return JSONResponse(review)
        try:
            payload = await _request_payload(request)
            result = editor.apply(payload)
        except ReviewConflictError as exc:
            return _error_response(request, str(exc))
        except (ReviewEditError, ValueError) as exc:
            return _error_response(request, str(exc))
        if _is_datastar(request):
            review = load_review(review_path, _model_slice_ids(model_path))
            events = [
                ServerSentEventGenerator.patch_elements(render_review_panel(review, lang), selector="#side", mode="inner"),
                ServerSentEventGenerator.patch_signals({"reviewStatuses": _review_statuses(model_path, review)}),
            ]
            return DatastarResponse(events)
        return JSONResponse({"ok": True, **result})

    routes = [Route("/", index), Route("/api/review", review_api, methods=["GET", "POST"])]
    return Starlette(debug=False, routes=routes)


LABELS = {
    "en": {
        "review": "Review", "overview": "Overview", "decisions": "Decisions", "slices": "Slices",
        "questions": "Questions", "accepted": "accepted", "commented": "commented", "todo": "TODO",
        "rejected": "rejected", "checked": "checked", "questions_decided": "questions decided",
        "approval": "explicit approval", "yes": "yes", "no": "no", "warnings": "Warnings",
        "checklist": "Slice checklist", "open_questions": "Open questions", "save": "Save review",
        "saving": "Saving…", "comment": "Add rationale or comment", "answer": "Answer", "close": "Close",
        "reviewed": "reviewed", "pending": "pending", "not_reviewed": "not reviewed", "missing": "missing",
    },
    "uk": {
        "review": "Перевірка", "overview": "Огляд", "decisions": "Рішення", "slices": "Слайси",
        "questions": "Питання", "accepted": "прийнято", "commented": "коментарі", "todo": "TODO",
        "rejected": "відхилено", "checked": "перевірено", "questions_decided": "питань вирішено",
        "approval": "явне схвалення", "yes": "так", "no": "ні", "warnings": "Попередження",
        "checklist": "Список слайсів", "open_questions": "Відкриті питання", "save": "Зберегти перевірку",
        "saving": "Збереження…", "comment": "Додайте обґрунтування або коментар", "answer": "Відповідь", "close": "Закрити",
        "reviewed": "перевірено", "pending": "очікує", "not_reviewed": "не перевірено", "missing": "відсутня",
    },
}


def render_review_panel(review: dict, lang: str) -> str:
    """Render the server-owned review fragment patched by Datastar."""
    labels = LABELS.get(lang, LABELS["en"])
    summary = review.get("summary") or {}

    def text(value):
        return escape(str(value or "")).replace("\n", "<br>")

    def stat(value, label):
        return f'<div class="review-stat"><b>{escape(str(value))}</b><span class="meta">{escape(label)}</span></div>'

    decisions = []
    for decision in review.get("decisions") or []:
        state = decision["state"]
        options = "".join(
            f'<option value="{state_option}"{" selected" if state_option == state else ""}>{state_option}</option>'
            for state_option in ("TODO", "COMMENTED", "ACCEPTED", "REJECTED")
        )
        decisions.append(f'''<div class="review-decision {state.lower()}">
  <span class="review-state">{escape(state)}</span><b>{escape(decision["id"])} {escape(decision["title"])}</b>
  {f'<div class="review-body">{text(decision["body"])}</div>' if decision.get("body") else ""}
  <div class="review-controls"><select name="decision:{escape(decision["id"])}" form="review-editor">{options}</select>
    <textarea name="comment:{escape(decision["id"])}" form="review-editor" placeholder="{escape(labels["comment"])}"></textarea></div>
</div>''')

    slices = []
    for item in review.get("slice_checks") or []:
        status = labels["reviewed"] if item["checked"] else labels["pending"]
        status_class = "reviewed" if item["checked"] else "pending"
        slices.append(f'''<div class="review-slice {status_class}">
  <span class="review-state">{"✓" if item["checked"] else "☐"}</span><b>{escape(item["id"])}</b>
  <input type="hidden" name="slice:{escape(item["id"])}" value="false" form="review-editor">
  <input type="checkbox" name="slice:{escape(item["id"])}" value="true" form="review-editor"{" checked" if item["checked"] else ""}>
  <div class="review-body">{text(item.get("text"))} · {status}</div>
</div>''')

    questions = []
    for question in review.get("open_questions") or []:
        decided = "DECIDED" in question["text"].upper()
        questions.append(f'''<div class="review-question">
  <span class="review-state">{"✓" if decided else "?"}</span><b>{escape(question["number"])}.</b> {text(question["text"])}
  {f'<textarea name="question:{escape(question["number"])}" form="review-editor" placeholder="{escape(labels["answer"])}"></textarea>' if not decided else ""}
</div>''')

    warnings = "".join(f'<div class="review-warning">{text(warning)}</div>' for warning in review.get("warnings") or [])
    source = escape(review.get("path", ""))
    editor = f'''<form id="review-editor" class="review-editor" data-on:submit__prevent="@post('/api/review', {{contentType: 'form'}})">
  <input type="hidden" name="expected_sha256" value="{escape(review.get("sha256") or "")}">
  <button type="submit" data-indicator:_reviewSaving>{labels["save"]}</button>
  <span data-show="$_reviewSaving">{labels["saving"]}</span>
  <span id="review-save-error"></span>
</form>'''
    tabs = f'''<div class="review-tabs">
  <button type="button" data-on:click="$reviewTab = 'overview'" data-class:active="$reviewTab == 'overview'">{labels["overview"]}</button>
  <button type="button" data-on:click="$reviewTab = 'decisions'" data-class:active="$reviewTab == 'decisions'">{labels["decisions"]} <span class="review-tab-count">{summary.get("todo", 0) + summary.get("commented", 0)}</span></button>
  <button type="button" data-on:click="$reviewTab = 'slices'" data-class:active="$reviewTab == 'slices'">{labels["slices"]} <span class="review-tab-count">{summary.get("slices", 0) - summary.get("checked", 0)}</span></button>
  <button type="button" data-on:click="$reviewTab = 'questions'" data-class:active="$reviewTab == 'questions'">{labels["questions"]} <span class="review-tab-count">{summary.get("questions", 0) - summary.get("decided_questions", 0)}</span></button>
</div>'''
    overview = f'''<div class="review-tab-panel" data-show="$reviewTab == 'overview'">
  <div class="review-summary">{stat(summary.get("accepted", 0), labels["accepted"])}{stat(summary.get("commented", 0), labels["commented"])}
    {stat(summary.get("todo", 0), labels["todo"])}{stat(summary.get("rejected", 0), labels["rejected"])}
    {stat(f'{summary.get("checked", 0)}/{summary.get("slices", 0)}', labels["checked"])}
    {stat(f'{summary.get("decided_questions", 0)}/{summary.get("questions", 0)}', labels["questions"])}</div>
  <div class="meta">{labels["approval"]}: {labels["yes"] if review.get("approved") else labels["no"]}</div>
  {f'<h3>{labels["warnings"]}</h3>{warnings}' if warnings else ""}{editor}
</div>'''
    decision_body = "".join(decisions) or '<span class="none">—</span>'
    slice_body = "".join(slices) or '<span class="none">—</span>'
    question_body = "".join(questions) or '<span class="none">—</span>'
    decisions_panel = f'<div class="review-tab-panel" data-show="$reviewTab == \'decisions\'"><h3>{labels["decisions"]}</h3>{decision_body}</div>'
    slices_panel = f'<div class="review-tab-panel" data-show="$reviewTab == \'slices\'"><h3>{labels["checklist"]}</h3>{slice_body}</div>'
    questions_panel = f'<div class="review-tab-panel" data-show="$reviewTab == \'questions\'"><h3>{labels["open_questions"]}</h3>{question_body}</div>'
    status = review.get("status", "BLOCKED")
    status_class = status.lower().replace(" ", "-")
    return f'''<div id="review-panel">
  <div class="meta">{escape(labels["review"])}: {source}</div>
  <h2>{escape(labels["review"])} <span class="review-status {status_class}">{escape(status)}</span></h2>
  {tabs}{overview}{decisions_panel}{slices_panel}{questions_panel}
  <p><button type="button" onclick="closePanel();select(null)">{labels["close"]}</button></p>
</div>'''


async def _request_payload(request: Request) -> dict:
    if request.headers.get("content-type", "").startswith("application/json"):
        return await request.json()
    form = await request.form()
    decisions = {}
    comments = {}
    slices = {}
    questions = {}
    for key, value in form.multi_items():
        value = str(value)
        if key.startswith("decision:"):
            decisions[key[9:]] = value
        elif key.startswith("comment:"):
            comments[key[8:]] = value
        elif key.startswith("slice:"):
            slices[key[6:]] = value.lower() in {"true", "on", "1"}
        elif key.startswith("question:"):
            questions[key[9:]] = value
    return {
        "expected_sha256": form.get("expected_sha256"),
        "decisions": [{"id": key, "state": state, "comment": comments.get(key, "")} for key, state in decisions.items()],
        "slices": [{"id": key, "checked": checked} for key, checked in slices.items()],
        "questions": [{"number": key, "answer": answer} for key, answer in questions.items() if answer.strip()],
    }


def _is_datastar(request: Request) -> bool:
    return request.headers.get("datastar-request", "").lower() == "true"


def _error_response(request: Request, message: str):
    if _is_datastar(request):
        content = f'<span id="review-save-error" class="review-warning">{escape(message)}</span>'
        return DatastarResponse(ServerSentEventGenerator.patch_elements(content, selector="#review-save-error", mode="outer"))
    return JSONResponse({"ok": False, "error": message}, status_code=409)


def _model_slice_ids(model_path: Path) -> set[str]:
    from em_browser import Loader, yaml

    model = yaml.load(model_path.read_text(), Loader) or {}
    return {str(item["id"]) for item in model.get("slices") or [] if item.get("id")}


def _review_statuses(model_path: Path, review: dict) -> dict[str, str]:
    checks = {item["id"]: item for item in review.get("slice_checks") or []}
    return {slice_id: "reviewed" if checks.get(slice_id, {}).get("checked") else "pending" if slice_id in checks else "unreviewed"
            for slice_id in _model_slice_ids(model_path)}
