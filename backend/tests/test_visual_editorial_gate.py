"""Generation-only editor decisions; original evidence approval does not imply utility."""
import asyncio
from types import SimpleNamespace

import pytest

from app.analysis.visual_pass import _review_reading_value
from app.analysis.visual_material import VisualJob
from .visual_review_fakes import observed_review


SOURCE = "The lab technician supplies the sterile container and the receptionist completes the cover sheet."
BODY = "The technician supplies the container; the receptionist fills out the cover sheet."
EDGE = {"source": "Technician", "label": "supplies", "target": "Container", "evidence": SOURCE}
CARD = {"kind": "interpretation", "question": "Who supplies what?", "anchor": BODY,
        "nodes": ["Technician", "Container"], "edges": [EDGE]}
JOB = VisualJob({"chapter_id": "C1"}, BODY, (SOURCE,))
BRANCH = {"kind": "graph", "question": "Which routes remain open?", "anchor": BODY,
          "evidence": SOURCE, "nodes": ["Hub", "Detour", "Exit"], "edges": [
              {"source": "Hub", "label": "bypass", "target": "Detour", "evidence": SOURCE},
              {"source": "Detour", "label": "rejoins", "target": "Exit", "evidence": SOURCE}]}


def editorial(fid, verdict):
    return {"id": fid, "verdict": verdict, "plain_answer": "A short, independent answer in prose."}


class Reviewer:
    settings = SimpleNamespace(llm_input_text_limit=8000)

    def __init__(self, result):
        self.result, self.calls = result, []

    def input_characters(self, _, payload):
        return 400

    async def generate(self, operation, payload, validate):
        assert operation == "visuals_verify"
        self.calls.append(payload)
        return validate(observed_review(self.result, payload))


@pytest.mark.parametrize("verdict", ["text_clearer", "unclear"])
@pytest.mark.parametrize("factual", [False, True])
def test_rejects_redundant_or_unreadable_whole_card_regardless_of_edge_support(verdict, factual):
    model = Reviewer({"reviews": [{"id": "F1E1", "supported": factual}],
                      "editorial": [editorial("F1", verdict)]})
    rejected = []
    assert asyncio.run(_review_reading_value([CARD], JOB, model, rejected)) == []
    assert rejected == []   # normal omission is not a request to redraw
    review, = model.calls
    assert review["reader_prose"] == BODY and review["contexts"] == {"C1": SOURCE}
    assert "plain_answer" not in CARD


def test_different_decisions_in_one_request_stay_attached_to_the_right_figure():
    model = Reviewer({"reviews": [{"id": "F1E1", "supported": True}],
                      "editorial": [editorial("F2", "diagram_clearer"), editorial("F1", "text_clearer")]})
    assert asyncio.run(_review_reading_value([CARD, BRANCH], JOB, model)) == [BRANCH]
    draft = model.calls[0]["figures"][1]
    assert draft["edges"] == [{k: e[k] for k in ("source", "label", "target")} for e in BRANCH["edges"]]


@pytest.mark.parametrize("decisions", [[], [editorial("F9", "diagram_clearer")],
    [editorial("F1", "diagram_clearer"), editorial("F1", "text_clearer")],
    [{"id": "F1", "verdict": "diagram_clearer", "plain_answer": "   "}]])
def test_missing_duplicate_or_mismatched_editorial_ruling_is_not_approval(decisions):
    model = Reviewer({"reviews": [{"id": "F1E1", "supported": True}], "editorial": decisions})
    assert asyncio.run(_review_reading_value([CARD], JOB, model)) == []


def test_ordinary_division_of_labour_cannot_bypass_omission_as_side_by_side_cards():
    figure = {"kind": "compare", "question": "How are these duties shared?", "anchor": BODY,
              "cases": [{"label": "Lab", "subject": "Technician", "relation": "supplies", "target": "Container"},
                        {"label": "Desk", "subject": "Receptionist", "relation": "fills", "target": "Sheet"}]}
    model = Reviewer({"reviews": [], "editorial": [editorial("F1", "text_clearer")]})
    assert asyncio.run(_review_reading_value([figure], JOB, model)) == []
    assert model.calls[0]["figures"][0]["cases"] == figure["cases"]


