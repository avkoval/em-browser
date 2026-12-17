"""The chapter map beside the chapters table, the layout switch and the Graphviz graph (review 2026-12-14, chapter map
beside the table)."""

import io
import shutil
from contextlib import redirect_stderr
import unittest
from unittest import mock

import diagrams
import em_browser
import em_browser_ui
from em_browser_ui import View, chapter_graph_dot, render_chapter_graph, render_page
from test_large_chapters import build, producer, reader, thin_model, three_chapters


def page(slices, *, live=False, dot=True):
    with mock.patch.object(em_browser_ui, "graphviz_available", return_value=dot):
        return render_page(build(slices), None, lang="en", editable=live)


def side_map(slices):
    return View(build(slices), None).chapter_map()["side"]


def init(html):
    return html.split("data-init=", 1)[1].split('data-on:hashchange', 1)[0]


BACKWARD = [reader("show-presale", "plan/approved", chapter="presale"),
            producer("approve-plan", "plan/approved", chapter="plan")]


# --- show-chapter-map: beside the table (D1-D3) ----------------------------------------------------------------------

def test_without_graphviz_or_in_an_offline_page_generated_without_it_the_arcs_are_drawn_beside_the_chapters_table_by_default():
    for html in (page(three_chapters()), page(three_chapters(), live=True, dot=False)):
        assert "localStorage.getItem('em-chapter-layout') || 'side'" in init(html)
    m = side_map(three_chapters())
    assert [(a["from"], a["to"], a["events"], a["later"]) for a in m["arcs"]] == [
        ("presale", "plan", 2, True), ("documents", "plan", 1, True)]
    assert m["h"] == 3 * m["row"]                                    # one table row per chapter
    for a in m["arcs"]:                                              # both ends at the strip's right edge, in a row
        start, end = a["d"].split(" C")[0][1:], a["d"].rsplit(" ", 1)[1]
        assert start.split(",")[0] == end.split(",")[0] == str(m["w"] - 2)
    table = page(three_chapters()).split('<table class="chapters">', 1)[1].split("</table>", 1)[0]
    assert table.count('class="chapter-row"') == 3
    assert 'rowspan="3"' in table and 'class="side-map"' in table and "data-show=\"$_maplayout == 'side'\"" in table


def test_beside_the_table_an_arc_to_an_earlier_chapter_is_dashed_and_every_arc_points_at_the_reading_chapter():
    (arc,) = side_map(BACKWARD)["arcs"]
    assert (arc["from"], arc["to"], arc["later"]) == ("plan", "presale", False)
    html = page(BACKWARD)
    side = html.split('class="side-map"', 1)[1].split("</svg>", 1)[0]
    assert 'class="arc earlier thin" data-from="plan" data-to="presale"' in side
    assert 'marker-end="url(#map-arrow)"' in side                    # the path ends at the reader
    assert ".side-map .arc.earlier .vis { stroke-dasharray" in html


def test_beside_the_table_the_bow_of_an_arc_grows_slowly_with_distance_and_stops_at_a_limit():
    slices = [producer("start", "c1/started", chapter="c01")]
    slices += [producer(f"step{i}", f"c{i}/done", chapter=f"c{i:02}") for i in range(2, 19)]
    slices += [reader(f"read{i}", "c1/started", chapter=f"c{i:02}") for i in (2, 9, 18)]
    m = side_map(slices)
    bows = {a["to"]: a["bow"] for a in m["arcs"]}
    assert bows == {"c02": 60, "c09": 147, "c18": 180}
    assert m["w"] == 200                                             # fixed, whatever the number of chapters


def test_beside_the_table_hovering_a_chapter_row_shows_its_thin_arcs_and_clicking_its_name_opens_its_timeline():
    html = page(thin_model())
    side = html.split('class="side-map"', 1)[1].split("</svg>", 1)[0]
    thin = side.split('data-from="users" data-to="plan"', 1)[1].split(">", 1)[0]
    assert """data-show='["users", "plan"].includes($_maphover)'""" in thin
    row = html.split('<tr class="chapter-row"', 2)[2].split(">", 1)[0]                     # the users row
    assert """$_maphover = "users\"""" in row
    assert '<td><a href="#plan">plan</a></td>' in html


def test_beside_the_table_hovering_an_arc_lists_its_events_with_producer_and_reader_slices():
    side = page(three_chapters()).split('class="side-map"', 1)[1].split("</svg>", 1)[0]
    title = side.split('data-from="presale" data-to="plan"', 1)[1].split("</title>", 1)[0]
    assert "presale → plan: 2 events" in title and "presale/renamed: open-presale → show-plan" in title


# --- switch-chapter-map-layout (D4, D5) ------------------------------------------------------------------------------

def buttons(html):
    return html.split('class="map-layout', 1)[1].split("</div>", 1)[0]


def test_the_viewer_switches_the_chapter_map_between_beside_the_table_and_a_row_of_boxes():
    html = page(three_chapters())
    assert [label in buttons(html) for label in ("Beside the table", "Row of boxes", "Graph")] == [True] * 3
    assert "data-on:click=\"$_maplayout = 'row'" in buttons(html)
    assert """<div class="chapter-map" data-show="$_maplayout == 'row'">""" in html
    assert '<a href="#plan" class="chapter-box"' in html and '<table class="chapters">' in html


def test_a_layout_the_viewer_picked_is_remembered_in_this_browser_and_wins_over_the_default():
    html = page(three_chapters(), live=True)
    assert "localStorage.setItem('em-chapter-layout', 'row')" in buttons(html)
    assert "localStorage.getItem('em-chapter-layout') || 'graph'" in init(html)          # a stored pick comes first


