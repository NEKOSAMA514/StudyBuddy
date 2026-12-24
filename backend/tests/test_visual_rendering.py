"""Review receives UI semantics, not an invented verdict or reachability claim."""
import asyncio

from app.analysis.visual_material import VisualJob
from app.analysis.visual_pass import _review_reading_value
from app.analysis.visual_rendering import reader_rendering
from .test_visual_editorial_gate import Reviewer, editorial


def _op(source, ref, mode):
    return {"source": source, "ref": ref, "mode": mode, "label": "assignment"}


def test_synchronized_tracks_expose_first_difference_loops_and_detached_nodes():
    figure = {"kind": "steps", "nodes": ["Head", "New", "Tail"], "initial": [2, None, None],
              "tracks": [{"label": "One", "operations": [_op(1, 0, "copy"), _op(0, 1, "point")]},
                         {"label": "Two", "operations": [_op(0, 1, "point"), _op(1, 0, "copy")]}]}
    ui = reader_rendering(figure)
    assert ui["initial_view_step"] == 1
    assert ui["frames"][0]["different_pointers"] == []
    assert ui["frames"][1]["different_pointers"] == ["Head", "New"]
    good, bad = ui["frames"][2]["panels"]
    assert good["arrows"] == {"Head": "New", "New": "Tail"}
    assert bad["arrows"] == {"Head": "New", "New": "New"}
    assert bad["self_loops"] == ["New"] and bad["no_connections"] == ["Tail"]
    assert good["no_connections"] == [] and bad["active_source"] == "New"
    assert ui["frames"][2]["different_pointers"] == ["New"]


def test_single_track_has_no_automatic_review_approval():
    body = "The pointer moves from one object to another."
    figure = {"kind": "steps", "question": "Where does it point?", "anchor": body, "evidence": body,
              "nodes": ["Pointer", "Object"], "initial": [None, None],
              "tracks": [{"label": "Only", "operations": [_op(0, 1, "point")]}]}
    model = Reviewer({"reviews": [], "editorial": [editorial("F1", "text_clearer")]})
    assert asyncio.run(_review_reading_value([figure], VisualJob({"chapter_id": "C"}, body, (body,)), model)) == []
    payload, = model.calls
    view = payload["rendering"]["F1"]
    assert view["initial_view_step"] == 0
    assert all(not f["different_pointers"] for f in view["frames"])
    assert view["frames"][1]["panels"][0]["arrows"] == {"Pointer": "Object"}
    from app.analysis.visual_pass import interpretation_review_messages
    prompt = interpretation_review_messages(payload)[0]["content"]
    assert "不是材料证据，也不是推荐保留图的理由" in prompt
    assert "单轨简单文字已经清楚，仍可拒绝" in prompt


def test_compare_reciprocal_and_self_loop_layouts_use_exact_endpoints():
    def ui(a,b):
        return reader_rendering({"kind":"compare", "cases":[{"label":"One", "subject":a[0], "target":a[1]},
                                                             {"label":"Two", "subject":b[0], "target":b[1]}]})
    assert ui(("A", "B"), ("B", "A"))["opposite_arrow_alignment"]
    result = ui(("A", "A"), ("B", "B"))
    assert not result["opposite_arrow_alignment"] and result["self_loop_cases"] == ["One", "Two"]
    assert not ui(("Long A", "B"), ("B", "A"))["opposite_arrow_alignment"]


def test_scene_missing_state_not_marked_as_change_and_bars_share_zero():
    scene = {"kind":"scene", "entities":["X", "Y"], "frames":[{"states":[None,"open"]}, {"states":["known","closed"]}]}
    assert reader_rendering(scene)["changed_entities"] == [["Y"]]
    assert reader_rendering({"kind":"bars", "series":[{"value":2}, {"value":5}]})["scale"] == [0,5]
    assert reader_rendering({"kind":"bars", "series":[{"value":-2}, {"value":-5}]})["scale"] == [-5,0]
