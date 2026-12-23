"""Grounding, state replay and fail-open note behavior."""
import json
from copy import deepcopy
from pathlib import Path

import pytest
from app.analysis.inline_visuals import checked_visuals


def example(index=1):
    value = json.loads((Path(__file__).parent / "fixtures/inline-visual-note.json").read_text("utf-8"))
    return value["visuals"][index], value["markdown"]


def test_fixture_matches_each_original_source_and_body():
    a, md = example(0)
    b, _ = example()
    assert checked_visuals([a, b], md, [a["evidence"], b["evidence"]]) == [a, b]


@pytest.mark.parametrize("edit", [
    lambda v: v.update(anchor="完全不在正文中的解释"),
    lambda v: v.update(evidence="这不是材料给出的证据"),
    lambda v: v.update(kind="html"),
    lambda v: v.update(script="irrelevant"),
    lambda v: v.update(initial=[1]),
    lambda v: v.update(nodes=["p", "p", "r"]),
    lambda v: v.update(initial=[3, None, None]),
    lambda v: v["tracks"][0]["operations"][0].update(source=True),
    lambda v: v["tracks"][0]["operations"][0].update(ref=3),
    lambda v: v["tracks"][0]["operations"][0].update(mode="eval"),
    lambda v: v["tracks"][0]["operations"].pop(),
    lambda v: v.update(tracks=[v["tracks"][0], dict(v["tracks"][0], label="同义标签")]),
    lambda v: v.update(tracks=[{"label":"单轨","operations":[{"source":0,"ref":2,"mode":"point","label":"无变化"}]}]),
])
def test_missing_support_or_invalid_state_is_discarded_without_losing_good_sibling(edit):
    a, md = example(0)
    b, _ = example()
    sources = [a["evidence"], b["evidence"]]
    edit(b)
    assert checked_visuals([b, a], md, sources) == [a]


def test_duplicate_anchors_are_ambiguous_and_repeated_diagrams_are_not_needed():
    a, md = example(0)
    assert checked_visuals([a], md + "\n" + a["anchor"], [a["evidence"]]) == []
    assert checked_visuals([a, deepcopy(a)], md, [a["evidence"]]) == [a]


def test_unrelated_comparison_and_a_plain_note_do_not_depend_on_teaching_examples():
    source = "相同审批申请在课堂内交给班主任，在社团内交给负责人。"
    visual = {"kind":"compare", "question":"同一份表交给谁？", "anchor":"审批去向取决于申请场合。", "evidence":source,
              "cases":[{"label":"课堂","subject":"申请表","target":"班主任","relation":"提交审批"},
                       {"label":"社团","subject":"申请表","target":"负责人","relation":"提交审批"}]}
    assert checked_visuals([visual], visual["anchor"], [source]) == [visual]
    for omitted in [None, [], {}, "none", [None]]:
        assert checked_visuals(omitted, "今天讨论了几个不同主题。", [source]) == []
