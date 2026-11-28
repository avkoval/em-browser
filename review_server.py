"""Local Starlette server for the interactive Org review gate."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from html import escape
from pathlib import Path

from datastar_py.starlette import DatastarResponse, ServerSentEventGenerator
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route
from uvicorn import Config, Server
from watchfiles import awatch

from em_browser import build, build_model_data, load_review, slice_review_statuses, yaml
from review_editor import (
    ReviewConflictError,
    ReviewEditError,
    ReviewEditor,
    file_sha256,
)

logger = logging.getLogger(__name__)


class ReviewServer(Server):
    def __init__(self, app: Starlette, host: str, port: int):
        super().__init__(Config(app, host=host, port=port))
        self.app = app

    async def shutdown(self, sockets=None):
        # Uvicorn waits for streaming responses before running lifespan shutdown.
        self.app.state.shutting_down = True
        for stop_event in self.app.state.review_watchers:
            stop_event.set()
        await super().shutdown(sockets=sockets)


def create_app(model_path: Path, cfg: dict, base: Path, lang: str, review_path: Path, diagram_path: Path | None = None):
    editor = ReviewEditor(review_path)
    review_watchers: set[asyncio.Event] = set()
    model = build_model_data(model_path, cfg, base, lang)
    last_model_attempt = model["modelRevision"]
    watch_paths = {model_path.parent, review_path.parent}
    watch_names = {model_path.name, review_path.name}

    def current_model():
        nonlocal model, last_model_attempt
        try:
            source = model_path.read_bytes()
        except OSError:
            return model
        revision = hashlib.sha256(source).hexdigest()
        if revision != last_model_attempt:
            last_model_attempt = revision
            try:
                model = build_model_data(model_path, cfg, base, lang, source=source)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
                logger.warning("Keeping the previous model while %s cannot be loaded: %s", model_path, exc)
        return model

    async def index(request: Request):
        snapshot = current_model()
        page, _, _ = build(model_path, cfg, base, lang, review_path, diagram_path, True, "/api/review",
                           model_data=snapshot)
        review = load_review(review_path, snapshot["slices"])
        page = page.replace("<!--REVIEW_PANEL-->", render_review_panel(review, lang))
        return HTMLResponse(page)

    async def review_api(request: Request):
        if request.method == "GET":
            review = load_review(review_path, current_model()["slices"])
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
            slice_ids = current_model()["slices"]
            review = load_review(review_path, slice_ids)
            events = [
                ServerSentEventGenerator.patch_elements(
                    render_review_panel(review, lang, include_root=False), selector="#review-panel", mode="inner"
                ),
                ServerSentEventGenerator.patch_signals(
                    {"reviewStatuses": slice_review_statuses(slice_ids, review), "_reviewSavedId": payload.get("save_id")}
                ),
            ]
            return DatastarResponse(events)
        return JSONResponse({"ok": True, **result})

    async def review_stream(request: Request):
        """Publish model YAML and Org review changes over the same live connection."""

        async def events():
            if app.state.shutting_down:
                return
            stop_event = asyncio.Event()
            review_watchers.add(stop_event)
            try:
                last_hash = _review_hash(review_path)
                last_revision = request.query_params.get("model_revision", model["modelRevision"])
                async for changes in awatch(
                    *watch_paths,
                    # macOS can report /var and /private/var as different spellings of the same path.
                    watch_filter=lambda _change, changed_path: Path(changed_path).name in watch_names,
                    stop_event=stop_event,
                    debounce=200,
                    rust_timeout=5_000,
                    yield_on_timeout=True,
                    force_polling=True,
                    poll_delay_ms=300,
                    recursive=False,
                ):
                    if stop_event.is_set() or await request.is_disconnected():
                        return
                    if changes:
                        # Editors commonly save by replacing the file. Allow the replacement to settle.
                        await asyncio.sleep(0.05)
                    snapshot = current_model()
                    revision = snapshot["modelRevision"]
                    current_hash = _review_hash(review_path)
                    if current_hash == last_hash and revision == last_revision:
                        if not changes:
                            yield ": keep-alive\n\n"
                        continue
                    review = load_review(review_path, snapshot["slices"])
                    yield ServerSentEventGenerator.patch_elements(
                        render_review_panel(review, lang, include_root=False), selector="#review-panel", mode="inner"
                    )
                    signals = {"reviewStatuses": slice_review_statuses(snapshot["slices"], review)}
                    if revision != last_revision:
                        # A string replaces the old snapshot in one patch, including removed slices.
                        signals["_modelSnapshot"] = json.dumps(
                            {**snapshot, "review": review, "reviewStatuses": signals["reviewStatuses"]}, default=str
                        )
                    yield ServerSentEventGenerator.patch_signals(signals)
                    last_hash = current_hash
                    last_revision = revision
            finally:
                review_watchers.discard(stop_event)

        return DatastarResponse(events())

    routes = [
        Route("/", index),
        Route("/api/review", review_api, methods=["GET", "POST"]),
        Route("/api/review/stream", review_stream, methods=["GET"]),
    ]
    app = Starlette(debug=False, routes=routes)
    app.state.review_watchers = review_watchers
    app.state.shutting_down = False
    return app


LABELS = {
    "en": {
        "review": "Review", "overview": "Overview", "decisions": "Decisions", "slices": "Slices",
        "questions": "Questions", "accepted": "accepted", "commented": "commented", "todo": "TODO",
        "rejected": "rejected", "checked": "checked", "questions_decided": "questions decided",
        "approval": "explicit approval", "yes": "yes", "no": "no", "warnings": "Warnings",
        "checklist": "Slice checklist", "open_questions": "Open questions",
        "saving": "Saving…", "comment": "Add rationale or comment", "answer": "Answer", "close": "Close",
        "reviewed": "reviewed", "pending": "pending", "not_reviewed": "not reviewed", "missing": "missing",
    },
    "uk": {
        "review": "Перевірка", "overview": "Огляд", "decisions": "Рішення", "slices": "Слайси",
        "questions": "Питання", "accepted": "прийнято", "commented": "коментарі", "todo": "TODO",
        "rejected": "відхилено", "checked": "перевірено", "questions_decided": "питань вирішено",
        "approval": "явне схвалення", "yes": "так", "no": "ні", "warnings": "Попередження",
        "checklist": "Список слайсів", "open_questions": "Відкриті питання",
        "saving": "Збереження…", "comment": "Додайте обґрунтування або коментар", "answer": "Відповідь", "close": "Закрити",
        "reviewed": "перевірено", "pending": "очікує", "not_reviewed": "не перевірено", "missing": "відсутня",
    },
}


def render_review_panel(review: dict, lang: str, include_root: bool = True) -> str:
    """Render the server-owned review fragment patched by Datastar."""
    labels = LABELS.get(lang, LABELS["en"])
    summary = review.get("summary") or {}

    def text(value):
        return escape(str(value or "")).replace("\n", "<br>")

    def stat(value, label):
        return f'<div class="review-stat"><b>{escape(str(value))}</b><span class="meta">{escape(label)}</span></div>'

    def textarea(kind, key, placeholder):
        name = escape(f"{kind}:{key}")
        return (f'<textarea id="review-{name}" class="review-comment" name="{name}" '
                f'data-preserve-attr="class" placeholder="{escape(placeholder)}"></textarea>')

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
  <div class="review-controls"><select name="decision:{escape(decision["id"])}">{options}</select>
    {textarea("comment", decision["id"], labels["comment"])}</div>
</div>''')

    slices = []
    for item in review.get("slice_checks") or []:
        status = labels["reviewed"] if item["checked"] else labels["pending"]
        status_class = "reviewed" if item["checked"] else "pending"
        slices.append(f'''<div class="review-slice {status_class}">
  <span class="review-state">{"✓" if item["checked"] else "☐"}</span><b>{escape(item["id"])}</b>
  <input type="checkbox" name="slice:{escape(item["id"])}"{" checked" if item["checked"] else ""}>
  <div class="review-body">{text(item.get("text"))} · {status}</div>
</div>''')

    questions = []
    for question in review.get("open_questions") or []:
        decided = "DECIDED" in question["text"].upper()
        questions.append(f'''<div class="review-question">
  <span class="review-state">{"✓" if decided else "?"}</span><b>{escape(question["number"])}.</b> {text(question["text"])}
  {textarea("question", question["number"], labels["answer"])}
</div>''')

    warnings = "".join(f'<div class="review-warning">{text(warning)}</div>' for warning in review.get("warnings") or [])
    source = escape(review.get("path", ""))
    editor = f'''<div class="review-editor">
  <span data-show="$_reviewSaving">{labels["saving"]}</span>
</div>'''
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
    content = f'''<input type="hidden" id="review-sha" value="{escape(review.get("sha256") or "")}">
  <div class="meta">{escape(labels["review"])}: {source}</div>
  <h2>{escape(labels["review"])} <span class="review-status {status_class}">{escape(status)}</span></h2>
  <span id="review-save-error" role="alert"></span>
  {tabs}{overview}{decisions_panel}{slices_panel}{questions_panel}
  <p><button type="button" onclick="closePanel();select(null)">{labels["close"]}</button></p>'''
    if not include_root:
        return content
    return f'''<div id="review-panel" data-indicator:_reviewSaving
  data-on:review-save="@post('/api/review', {{payload: evt.detail, retry: 'never'}})">{content}</div>'''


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


def _review_hash(path: Path) -> str | None:
    return file_sha256(path) if path.exists() else None


def _error_response(request: Request, message: str):
    if _is_datastar(request):
        content = f'<span id="review-save-error" class="review-warning" role="alert">{escape(message)}</span>'
        return DatastarResponse(ServerSentEventGenerator.patch_elements(content, selector="#review-save-error", mode="outer"))
    return JSONResponse({"ok": False, "error": message}, status_code=409)
