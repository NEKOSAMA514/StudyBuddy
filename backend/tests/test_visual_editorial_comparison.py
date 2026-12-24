"""Reader-action gate: same rules for every shape, no verdict-only approval."""
import asyncio
from copy import deepcopy

import pytest

from app.analysis.visual_editorial import derive_editorial, visible_marks
from app.analysis.visual_pass import _review_reading_value
from app.analysis.visual_material import VisualJob
from .test_visual_editorial_gate import CARD, Reviewer, BODY, SOURCE


CARD_VIEW = {"kind":"compare", "cases":[{"label":"First", "subject":"A", "target":"B", "relation":"goes"},
                                        {"label":"Second", "subject":"B", "target":"A", "relation":"goes"}], "anchor": BODY}


def decision(**changes):
    return {"id":"F1", "plain_answer":"A concrete answer.", "comparison":{
        "prose_actions":["read", "align"], "prose_quotes":[BODY], "prose_task":"Align two routes in prose.",
        "diagram_actions":["read"], "diagram_marks":["A", "B"], "encoding":"connection",
        "diagram_task":"Aligned routes show opposite destinations.", "complete":True,
        "extra_effort":False, "misleading":False, **changes}}


@pytest.mark.parametrize("changes,expected", [
    ({}, "diagram_clearer"),
    ({"prose_actions":["read"]}, "text_clearer"),
    ({"diagram_actions":["read", "align"]}, "text_clearer"),
    ({"diagram_actions":["read", "calculate"]}, "text_clearer"),
    ({"diagram_actions":["read", "select_view"]}, "diagram_clearer"),
    ({"encoding":"text_only"}, "text_clearer"),
    ({"extra_effort":True}, "text_clearer"),
    ({"complete":False}, "unclear"),
    ({"misleading":True}, "unclear"),
    ({"prose_actions":["unknown"]}, "unclear"),
    ({"diagram_marks":["A"]}, "text_clearer"),
])
def test_action_comparison_derives_reading_value(changes, expected):
    assert derive_editorial(decision(**changes), CARD_VIEW, BODY) == expected


@pytest.mark.parametrize("changes,error", [
    ({"prose_quotes":["Not visible in this note."]}, "prose_quotes_invalid"),
    ({"diagram_marks":["A", "Unrendered"]}, "diagram_marks_invalid"),
    ({"prose_actions":["align", "align"]}, "reading_actions_duplicate"),
])
def test_missing_or_unverifiable_comparison_refuses_approval(changes,error):
    with pytest.raises(ValueError, match=error):
        derive_editorial(decision(**changes), CARD_VIEW, BODY)


def test_legacy_verdict_only_and_conflicting_decisions_are_not_live_approval():
    with pytest.raises(ValueError, match="comparison_required"):
        derive_editorial({"verdict":"diagram_clearer"}, CARD_VIEW, BODY)
    value = {**decision(), "verdict":"text_clearer"}
    with pytest.raises(ValueError, match="editorial_conflict"):
        derive_editorial(value, CARD_VIEW, BODY)


def test_even_real_reader_savings_cannot_override_unsupported_relation():
    class RawReviewer(Reviewer):
        async def generate(self, operation, payload, validate):
            marks = payload["rendering"]["F1"]["visible_marks"]
            return validate({"editorial":[decision(diagram_marks=marks[:2])],
                             "reviews":[{"id":"F1E1", "supported":False}]})
    assert asyncio.run(_review_reading_value([CARD], VisualJob({"chapter_id":"C"}, BODY, (SOURCE,)), RawReviewer(None))) == []


def test_matrix_displayed_dimension_labels_include_composed_size_not_hidden_evidence():
    matrix = {"kind":"matrix", "input":"Array", "rows":35, "columns":4,
              "checks":[{"evidence":["hidden"]}, {"label":"Reduce", "mode":"collapse_columns"}]}
    marks = visible_marks(matrix)
    assert {"35 × 4", "35×4", "35 项", "每行一个结果", "Reduce"} <= marks
    assert "hidden" not in marks and "collapse_columns" not in marks
