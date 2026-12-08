"""Readable arrows in large chapters (review 2026-12-08, large chapters): reference cards for distant events, long
arrows on selection, and the chapter map on the index."""

import tempfile
from pathlib import Path

import yaml

import em_browser
from em_browser_ui import View, render_model_fragments, render_page


def producer(sid, *events, chapter="plan"):
    return {"id": sid, "chapter": chapter, "type": "state-change", "screen": "tasks", "command": f"{sid}/do",
            "events": list(events)}


def reader(sid, *events, chapter="plan"):
    return {"id": sid, "chapter": chapter, "type": "state-view", "screen": "plan", "read_model": sid,
            "events": list(events)}


def fillers(n, chapter="plan"):
    return [producer(f"step-{chapter}-{i}", f"{chapter}-step/done-{i}", chapter=chapter) for i in range(n)]


def build(slices, cfg=None):
    """The model data for these slices, as em-browser builds it from a model file and an em-browser.yaml."""
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "event-model.yaml"
        path.write_text(yaml.safe_dump({"model": "plan", "slices": slices}))
        if cfg is not None:
            (Path(temp) / "em-browser.yaml").write_text(yaml.safe_dump(cfg))
        config, base = em_browser.load_config(path, None)
        return em_browser.build_model_data(path, config, base, "en")


def timeline(data, chapter="plan"):
    view = View(data, None)
    return view.timeline(next(c for c in view.chapters if c["id"] == chapter))


def card(t, node_id):
    return next(n for n in t["nodes"] if n["id"] == node_id)


def edge(t, a, b):
    return next(e for e in t["edges"] if e["a"] == a and e["b"] == b)


def far_model(gap):
    """add-task in column 3 (0-based 2); show-plan ``gap`` columns later."""
    return [*fillers(2), producer("add-task", "task/added"), *fillers(gap - 1, "plan"),
            reader("show-plan", "task/added")]


# --- show-distant-events-as-reference-cards ------------------------------------------------------------------------

def test_an_event_read_more_than_six_columns_after_its_producer_is_a_dashed_card_under_the_read_model():
    t = timeline(build(far_model(9)))
    ref = card(t, "ref-show-plan-0")
    assert ref["ghost"] and ref["label"] == "task/added" and ref["sub"] == "from add-task"
    assert ref["x"] == card(t, "rm-show-plan")["x"]                                     # under its read model
    assert not edge(t, "ref-show-plan-0", "rm-show-plan")["long"]                       # the short arrow: always
    assert edge(t, "ev-add-task-0", "rm-show-plan")["long"]                             # the real one: on selection


def test_an_event_read_within_six_columns_keeps_its_arrow():
    t = timeline(build(far_model(6)))
    assert not [n for n in t["nodes"] if n["id"].startswith("ref-")]
    assert not edge(t, "ev-add-task-0", "rm-show-plan")["long"]
    assert not t["long"]


def test_clicking_a_reference_card_selects_the_producing_event_and_scrolls_to_it():
    data = build(far_model(9))
    t = timeline(data)
    assert card(t, "ref-show-plan-0")["target"] == "ev-add-task-0"
    page = render_page(data, None, lang="en")
    ref = page.split('data-id="ref-show-plan-0"', 1)[0].rsplit("<a ", 1)[1]
    assert 'href="#plan/ev-add-task-0"' in ref
    producer_card = page.split('data-id="ev-add-task-0"', 1)[1].split(">", 1)[0]
    assert "scrollIntoView" in producer_card                                            # the selected card scrolls in
    long = edge(t, "ev-add-task-0", "rm-show-plan")
    assert {"ev-add-task-0", "rm-show-plan", "ref-show-plan-0"} <= set(long["ends"])   # drawn once it is selected


def test_a_long_arrow_limit_of_0_keeps_every_arrow():
    t = timeline(build(far_model(40), {"long_arrow_columns": 0}))
    assert not [n for n in t["nodes"] if n["id"].startswith("ref-")]
    assert not any(e["long"] for e in t["edges"])


def test_a_long_arrow_limit_that_is_not_a_whole_number_is_a_model_warning_and_the_default_is_used():
    data = build(far_model(9), {"long_arrow_columns": "many"})
    assert "long_arrow_columns: a whole number of columns (0 turns reference cards off)" in data["modelWarnings"]
    assert card(timeline(data), "ref-show-plan-0")                                     # 6 still applies
    assert card(timeline(build(far_model(7), {"long_arrow_columns": 10})), "rm-show-plan")
    assert not timeline(build(far_model(7), {"long_arrow_columns": 10}))["long"]


def test_the_events_lane_is_tall_enough_for_reference_cards():
    t = timeline(build([*fillers(1), producer("add-task", "task/added", "task/named"), *fillers(8),
                        reader("show-plan", "task/added", "task/named", "other/seen")]))
    events_lane = t["lanes"][-1]
    assert max(n["y"] + n["h"] for n in t["nodes"]) <= events_lane["y"] + events_lane["h"]


# --- show-long-arrows-on-selection ---------------------------------------------------------------------------------

