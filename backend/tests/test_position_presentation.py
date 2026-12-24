"""Lossless original-place alternatives are distinct from useful appendices."""
import asyncio
from copy import deepcopy

import pytest

from app.analysis.inline_visuals import checked_visuals
from app.analysis.position_presentation import replacement_source
from app.analysis.visual_material import VisualJob
from app.analysis.visual_pass import _candidate_result, _review_reading_value
from .test_visual_editorial_gate import Reviewer


FIRST = "甲像更靠近观察者，并横向拉长；"
SECOND = "乙像在基准点正上方，并竖向拉长。"
SOURCE = FIRST + SECOND
PREFIX = "**前文说明**：另一个具体关系。"
SUFFIX = "后续条件、公式与原理仍留在正文。"
BODY = PREFIX + SOURCE + SUFFIX
FIGURE = {"kind":"position", "question":"两者的相对位置和形状？", "anchor":PREFIX,
          "reference":"基准点", "observer":"观察者", "evidence_source":"note", "evidence":[FIRST, SECOND],
          "items":[{"label":"甲像", "position":"nearer", "shape":"horizontal", "evidence":FIRST},
                   {"label":"乙像", "position":"above", "shape":"vertical", "evidence":SECOND}]}


def test_only_complete_contiguous_plain_sentence_is_a_replacement_candidate():
    assert replacement_source(FIGURE, BODY) == SOURCE
    figure = {**FIGURE, "anchor":SOURCE, "presentation":{"mode":"replace", "source":SOURCE}}
    assert checked_visuals([figure], BODY, []) == [figure]
    assert _candidate_result([figure], BODY, []) == ([], True)  # not model-generatable metadata
    assert checked_visuals([{**figure, "presentation":{"mode":"replace", "source":PREFIX}}], BODY, []) == []


@pytest.mark.parametrize("body", ["说明：" + SOURCE, SOURCE + "\n\n" + SOURCE, FIRST + "\n\n" + SECOND,
   "- " + SOURCE, "> " + SOURCE, "**" + SOURCE + "**", "# " + SOURCE, "```\n" + SOURCE + "\n```",
   "前句，" + SOURCE, SOURCE.replace("竖向拉长", "通常竖向拉长")])
def test_invalid_or_non_independent_ranges_do_not_hide_text(body):
    assert replacement_source(FIGURE, body) is None


def test_extra_claims_and_unsupported_shapes_are_never_folded():
    for changed in (FIRST.replace("并横向", "并通常横向"), FIRST.replace("更靠近", "在实验条件下更靠近"),
                    FIRST.replace("横向拉长；", "横向拉长且变暗；")):
        figure = deepcopy(FIGURE)
        figure["items"][0]["evidence"] = changed
        assert replacement_source(figure, PREFIX + changed + SECOND + SUFFIX) is None
    figure = deepcopy(FIGURE)
    figure["items"][0]["shape"] = "cluster"
    assert replacement_source(figure, BODY) is None


class PositionEditor(Reviewer):
    def __init__(self, comparison=None, supported=True):
        super().__init__(None)
        self.override, self.supported = comparison or {}, supported

    async def generate(self, operation, payload, validate):
        assert payload["replacement_candidates"] == {"F1": SOURCE}
        marks = payload["rendering"]["F1"]["mark_refs"]
        assert set(marks.values()) == {"基准点", "观察者", "甲像", "乙像"}
        assert payload["rendering"]["F1"]["painted_primitives"] == [
            {"printed_item_label":"甲像", "placement":"观察者箭头较近侧", "shape":"水平线段"},
            {"printed_item_label":"乙像", "placement":"共同标点上方", "shape":"竖直线段"}]
        comparison = {"prose_quotes":[FIRST, SECOND], "prose_actions":["read"],
                      "prose_task":"Directly read two claims.", "diagram_actions":["read"],
                      "diagram_refs":[next(k for k,v in marks.items() if v==label) for label in ("甲像", "乙像")],
                      "encoding":"position", "diagram_task":"Read parallel position and shape marks.",
                      "complete":True, "misleading":False, "extra_effort":False, "replacement_covers":True,
                      **self.override}
        return validate({"editorial":[{"id":"F1", "plain_answer":"两者位置与形态各不相同。", "comparison":comparison}],
                         "reviews":[{"id":key, "supported":self.supported} for key in payload["required_fact_ids"]["F1"]]})


def review(editor):
    job = VisualJob({"chapter_id":"C1", "markdown":BODY}, BODY, ())
    original = deepcopy(job.chapter)
    result = asyncio.run(_review_reading_value([FIGURE], job, editor))
    assert job.chapter == original and job.markdown == BODY
    return result


def test_equal_reading_only_persists_as_explicit_confirmed_original_place_alternative():
    rendered, = review(PositionEditor())
    assert rendered == {**FIGURE, "anchor":SOURCE, "presentation":{"mode":"replace", "source":SOURCE}}
    assert checked_visuals([rendered], BODY, []) == [rendered]
    assert checked_visuals([rendered], BODY.replace(SOURCE, SOURCE+SOURCE), []) == []


def test_saved_original_markdown_and_txt_md_exports_are_byte_identical():
    from app.analysis.visual_material import visual_jobs
    from app.videos.notes import notes_markdown, notes_text
    note = {"title":"Fixture", "complete":True, "note_style":"detailed", "overview_paragraphs":[],
            "tags":[], "source_issues":[], "chapters":[{"chapter_id":"C1", "title":"Position", "markdown":BODY}]}
    original = deepcopy(note)
    batch = visual_jobs(note, [], "document")
    batch.apply(batch.jobs[0], review(PositionEditor()))
    saved = batch.finish()
    assert saved["chapters"][0]["visuals"][0]["presentation"]["source"] == SOURCE
    assert saved["chapters"][0]["markdown"] == BODY and note == original
    for export in (notes_markdown, notes_text):
        assert export("Fixture.mp4", 1, saved) == export("Fixture.mp4", 1, original)
        assert SOURCE in export("Fixture.mp4", 1, saved)


@pytest.mark.parametrize("override", [{"replacement_covers":None}, {"replacement_covers":False},
    {"extra_effort":True}, {"misleading":True}, {"complete":False}, {"diagram_actions":["read","align"]},
    {"encoding":"text_only"}, {"prose_quotes":[FIRST, SUFFIX]},
    {"diagram_refs":None, "diagram_marks":["甲像", "观察者"]}])
def test_equal_or_inferior_diagram_without_all_independent_approval_is_omitted(override):
    assert review(PositionEditor(override)) == []


def test_fact_failure_blocks_replacement_and_useful_append_remains_distinct():
    assert review(PositionEditor(supported=False)) == []
    assert review(PositionEditor({"prose_actions":["read","simulate"]})) == [FIGURE]
