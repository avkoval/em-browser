"""Local Starlette server for the interactive Org review.

The browser holds no rendering logic: every response is HTML rendered by ``em_browser_ui`` and sent as Datastar
fragment patches (plus a few signals: the review revision, slice statuses, saved-field flags).
"""

from __future__ import annotations

import asyncio
import datetime
import threading
import hashlib
import json
import logging
from pathlib import Path
from urllib.parse import quote

from datastar_py.starlette import DatastarResponse, read_signals
from datastar_py.starlette import ServerSentEventGenerator as SSE
from markupsafe import escape
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route
from uvicorn import Config, Server
from watchfiles import awatch

import agent_runner
import testcases
import voice
import meeting
from em_browser import (
    build,
    review_files,
    card_places,
    meeting_panel,
    build_model_data,
    confine,
    diagram_info,
    load_requirements,
    load_review,
    load_tests,
    not_ready,
    page_data,
    preview_proposals,
    requirement_paths,
    requirements_revision,
    yaml,
)
from em_browser_ui import (
    card_key,
    render_popup,
    render_card_form,
    render_card_notes,
    render_chapter_graph,
    render_detail,
    render_meeting_body,
    render_meetings,
    render_notes_page,
    render_model_fragments,
    render_note_form,
    render_question_lists,
    render_review_body,
)
from review_editor import ReviewEditError, ReviewEditor, file_sha256
from review_export import WORKBOOK_MIME, tests_workbook_bytes, workbook_bytes

# Notes, consent and held-note decisions are accepted only from this computer (review 2026-11-29 D10).
LOCAL_HOSTS = {"127.0.0.1", "::1"}

logger = logging.getLogger(__name__)


class ReviewServer(Server):
    def __init__(self, app: Starlette, host: str, port: int, verbose: bool = False, on_exit=None):
        # Quiet unless verbose: warnings and errors only, no line per request (review 2026-11-30 D1).
        super().__init__(Config(app, host=host, port=port, log_level="info" if verbose else "warning",
                                access_log=verbose))
        self.app = app
        self.on_exit = on_exit

    async def shutdown(self, sockets=None):
        # Uvicorn waits for streaming responses before running lifespan shutdown.
        self.app.state.shutting_down = True
        for stop_event in self.app.state.review_watchers:
            stop_event.set()
        await super().shutdown(sockets=sockets)
        # Clean up here: after shutdown, uvicorn re-raises SIGTERM, which ends the process before run() returns.
        if self.on_exit:
            self.on_exit()


