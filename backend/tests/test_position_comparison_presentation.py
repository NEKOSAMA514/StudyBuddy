"""Complementary ordinal position diagrams keep both prose claims visible."""
import asyncio
from copy import deepcopy

import pytest

from app.analysis.inline_visuals import checked_visuals
from app.analysis.position_presentation import position_comparison_source, POSITION_COMPARISON_QUESTION
from app.analysis.visual_material import VisualJob, visual_jobs
from app.analysis.visual_pass import _candidate_result, _review_reading_value
from .test_visual_editorial_gate import Reviewer


FIRST = "若样本很密集但整体偏离中心，说明结果集中但不一定准确；"
SECOND = "若样本集中在中心附近，则结果接近目标。"
SOURCE = FIRST + SECOND
BODY = "用一个示例说明：" + SOURCE + "这两个结论的前提仍需保留。"
FIGURE = {"kind":"position", "question":"两种分布各说明什么？", "anchor":"用一个示例说明：", "reference":"中心",
          "evidence_source":"note", "evidence":[FIRST, SECOND], "items":[
              {"label":"结果集中但不一定准确", "position":"away", "shape":"cluster", "evidence":FIRST},
              {"label":"结果接近目标", "position":"near", "shape":"cluster", "evidence":SECOND}]}


def test_existing_position_candidate_can_use_ordinal_marks_only_as_a_complement():
    assert position_comparison_source(FIGURE, BODY) == SOURCE
    candidates, invalid = _candidate_result([FIGURE], BODY, [])
    assert not invalid
    figure, = candidates
    assert figure == {**FIGURE, "anchor":SOURCE, "question":POSITION_COMPARISON_QUESTION,
                     "presentation":{"mode":"compare", "source":SOURCE}}
    assert checked_visuals([figure], BODY, []) == [figure]
    # A provider cannot insert a presentation decision itself.
    assert _candidate_result([figure], BODY, []) == ([], True)


@pytest.mark.parametrize("change", ["reversed", "different_entity", "extra_condition", "wrong_label", "separate", "duplicate"])
def test_nonmatching_conditions_cannot_use_numbered_labels(change):
    figur = deepcopy(FIGURE)
    body = BODY
    if change == "reversed":
        figur["items"].reverse()
    elif change == "different_entity":
        figur["items"][1]["evidence"] = SECOND.replace("样本", "另一样本")
        body = body.replace(SECOND, figur["items"][1]["evidence"])
    elif change == "extra_condition":
        figur["items"][0]["evidence"] = FIRST.replace("若样本", "若在例外条件下样本")
        body = body.replace(FIRST, figur["items"][0]["evidence"])
    elif change == "wrong_label":
        figur["items"][1]["label"] = "自行总结"
    elif change == "separate":
        body = body.replace(SOURCE, FIRST + "\n\n" + SECOND)
    elif change == "duplicate":
        body += "\n\n" + SOURCE
    assert position_comparison_source(figur, body) is None
    forged = {**figur, "anchor":SOURCE, "question":POSITION_COMPARISON_QUESTION, "presentation":{"mode":"compare", "source":SOURCE}}
    assert checked_visuals([forged], body, []) == []


@pytest.mark.parametrize("actions,facts,shown", [(["read", "align"],True,True), (["read"],True,False),
                                                (["read", "align"],False,False)])
def test_ordinal_mode_still_needs_useful_appendix_review_and_keeps_original_prose(actions, facts, shown):
    fig, = _candidate_result([FIGURE], BODY, [])[0]
    class Editor(Reviewer):
        async def generate(self, operation, payload, validate):
            assert "replacement_candidates" not in payload
            card, = payload["figures"]
            assert card["question"] == POSITION_COMPARISON_QUESTION and card["presentation"]["mode"] == "compare"
            assert [r["label"] for r in card["checks"]] == [i["label"] for i in FIGURE["items"]]
            rendering = payload["rendering"]["F1"]
            assert set(rendering["mark_refs"].values()) == {"中心", "第一种", "第二种"}
            assert [p["printed_item_label"] for p in rendering["painted_primitives"]] == ["第一种", "第二种"]
            assert SOURCE in payload["reader_prose"]
            marks = [k for k,v in rendering["mark_refs"].items() if v in {"第一种","第二种"}]
            comparison = {"prose_quotes":[FIRST,SECOND], "prose_actions":actions, "prose_task":"Compare the two distributions.",
                          "diagram_actions":["read"], "diagram_refs":marks, "encoding":"position", "diagram_task":"Read the relative cluster locations.",
                          "complete":True, "misleading":False, "extra_effort":False}
            return validate({"editorial":[{"id":"F1", "plain_answer":"第一种偏离，第二种接近共同中心。", "comparison":comparison}],
                             "reviews":[{"id":key, "supported":facts} for key in payload["required_fact_ids"]["F1"]]})
    job = VisualJob({"chapter_id":"C1", "markdown":BODY}, BODY, ())
    result = asyncio.run(_review_reading_value([fig], job, Editor(None)))
    assert result == ([fig] if shown else [])
    note = {"complete":True, "chapters":[{"chapter_id":"C1", "markdown":BODY}]}
    batch = visual_jobs(note, [], "document")
    batch.apply(batch.jobs[0], result)
    saved = batch.finish()
    assert saved["chapters"][0]["markdown"] == BODY and note["chapters"][0]["markdown"] == BODY