def test_a_layout_only_shown_by_default_is_not_remembered_so_a_new_default_reaches_the_viewer():
    html = page(three_chapters(), live=True)
    assert html.count("localStorage.setItem('em-chapter-layout'") == 3                   # only in the three buttons
    assert "setItem('em-chapter-layout', $_maplayout)" not in html


def test_the_switch_works_in_the_offline_page_as_in_the_live_reviewer():
    html = page(three_chapters())
    assert "$_maplayout = 'row'" in buttons(html) and "@get" not in buttons(html)        # no server needed


def test_with_graphviz_installed_the_live_reviewer_opens_on_the_graph():
    assert "localStorage.getItem('em-chapter-layout') || 'graph'" in init(page(three_chapters(), live=True))


def test_the_graph_layout_is_drawn_by_graphviz_in_the_live_reviewer_only_when_the_viewer_opens_it():
    html = page(three_chapters(), live=True)
    body = html.split('id="chapter-graph-body"', 1)[1].split("</div>", 1)[0]
    assert "<svg" not in body                                        # nothing drawn with the page
    assert "$_maplayout == 'graph' && !el.dataset.asked" in body and "@get('/fragments/chapter-graph')" in body
    if shutil.which("dot"):
        data = build(three_chapters())
        with mock.patch.object(diagrams, "_run", wraps=diagrams._run) as run:
            import tempfile
            from pathlib import Path
            with tempfile.TemporaryDirectory() as root:
                first = render_chapter_graph(data, Path(root), "en")
                again = render_chapter_graph(data, Path(root), "en")
        assert "<svg" in first and first == again and run.call_count == 1           # cached by its source


def test_in_the_graph_producers_rank_above_their_readers_and_a_read_from_an_earlier_chapter_is_dashed():
    dot = chapter_graph_dot(build([producer("open-presale", "presale/opened", chapter="presale"),
                                   reader("show-presale", "plan/approved", chapter="presale"),
                                   producer("approve-plan", "plan/approved", chapter="plan"),
                                   reader("show-plan", "presale/opened", chapter="plan")]))
    forward = next(line for line in dot.splitlines() if line.strip().startswith('"presale" -> "plan"'))
    backward = next(line for line in dot.splitlines() if line.strip().startswith('"plan" -> "presale"'))
    assert "constraint=false" not in forward and "style=dashed" not in forward
    assert "style=dashed" in backward and "constraint=false" in backward
    assert 'URL="#presale"' in dot and 'URL="#plan"' in dot


# Review 2026-12-17 (graph in the offline page): drawn once, when the page is generated.

def offline(slices, *, dot=True):
    """An offline page as `em-browser model.yaml` generates it, with or without Graphviz; and what it printed."""
    data, err = build(slices), io.StringIO()
    with mock.patch.object(em_browser_ui, "graphviz_available", return_value=dot), redirect_stderr(err):
        data["chapterGraphSvg"] = em_browser.offline_chapter_graph(data, None, "en")
        html = render_page(data, None, lang="en", editable=False)
    return html, err.getvalue()


@unittest.skipUnless(shutil.which("dot"), "needs Graphviz")
def test_with_graphviz_installed_the_offline_page_carries_the_graph_drawn_when_it_was_generated():
    html, err = offline(three_chapters())
    graph = html.split('id="chapter-graph"', 1)[1].split("</details>", 1)[0]
    assert '<div id="chapter-graph-body"><svg' in graph and "@get" not in graph       # no server needed
    assert "digraph chapters" in graph                                                # the source, folded below
    assert "The graph is drawn by Graphviz in the live reviewer" not in graph and err == ""


@unittest.skipUnless(shutil.which("dot"), "needs Graphviz")
def test_an_offline_page_with_the_graph_drawn_opens_on_the_graph():
    html, _ = offline(three_chapters())
    assert "localStorage.getItem('em-chapter-layout') || 'graph'" in init(html)


def test_without_graphviz_at_generation_the_offline_page_shows_the_graph_source_and_says_the_live_reviewer_draws_it():
    html, err = offline(three_chapters(), dot=False)
    graph = html.split('id="chapter-graph"', 1)[1].split("</details>", 1)[0]
    assert "The graph is drawn by Graphviz in the live reviewer (em-browser review)" in graph
    assert "digraph chapters" in graph and "@get" not in graph and "<svg" not in graph
    assert "localStorage.getItem('em-chapter-layout') || 'side'" in init(html)
    assert err == "chapter graph: not drawn (Graphviz dot not found); the page shows its source\n"     # Q1


def test_without_graphviz_the_graph_layout_says_what_is_missing_and_shows_the_source():
    with mock.patch.object(diagrams, "renderer", return_value=None):
        html = render_chapter_graph(build(three_chapters()), None, "en")
    assert "Graphviz needs dot, not found here" in html and "digraph chapters" in html and "<svg" not in html



# Review 2026-12-17 (empty chapter map).

def test_when_no_chapter_reads_events_of_another_the_map_says_so():
    alone = [producer("open-presale", "presale/opened", chapter="presale"),
             producer("approve-plan", "plan/approved", chapter="plan")]
    html = page(alone)
    assert "No chapter reads events of another chapter, so the map has no links." in html
    assert 'class="meta chapter-map-empty"' in html and "data-show" not in html.split("chapter-map-empty", 1)[0][-60:]
    assert "No chapter reads events of another chapter" not in page(three_chapters())   # a map with links says nothing

if __name__ == "__main__":
    unittest.main()