def create_app(model_path: Path, cfg: dict, base: Path, lang: str, review_path: Path, diagram_path: Path | None = None):
    editor = ReviewEditor(review_path)
    files = meeting.MeetingFiles(review_path, model_path, cfg.get("_root"))
    root = cfg.get("_root")
    agent_status = agent_runner.files_of(root, review_path)["status"] if root else None
    review_watchers: set[asyncio.Event] = set()
    model = build_model_data(model_path, cfg, base, lang)
    last_model_attempt = (model["modelRevision"], model["requirementsRevision"])
    registers = requirement_paths(cfg, base)
    watch_paths = {model_path.parent, review_path.parent, *(path.parent for path in registers)}
    watch_names = {model_path.name, review_path.name, testcases.FILE_NAME, *(path.name for path in registers)}
    # the agent's and the voice agent's status show in the Meeting panel (voice review 2026-12-02, D13)
    voice_status = voice.status_file(root, review_path) if root else None
    for status_path in (agent_status, voice_status):
        if status_path is not None:
            watch_paths.add(status_path.parent)
            watch_names.add(status_path.name)
    if root:        # starting… / stopping… (agent and voice controls D1)
        watch_names.update({f"{agent_runner.action_name(review_path)}.action.json",
                            f"{voice.action_name(review_path)}.action.json"})
    diagram = diagram_info(diagram_path)

    def current_model():
        nonlocal model, last_model_attempt
        try:
            source = model_path.read_bytes()
            requirements = load_requirements(cfg, base)
            tests = load_tests(model_path, cfg)
        except (OSError, ValueError):
            return model
        revision = (hashlib.sha256(source).hexdigest(), requirements_revision(requirements, tests))
        if revision != last_model_attempt:
            last_model_attempt = revision
            try:
                model = build_model_data(model_path, cfg, base, lang, source=source, requirements=requirements,
                                         tests=tests)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
                logger.warning("Keeping the previous model while %s cannot be loaded: %s", model_path, exc)
        return model

    def snapshot():
        """The current model (with open meeting proposals drawn in) and review, read from disk, as the page renders."""
        model_data = preview_proposals(model_path, cfg, base, lang, current_model(), review_path)
        review = load_review(review_path, model_data["slices"])
        review["files"] = review_list()
        return page_data(model_data, review, diagram, cfg.get("_root"), files.state()), review

    def switch_to(path: Path) -> None:
        """Serve another review file from now on, for every page (review 2026-12-02, decision pop-up, D9)."""
        nonlocal review_path, editor, files, agent_status, voice_status
        review_path = path
        editor = ReviewEditor(review_path)
        files = meeting.MeetingFiles(review_path, model_path, root)
        agent_status = agent_runner.files_of(root, review_path)["status"] if root else None
        voice_status = voice.status_file(root, review_path) if root else None
        watch_names.update(p.name for p in (review_path, agent_status, voice_status) if p is not None)
        watch_names.update({f"{agent_runner.action_name(review_path)}.action.json",
                            f"{voice.action_name(review_path)}.action.json"})

    def review_list():
        """The review files next to the model with their state, the current one marked (D8)."""
        slices = current_model()["slices"]
        listed = []
        for f in review_files(model_path.parent):
            state = load_review(f["path"], slices)
            listed.append({"file": f["file"], "date": f["date"], "current": f["path"] == review_path.resolve(),
                           "status": state["status"], "approved": state["approved"]})
        return listed

    def meeting_view(data=None):
        data = data or preview_proposals(model_path, cfg, base, lang, current_model(), review_path)
        return meeting_panel(data, review_path, root, lang, cfg=cfg)[0]

    def in_background(work, name: str, label: str) -> None:
        """Run a start or stop off the request; mark it at once, so the answer already shows the spinner."""
        import server_control
        if root:
            server_control.action_file(root, name).write_text(
                json.dumps({"action": label, "since": datetime.datetime.now().isoformat(timespec="seconds")}),
                encoding="utf-8")

        def run():
            try:
                work()
            except Exception as exc:        # the action file keeps the reason; the panel shows it
                logger.warning("%s failed: %s", name, exc)
        threading.Thread(target=run, name=name, daemon=True).start()

    def panel_signature():
        """What the Meeting panel shows from outside the review file: the agent's status, the voice agent's line."""
        import server_control
        agent = agent_status.read_bytes() if agent_status and agent_status.exists() else b""
        if root:
            for name in (agent_runner.action_name(review_path), voice.action_name(review_path)):
                path = server_control.action_file(root, name)
                agent += path.read_bytes() if path.exists() else b""
        shown = voice.panel(root, review_path, lang) if root else None
        return agent + json.dumps(shown and shown["status"]).encode()

    def card_signature():
        """What the timeline shows of the meeting: the waiting-note markers per card."""
        return json.dumps(sorted(map(list, meeting.waiting_counts(files.state()).items())), default=str)

    def process():
        """The meeting automations (screen new notes, apply accepted proposals) after every change."""
        try:
            for event in files.process():
                logger.info("meeting: %s", event)
        except (OSError, ValueError) as exc:
            logger.warning("meeting automations failed: %s", exc)

    def proposals_signature():
        return json.dumps(meeting.open_proposals(files.state()), sort_keys=True, default=str)

    def questions_event(data, review):
        return SSE.patch_elements(render_question_lists(data, review, lang=lang), selector="#question-lists", mode="inner")

    def review_events(data, review, saved_fields=(), questions=True):
        """Patches after the Org file changed: the review panel, card statuses, and the revision the forms send.

        The question lists are kept out of the panel's patch; ``questions=False`` (an autosave, a file change) leaves
        them as they are, so an answered question does not move away while the reviewer is still writing.
        """
        return [
            SSE.patch_elements(render_review_body(data, review, lang=lang)),
            *([questions_event(data, review)] if questions else []),
            SSE.patch_elements(render_meeting_body(meeting_view(data), lang=lang)),
            *(SSE.patch_elements(html) for html in render_card_notes(data, review, lang=lang)),
            SSE.patch_signals({"_sha": review.get("sha256") or "", "_reviewrev": review.get("sha256") or "",
                               "_consent": meeting.today_consent(files.state(), datetime.date.today()) is not None,
                               "_status": data["reviewStatuses"],
                               "_dirty": {field: False for field in saved_fields},
                               "_saved": {field: True for field in saved_fields}}),
        ]

    def model_events(data, review):
        """Patches after the YAML model changed: timelines, index, search, chapter list; the open detail re-fetches."""
        events = [SSE.patch_elements(fragment) for fragment in render_model_fragments(data, review, lang=lang)]
        events.append(SSE.patch_signals({"_modelrev": data["modelRevision"],
                                         "_requirementsrev": data["requirementsRevision"], "_status": data["reviewStatuses"],
                                         "_chapters": [c["id"] for c in data["chapters"]]}))
        return events

    async def index(request: Request):
        page, _, _ = build(model_path, cfg, base, lang, review_path, diagram_path, True, model_data=current_model(),
                           review_list=review_list())
        return HTMLResponse(page)

    async def detail(request: Request):
        """The detail panel for the route the browser is on (``#chapter/target``), rendered on request."""
        signals = await read_signals(request) or {}
        data, review = snapshot()
        chapter, _, target = str(signals.get("route") or "").partition("/")
        ids = [c["id"] for c in data["chapters"]]
        html = render_detail(data, review, target, lang=lang, editable=True) if chapter in ids and target else ""
        # morphed, so a note field someone is typing in (data-ignore-morph) survives a refresh
        return DatastarResponse(SSE.patch_elements(f'<div id="detail-body">{html}</div>'))

    async def chapter_graph(request: Request):
        """The chapter graph, drawn by Graphviz when the viewer first opens it (review 2026-12-14, D5)."""
        html = await asyncio.to_thread(render_chapter_graph, current_model(), root, lang)
        return DatastarResponse(SSE.patch_elements(html))

    async def review_api(request: Request):
        if request.method == "GET":
            return JSONResponse(load_review(review_path, current_model()["slices"]))
        payload = {}
        try:
            payload = await _request_payload(request)
            if payload.get("approve"):
                # approval only for a READY review (review 2026-11-30 D12)
                problem = not_ready(load_review(review_path, current_model()["slices"]))
                if problem:
                    raise ReviewEditError(problem)
                payload["approve"] = datetime.date.today().isoformat()
            result = editor.apply(payload)
            process()       # an ACCEPTED proposal is written into the model right away
        except (ReviewEditError, ValueError) as exc:
            if not _is_datastar(request):
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)
            data, review = snapshot()
            # Re-render so the controls show the file's real state again, then say why the save failed.
            error = (f'<div id="review-save-error" class="alert" data-variant="destructive" role="alert">'
                     f'<section>{escape(str(exc))}</section></div>')
            # a decision made from its pop-up shows the reason there too (decision pop-up D5)
            popup_errors = [SSE.patch_elements(f'<div id="popup-error-{escape(d.get("id", ""))}" class="alert" '
                                               f'data-variant="destructive" role="alert"><section>{escape(str(exc))}'
                                               f'</section></div>') for d in payload.get("decisions") or []
                            if isinstance(d, dict)] if isinstance(payload, dict) else []
            return DatastarResponse([*review_events(data, review), SSE.patch_elements(error), *popup_errors])
        if not _is_datastar(request):
            return JSONResponse({"ok": True, **result})
        data, review = snapshot()
        return DatastarResponse(review_events(data, review, _text_fields(payload), questions=False))

    def export_review(_request: Request):
        try:
            path = confine(review_path, root)
            review = load_review(path, ())
        except (OSError, ValueError):
            return JSONResponse({"error": "Review file unavailable"}, status_code=404)
        if not review["exists"]:
            return JSONResponse({"error": "Review file unavailable"}, status_code=404)
        return _workbook(workbook_bytes(review, lang), path.with_suffix(".xlsx").name)

    def export_tests(_request: Request):
        """export-test-cases: the workbook QA works through (review 2026-12-23, D11)."""
        data = current_model()
        if data["tests"] is None:
            return JSONResponse({"error": "No test cases"}, status_code=404)
        return _workbook(tests_workbook_bytes(data, lang), f"{data['title']}-test-cases.xlsx")

    def meetings_html(route: str, error: str = "") -> str:
        """The Meetings view for a route (review 2026-12-16, meeting analysis)."""
        data, _ = snapshot()
        agent = agent_runner.view(root, review_path) if root else None
        return render_meetings(files.review_texts(), route, lang=lang, places=card_places(data),
                               current=review_path.name, agent=agent, error=error)

    async def meetings_fragment(request: Request):
        signals = await read_signals(request) or {}
        route = str(signals.get("route") or "")
        if not route.startswith("!meetings"):
            return DatastarResponse(SSE.patch_elements('<div id="meetings-body"></div>'))
        return DatastarResponse(SSE.patch_elements(meetings_html(route)))

    def review_file_path(name: str) -> Path:
        """A review file next to the model (or the current one) by its name; nothing else is written."""
        if name == review_path.name:
            return review_path
        found = next((f["path"] for f in review_files(model_path.parent) if f["file"] == name), None)
        if found is None:
            raise meeting.MeetingError("not-found", f"no review file {name} next to the model")
        return confine(found, root)

    async def analysis_api(request: Request):
        """d, q, p, x and s on a meeting's page (review 2026-12-16, meeting analysis, D4, D5, D7)."""
        import analysis
        action = request.path_params["action"]
        form = await request.form()
        route = str(form.get("route") or "!meetings")
        name, note = str(form.get("review") or ""), str(form.get("note") or "")
        try:
            if (request.client.host if request.client else "") not in app.state.local_hosts:
                raise meeting.MeetingError("forbidden", "notes are acted on only on the computer running the server")
            texts = files.review_texts()

            def also(review):          # the current review as it is under the lock
                return {**texts, review_path.name: review}
            if action == "decide":
                files.run(lambda review, model: analysis.make_decision(review, also(review), name, note,
                                                                       str(form.get("title") or "")))
            elif action == "ask":
                files.run(lambda review, model: analysis.ask_question(review, also(review), name, note,
                                                                      str(form.get("title") or "")))
            elif action == "send":
                files.run(lambda review, model: analysis.send_note(review, also(review), name, note,
                                                                   now=datetime.datetime.now()))
                process()
            elif action == "close":
                target = meeting.MeetingFiles(review_file_path(name), model_path, root)
                target.run(lambda review, model: analysis.close_note(review, name, note, str(form.get("reason") or "")))
            elif action == "summarise":
                files.run(lambda review, model: analysis.request_summary(review, also(review), name,
                                                                         str(form.get("date") or "")))
            else:
                raise meeting.MeetingError("not-found", f"no analysis action {action}")
        except meeting.MeetingError as exc:
            return DatastarResponse([SSE.patch_elements(meetings_html(route, str(exc).split(": ", 1)[1]))])
        return DatastarResponse([SSE.patch_elements(meetings_html(route)), SSE.patch_signals({"_anform": ""})])

    async def meeting_notes(_request: Request):
        """Every note of the meeting on its own page, opened by "See all" (review 2026-12-16, meeting board, D7)."""
        return HTMLResponse(render_notes_page(meeting_view(), lang=lang), headers={"Cache-Control": "no-store"})

    async def meeting_api(request: Request):
        """Add a note, record consent, release or discard a held note; answered with fragment patches."""
        action = request.path_params["action"]
        form = await request.form()
        try:
            if (request.client.host if request.client else "") not in app.state.local_hosts:
                raise meeting.MeetingError("forbidden", "notes are added only on the computer running the server")
            if action == "note":
                kind, _, name = str(form.get("about") or "").partition(":")
                about = {kind: name} if kind in ("slice", "screen") and name else None
                places = card_places(preview_proposals(model_path, cfg, base, lang, current_model(), review_path))
                files.run(lambda review, model: meeting.add_note(review, str(form.get("text") or ""),
                                                                 now=datetime.datetime.now(), about=about,
                                                                 cards=places))
            elif action == "consent":
                files.run(lambda review, model: meeting.record_consent(review, str(form.get("participants") or ""),
                                                                       today=datetime.date.today()))
            elif action == "agent":
                if not root:
                    raise meeting.MeetingError("invalid", "the agent needs a project root")
                # answered at once; the start or stop runs in the background and shows "starting…" / "stopping…" on
                # every page until it is done (agent and voice controls D1)
                review_now = review_path
                work = ((lambda: agent_runner.stop(root, review_now)) if form.get("do") == "stop"
                        else (lambda: agent_runner.start(model_path, review_now, cfg, root)))
                in_background(work, agent_runner.action_name(review_now),
                              "stopping" if form.get("do") == "stop" else "starting")
            elif action == "voice":
                if not root:
                    raise meeting.MeetingError("invalid", "listening needs a project root")
                # the same start and stop as `em-browser voice --start|--stop` (agent and voice controls D6)
                review_now = review_path
                stopping = form.get("do") == "stop"
                in_background((lambda: voice.stop_listening(root, review_now)) if stopping
                              else (lambda: voice.start_listening(model_path, review_now, cfg, root)),
                              voice.action_name(review_now), "stopping" if stopping else "starting")
            elif action == "held":
                files.run(lambda review, model: meeting.decide_held_note(review, str(form.get("note") or ""),
                                                                         str(form.get("action") or "")))
            else:
                raise meeting.MeetingError("not-found", f"no meeting action {action}")
            process()
        except meeting.MeetingError as exc:
            if not _is_datastar(request):
                return JSONResponse({"ok": False, "error": exc.category, "message": str(exc)}, status_code=409)
            error = (f'<div id="meeting-error" class="alert" data-variant="destructive" role="alert">'
                     f'<section>{escape(str(exc))}</section></div>')
            return DatastarResponse([SSE.patch_elements(render_meeting_body(meeting_view(), lang=lang)),
                                     SSE.patch_elements(error)])
        if not _is_datastar(request):
            return JSONResponse({"ok": True})
        data, review = snapshot()
        events = [*review_events(data, review), *model_events(data, review)]
        if action == "note" and about:   # a fresh, empty field for the card the note came from
            events.append(SSE.patch_elements(render_card_form(data, review, about, lang=lang),
                                             selector=f"#discuss-form-{card_key(about)}", mode="replace"))
        else:
            events.append(SSE.patch_elements(render_note_form(meeting_view(data), lang=lang),
                                             selector="#meeting-note-form", mode="replace"))
        return DatastarResponse(events)

    async def switch_api(request: Request):
        """switch-review-file: serve another review file next to the model, for every page (D8, D9)."""
        form = await request.form()
        try:
            if (request.client.host if request.client else "") not in app.state.local_hosts:
                raise meeting.MeetingError("forbidden", "the review is switched only on the computer running the server")
            name = str(form.get("file") or "")
            target = next((f["path"] for f in review_files(model_path.parent) if f["file"] == name), None)
            if target is None:
                raise meeting.MeetingError("not-found", f"no review file {name} next to the model")
            if target != review_path.resolve():
                logger.info("review: switched from %s to %s", review_path.name, target.name)
                switch_to(target)
                process()
        except meeting.MeetingError as exc:
            if not _is_datastar(request):
                return JSONResponse({"ok": False, "error": exc.category, "message": str(exc)}, status_code=409)
            error = (f'<div id="review-save-error" class="alert" data-variant="destructive" role="alert">'
                     f'<section>{escape(str(exc))}</section></div>')
            return DatastarResponse(SSE.patch_elements(error))
        if not _is_datastar(request):
            return JSONResponse({"ok": True, "review": str(review_path)})
        data, review = snapshot()
        return DatastarResponse([*model_events(data, review), *review_events(data, review)])

    def questions_api(_request: Request):
        """The question lists again, when the reviewer switches tabs."""
        data, review = snapshot()
        return DatastarResponse(questions_event(data, review))

    async def later_api(request: Request):
        """set-slice-later: For later… / Back to now on a card (slices for later, round 2: D6-D8)."""
        form = await request.form()
        sid = str(form.get("slice") or "")
        try:
            if (request.client.host if request.client else "") not in app.state.local_hosts:
                raise meeting.MeetingError("forbidden", "the model is changed only on the computer running the server")
            if str(form.get("expected_model_revision") or "") != current_model()["modelRevision"]:
                raise meeting.MeetingError("conflict", "the model changed; look at the slice again")
            do = request.query_params.get("do", "save")
            later = None if do == "now" else str(form.get("later") or "")
            files.update(lambda review, model: meeting.set_later(review, model, sid, later, to_group=do == "group",
                                                                 today=datetime.date.today(),
                                                                 now=datetime.datetime.now()))
        except meeting.MeetingError as exc:
            if not _is_datastar(request):
                return JSONResponse({"ok": False, "error": exc.category, "message": str(exc)}, status_code=409)
            error = (f'<div id="later-error-{escape(sid)}" class="alert" data-variant="destructive" role="alert">'
                     f'<section>{escape(str(exc))}</section></div>')
            return DatastarResponse(SSE.patch_elements(error))
        if not _is_datastar(request):
            return JSONResponse({"ok": True})
        data, review = snapshot()
        return DatastarResponse([*model_events(data, review), *review_events(data, review)])

    def popup_state():
        """What the pop-ups compare: the current review's decisions and questions, and the review files."""
        return meeting.announcements(files.state()), {f["file"] for f in review_files(model_path.parent)}

    async def review_stream(request: Request):
        """Publish model YAML and Org review changes over one live connection."""

        async def events():
            if app.state.shutting_down:
                return
            stop_event = asyncio.Event()
            review_watchers.add(stop_event)
            try:
                last_hash = _review_hash(review_path)
                last_revision = request.query_params.get("model_revision", model["modelRevision"])
                last_requirements = request.query_params.get("requirements_revision", model["requirementsRevision"])
                last_proposals = proposals_signature()
                last_cards = card_signature()
                last_agent = panel_signature()
                last_path = review_path
                # pop-ups (decision pop-up review): only what appears after this page opened (D2, D7, D10)
                seen, known_files = popup_state()
                popped: set[str] = set()     # the pop-ups this page has, so an update morphs only those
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
                        process()   # notes typed in Emacs, proposals accepted in Emacs
                    data, review = snapshot()
                    revision, current_hash = data["modelRevision"], _review_hash(review_path)
                    model_changed = revision != last_revision or data["requirementsRevision"] != last_requirements
                    items, names = popup_state()
                    switched = review_path != last_path
                    if switched:
                        last_path = review_path
                        model_changed = True        # redraw the fragments: statuses come from the review
                    patches, seen, popped, known_files = popup_events(seen, popped, known_files, items, names,
                                                                      switched=switched, lang=lang)
                    for event in patches:
                        yield event
                    proposals = proposals_signature()
                    cards = card_signature()
                    agent_now = panel_signature()
                    if current_hash == last_hash and not model_changed and agent_now == last_agent:
                        if not changes:
                            yield ": keep-alive\n\n"
                        continue
                    if model_changed or proposals != last_proposals or cards != last_cards:
                        for event in model_events(data, review):
                            yield event
                    for event in review_events(data, review, questions=switched):
                        yield event
                    last_hash, last_revision, last_proposals, last_cards = current_hash, revision, proposals, cards
                    last_requirements = data["requirementsRevision"]
                    last_agent = agent_now
            finally:
                review_watchers.discard(stop_event)

        return DatastarResponse(events())

    routes = [
        Route("/", index),
        Route("/fragments/detail", detail, methods=["GET"]),
        Route("/fragments/chapter-graph", chapter_graph, methods=["GET"]),
        Route("/api/review", review_api, methods=["GET", "POST"]),
        Route("/api/review/export.xlsx", export_review, methods=["GET"]),
        Route("/api/tests/export.xlsx", export_tests, methods=["GET"]),
        Route("/api/review/stream", review_stream, methods=["GET"]),
        Route("/api/review/questions", questions_api, methods=["GET"]),
        Route("/api/meeting/{action}", meeting_api, methods=["POST"]),
        Route("/meeting/notes", meeting_notes, methods=["GET"]),
        Route("/fragments/meetings", meetings_fragment, methods=["GET"]),
        Route("/api/analysis/{action}", analysis_api, methods=["POST"]),
        Route("/api/review/switch", switch_api, methods=["POST"]),
        Route("/api/model/later", later_api, methods=["POST"]),
    ]
    app = Starlette(debug=False, routes=routes)
    app.state.review_watchers = review_watchers
    app.state.local_hosts = set(LOCAL_HOSTS)
    app.state.watch_names = watch_names
    app.state.shutting_down = False
    return app