def selection_model():
    return [producer("add-task", "task/added"), producer("close-task", "task/closed"), *fillers(8),
            reader("show-plan", "task/added", "task/closed"), reader("show-report", "task/added")]


def drawn(t, selected):
    """The long arrows the page draws when ``selected`` is the target (the data-show expression of a long arrow)."""
    return sorted(f"{e['a']} → {e['b']}" for e in t["edges"] if e["long"] and (selected in e["ends"]))


def test_selecting_the_producer_event_draws_its_long_arrows_and_no_others():
    t = timeline(build(selection_model()))
    assert drawn(t, "ev-add-task-0") == ["ev-add-task-0 → rm-show-plan", "ev-add-task-0 → rm-show-report"]


def test_selecting_a_read_model_draws_the_long_arrows_of_every_event_it_reads():
    t = timeline(build(selection_model()))
    assert drawn(t, "rm-show-plan") == ["ev-add-task-0 → rm-show-plan", "ev-close-task-0 → rm-show-plan"]


def test_the_all_arrows_switch_draws_every_long_arrow_and_is_remembered_in_this_browser():
    page = render_page(build(selection_model()), None, lang="en")
    long_arrows = [part.split(">", 1)[0] for part in page.split('class="edge long"')[1:]]
    assert len(long_arrows) == 3
    assert all("data-show='$_allarrows ||" in a for a in long_arrows)
    assert "localStorage.getItem('em-all-arrows') == '1'" in page                     # read when the page opens
    assert "localStorage.setItem('em-all-arrows', $_allarrows ? '1' : '0')" in page   # written on every switch
    switch = page.split('id="all-arrows"', 1)[1].split("</button>", 1)[0]
    assert '$_allarrows = !$_allarrows' in switch and "All arrows" in switch


def test_a_chapter_without_long_arrows_has_no_switch():
    data = build([*selection_model(), producer("a", "x/a", chapter="small"), reader("b", "x/a", chapter="small")])
    view = View(data, None)
    assert view.long_arrow_chapters() == ["plan"]
    page = render_page(data, None, lang="en")
    switch = page.split('id="all-arrows"', 1)[1].split(">", 1)[0]
    assert """data-show='["plan"].includes($chap)'""" in switch
    fragments = render_model_fragments(data, None, lang="en")
    assert any('id="all-arrows"' in f for f in fragments)                               # follows model edits


# --- show-chapter-map ----------------------------------------------------------------------------------------------

def three_chapters():
    return [producer("open-presale", "presale/opened", "presale/renamed", chapter="presale"),
            producer("upload-document", "document/uploaded", chapter="documents"),
            reader("show-plan", "presale/opened", "presale/renamed", "document/uploaded", chapter="plan")]


def chapter_map(slices):
    return View(build(slices), None).chapter_map()


def test_the_index_shows_the_chapters_in_model_order_with_an_arc_for_every_chapter_that_reads_anothers_events():
    m = chapter_map(three_chapters())
    assert [b["id"] for b in m["boxes"]] == ["presale", "documents", "plan"]
    assert [b["slices"] for b in m["boxes"]] == [1, 1, 1]
    assert [(a["from"], a["to"], a["events"], a["above"]) for a in m["arcs"]] == [
        ("presale", "plan", 2, True), ("documents", "plan", 1, True)]
    thick, thin = m["arcs"]
    assert thick["width"] > thin["width"]


def test_an_arc_to_an_earlier_chapter_is_drawn_below_the_boxes():
    m = chapter_map([reader("show-presale", "plan/approved", chapter="presale"),
                     producer("approve-plan", "plan/approved", chapter="plan")])
    (arc,) = m["arcs"]
    assert (arc["from"], arc["to"], arc["events"], arc["above"]) == ("plan", "presale", 1, False)
    box_bottom = m["boxes"][0]["y"] + m["boxes"][0]["h"]
    assert arc["ly"] > box_bottom and m["h"] > arc["ly"]


def test_hovering_an_arc_lists_its_events_with_producer_and_reader_slices():
    data = build(three_chapters())
    (arc, _) = View(data, None).chapter_map()["arcs"]
    assert arc["lines"] == ["presale/opened: open-presale → show-plan", "presale/renamed: open-presale → show-plan"]
    page = render_page(data, None, lang="en")
    title = page.split('data-from="presale" data-to="plan"', 1)[1].split("</title>", 1)[0]
    assert "presale → plan: 2 events" in title and "presale/renamed: open-presale → show-plan" in title


def test_clicking_a_chapter_box_opens_its_timeline():
    page = render_page(build(three_chapters()), None, lang="en")
    chart = page.split('class="chapter-map"', 1)[1].split("</svg>", 1)[0]
    assert '<a href="#plan" class="chapter-box"' in chart


def test_a_model_with_one_chapter_shows_no_map():
    data = build(selection_model())
    assert View(data, None).chapter_map() is None
    page = render_page(data, None, lang="en")
    assert 'class="chapter-map"' not in page and '<div id="index"' in page