@pytest.mark.parametrize("targets", [("A", "B"), ("B", "A")])
@pytest.mark.parametrize("verdict", ["diagram_clearer", "text_clearer", None])
def test_self_and_reversed_routes_have_to_prove_their_visual_value(targets, verdict):
    figure = {"kind": "compare", "question": "Where does the same request go?", "anchor": BODY,
              "cases": [{"label": label, "subject": label, "relation": "goes to", "target": target}
                        for label, target in zip(("A", "B"), targets)]}
    model = Reviewer(None if verdict is None else {
        "reviews": [], "editorial": [editorial("F1", verdict)]})
    expected = [figure] if verdict == "diagram_clearer" else []
    assert asyncio.run(_review_reading_value([figure], JOB, model)) == expected
    payload, = model.calls
    assert payload["figures"] == [{"id": "F1", "kind": "compare",
                                   "question": figure["question"], "anchor": BODY,
                                   "cases": figure["cases"]}]
    assert payload["contexts"] == {}


STEPS = {"kind": "steps", "question": "Which links are reassigned?", "anchor": BODY,
         "evidence": SOURCE, "nodes": ["A", "B", "N"], "initial": [1, None, None],
         "tracks": [{"label": "Insert", "operations": [
             {"source": 2, "ref": 0, "mode": "copy", "label": "N.next = A.next"},
             {"source": 0, "ref": 2, "mode": "point", "label": "A.next = N"}]}]}
SCENE = {"kind": "scene", "question": "When does the pump change state?", "anchor": BODY,
         "evidence": SOURCE, "entities": ["pump", "valve"], "frames": [
             {"label": "Initially", "states": ["closed", "open"], "evidence": SOURCE},
             {"label": "Later", "states": ["open", None], "evidence": SOURCE}]}
BARS = {"kind": "bars", "question": "What is the difference?", "anchor": BODY,
        "evidence": SOURCE, "unit": "ms",
        "series": [{"label": "A", "value": 0}, {"label": "B", "value": 12.5}]}


@pytest.mark.parametrize("figure,fields", [
    (STEPS, {**{k: STEPS[k] for k in ("nodes", "initial", "tracks")},
             "end_states": [{"A": "N", "N": "B"}]}),
    (SCENE, {"entities": SCENE["entities"], "frames": [
        {k: frame[k] for k in ("label", "states")} for frame in SCENE["frames"]]}),
    (BARS, {k: BARS[k] for k in ("unit", "series")}),
])
@pytest.mark.parametrize("verdict", ["diagram_clearer", "text_clearer"])
def test_mechanical_renderers_require_review_of_only_reader_visible_data(figure, fields, verdict):
    model = Reviewer({"reviews": [], "editorial": [editorial("F1", verdict)]})
    expected = [figure] if verdict == "diagram_clearer" else []
    assert asyncio.run(_review_reading_value([figure], JOB, model)) == expected
    payload, = model.calls
    assert payload["figures"] == [{"id": "F1", "kind": figure["kind"],
                                   "question": figure["question"], "anchor": BODY, **fields}]
    assert payload["contexts"] == {}  # no raw source or generation-only fields


@pytest.mark.parametrize("winner,loser", [(STEPS, BARS), (BARS, SCENE), (SCENE, STEPS)])
def test_mixed_mechanical_figures_receive_independent_decisions_in_one_batch(winner, loser):
    model = Reviewer({"reviews": [], "editorial": [
        editorial("F2", "text_clearer"), editorial("F1", "diagram_clearer")]})
    assert asyncio.run(_review_reading_value([winner, loser], JOB, model)) == [winner]
    payload, = model.calls
    assert [f["kind"] for f in payload["figures"]] == [winner["kind"], loser["kind"]]
    incomplete = Reviewer({"reviews": [], "editorial": [editorial("F1", "diagram_clearer")]})
    assert asyncio.run(_review_reading_value([winner, loser], JOB, incomplete)) == [winner]


def test_steps_and_interpretation_both_receive_review_but_only_interpretation_needs_edge_verdicts():
    model = Reviewer({"reviews": [{"id": "F2E1", "supported": True}],
                      "editorial": [editorial("F1", "text_clearer"), editorial("F2", "diagram_clearer")]})
    assert asyncio.run(_review_reading_value([STEPS, CARD], JOB, model)) == [CARD]
    payload, = model.calls
    assert payload["figures"][0]["tracks"] == STEPS["tracks"]
    assert payload["figures"][1]["edges"][0]["id"] == "F2E1"
    assert payload["contexts"] == {"C1": SOURCE}