def popup_events(seen: dict, popped: set, known_files: set, items: dict, names: set, *, switched: bool,
                 lang: str) -> tuple[list, dict, set, set]:
    """announce-new-decision for one page: pop-ups for decisions and questions new since the page opened, updates of
    the ones it shows, and new review files (review 2026-12-02, decision pop-up). Returns the patches and the new
    page state (seen items, shown pop-ups, known review files)."""
    patches = []
    if switched:        # the new review's items are not new; the old review's pop-ups go (their numbers are reused)
        patches += [SSE.patch_elements('<div id="popups" class="popups" aria-live="polite"></div>', mode="replace"),
                    SSE.patch_signals({"_pops": [], "_popclosed": []})]
        return patches, items, set(), names
    popped = set(popped)
    for key, item in items.items():
        if key not in seen:
            popped.add(key)
            patches.append(SSE.patch_elements(render_popup(item, lang=lang), selector="#popups", mode="prepend"))
        elif key in popped and seen[key] != item:     # decided elsewhere: shown with its new state, no buttons (D5)
            patches.append(SSE.patch_elements(render_popup(item, lang=lang)))
    for name in sorted(names - known_files):          # a new review file is offered, not opened (D10)
        patches.append(SSE.patch_elements(render_popup({"kind": "review-file", "id": "", "title": name}, lang=lang),
                                          selector="#popups", mode="prepend"))
    return patches, items, popped, set(names)


