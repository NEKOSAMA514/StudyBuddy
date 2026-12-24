"""Literal structural verification of shared process/trend trajectory figures."""
from copy import deepcopy

import pytest

from app.analysis.inline_visuals import checked_visuals

ANCHOR = "The account covers the pivotal moments of her experience."
SOURCES = [
    "At first she felt isolated.",
    "Friendship brought a sense of belonging.",
    "After the betrayal she felt abandoned.",
    "She hoped to find a new community.",
]
POINTS = [
    {"phase": "Beginning", "label": "isolated", "move": "start",
     "status": "observed", "evidence": SOURCES[0]},
    {"phase": "Friendship", "label": "sense of belonging", "move": "up",
     "status": "observed", "evidence": SOURCES[1]},
    {"phase": "Betrayal", "label": "abandoned", "move": "down",
     "status": "observed", "evidence": SOURCES[2]},
    {"phase": "Aspiration", "label": "find a new community", "move": "up",
     "status": "goal", "evidence": SOURCES[3]},
]


def trajectory(*, mode="trend", source="material", fragmented=True, goal=True):
    points = deepcopy(POINTS if goal else POINTS[:-1])
    if mode == "process":
        for p in points[1:]:
            p["move"] = "flat"
    excerpts = SOURCES[:len(points)]
    return {"kind": "trajectory", "mode": mode,
            "question": "How does her experience develop?",
            "axis": "Sense of belonging" if mode == "trend" else "Journey",
            "anchor": ANCHOR, "points": points,
            "evidence": excerpts if fragmented else " ".join(excerpts),
            **({"evidence_source": source} if source != "material" else {})}


@pytest.mark.parametrize("mode", ["process", "trend"])
@pytest.mark.parametrize("source", ["material", "note"])
@pytest.mark.parametrize("fragmented", [True, False])
@pytest.mark.parametrize("goal", [True, False])
def test_process_and_trend_persist_from_verbatim_material_or_note(mode, source, fragmented, goal):
    figure = trajectory(mode=mode, source=source, fragmented=fragmented, goal=goal)
    evidence = SOURCES if fragmented else [" ".join(SOURCES)]
    note = ANCHOR + "\n\n" + "\n\n".join(evidence) if source == "note" else ANCHOR
    assert checked_visuals([figure], note, evidence if source == "material" else []) == [figure]


@pytest.mark.parametrize("mode", ["process", "trend"])
@pytest.mark.parametrize("move", ["up", "down"])
def test_minimum_two_points_process_or_observed_one_direction_trend(mode, move):
    figure = trajectory(mode=mode, goal=False)
    figure["points"] = figure["points"][:2]
    figure["evidence"] = SOURCES[:2]
    figure["points"][1]["move"] = "flat" if mode == "process" else move
    assert checked_visuals([figure], ANCHOR, SOURCES) == [figure]


@pytest.mark.parametrize("move", ["up", "down"])
def test_trend_may_continuously_move_in_the_same_direction(move):
    figure = trajectory(goal=False)
    for p in figure["points"][1:]:
        p["move"] = move
    assert checked_visuals([figure], ANCHOR, SOURCES) == [figure]


@pytest.mark.parametrize("modify", [
    lambda x: x.pop("mode"),
    lambda x: x.update(mode="quantitative"),
    lambda x: x["points"][0].update(move="flat"),
    lambda x: x["points"][0].update(status="goal"),
    lambda x: x["points"][1].update(move="start"),
    lambda x: (x["points"][1].update(move="flat"), x["points"][2].update(move="flat")),
    lambda x: x["points"][2].update(status="goal"),
    lambda x: x["points"][1].update(status="forecast"),
    lambda x: x["points"][2].update(label=x["points"][1]["label"], evidence=x["points"][1]["evidence"]),
    lambda x: x["points"][1].update(label="belonged"),
    lambda x: x["points"][1].update(label="long"),
    lambda x: x["points"][1].update(evidence="Friendship brought a sense of belonging!"),
    lambda x: x["points"][1].update(evidence="isolated. Friendship"),
    lambda x: x["points"][1].update(value=10),
    lambda x: x["points"].extend(deepcopy(POINTS)),
])
def test_invalid_structure_or_nonverbatim_point_is_dropped(modify):
    figure = trajectory()
    modify(figure)
    assert checked_visuals([figure], ANCHOR, SOURCES) == []


def test_process_does_not_claim_height_change():
    figure = trajectory(mode="process")
    figure["points"][1]["move"] = "up"
    assert checked_visuals([figure], ANCHOR, SOURCES) == []


def test_goal_cannot_turn_flat_observations_into_a_trend():
    figure = trajectory()
    for p in figure["points"][1:-1]:
        p["move"] = "flat"
    assert figure["points"][-1]["move"] == "up"
    assert not checked_visuals([figure], ANCHOR, SOURCES)


def test_points_cannot_borrow_other_sources_or_splice_excerpts():
    figure = trajectory()
    figure["evidence"] = SOURCES[:2] + [SOURCES[-1]]
    assert not checked_visuals([figure], ANCHOR, SOURCES)
    figure = trajectory()
    figure["points"][1]["evidence"] = SOURCES[0] + " " + SOURCES[1]
    assert not checked_visuals([figure], ANCHOR, SOURCES)


def test_flat_observation_between_turns_is_preserved():
    figure = trajectory()
    quote = "For a while she felt secure."
    figure["points"].insert(2, {"phase": "Stability", "label": "felt secure",
                                 "move": "flat", "status": "observed", "evidence": quote})
    figure["evidence"].insert(2, quote)
    assert checked_visuals([figure], ANCHOR, SOURCES + [quote]) == [figure]


@pytest.mark.parametrize("mode", ["process", "trend"])
def test_adjacent_events_can_share_phase_and_independent_events_can_repeat_label(mode):
    figure = trajectory(mode=mode)
    figure["points"][2]["phase"] = figure["points"][1]["phase"]
    quote = "Later the loss of her home left her isolated again."
    figure["points"][2].update(label="isolated", evidence=quote)
    figure["evidence"][2] = quote
    assert checked_visuals([figure], ANCHOR, SOURCES + [quote]) == [figure]