def _workbook(content: bytes, filename: str) -> Response:
    encoded = quote(filename, safe="")
    disposition = f'attachment; filename="{filename}"' if encoded == filename else f"attachment; filename*=UTF-8''{encoded}"
    return Response(content, media_type=WORKBOOK_MIME,
                    headers={"Content-Disposition": disposition, "Cache-Control": "no-store"})


async def _request_payload(request: Request) -> dict:
    """A JSON payload, or one review item's form (``decision:ID``, ``comment:ID``, ``slice:ID``, ``question:N``)."""
    if request.headers.get("content-type", "").startswith("application/json"):
        return await request.json()
    form = await request.form()
    states, comments, previous, slices, questions, finals = {}, {}, {}, {}, {}, {}
    for key, value in form.multi_items():
        kind, _, item = key.partition(":")
        value = str(value)
        if kind == "decision":
            states[item] = value
        elif kind == "comment":
            comments[item] = value
        elif kind == "previous_comment":
            previous[item] = value
        elif kind == "slice":
            slices[item] = value.lower() in {"true", "on", "1"}  # a hidden "false" precedes the checkbox
        elif kind == "question":
            questions[item] = value
        elif kind == "final":
            finals[item] = value
    decisions = []
    for item in dict.fromkeys([*states, *comments, *finals]):
        update = {"id": item, "comment": comments.get(item, ""), "previous_comment": previous.get(item, "")}
        if item in states:
            update["state"] = states[item]
        if item in finals:
            update["final"] = finals[item]
        decisions.append(update)
    return {
        "approve": form.get("approve") == "1",
        "withdraw": form.get("withdraw") == "1",
        "expected_sha256": form.get("expected_sha256"),
        "decisions": decisions,
        "slices": [{"id": key, "checked": checked} for key, checked in slices.items()],
        "questions": [{"number": key, "answer": answer} for key, answer in questions.items() if answer.strip()],
    }


def _text_fields(payload: dict) -> list[str]:
    """The text fields a save confirmed, so the browser marks exactly those as saved."""
    fields = [f"comment:{d['id']}" for d in payload.get("decisions") or [] if d.get("comment")]
    return fields + [f"question:{q['number']}" for q in payload.get("questions") or []]


def _is_datastar(request: Request) -> bool:
    return request.headers.get("datastar-request", "").lower() == "true"


def _review_hash(path: Path) -> str | None:
    return file_sha256(path) if path.exists() else None
