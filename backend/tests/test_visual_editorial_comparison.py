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


def test_position_marks_match_reference_labels_and_not_internal_geometry():
    card = {"kind":"position", "reference":"共同基准", "observer":"观察者", "checks":[
        {"label":"甲", "position":"nearer", "shape":"horizontal", "evidence":"不显示的引文"},
        {"label":"乙", "position":"above", "shape":"vertical"}]}
    assert visible_marks(card) == {"共同基准", "观察者", "甲", "乙", "更靠近观察者", "在共同基准上方"}
    direct = decision(prose_actions=["read"], diagram_marks=["甲","乙"], encoding="position")
    assert derive_editorial(direct, card, BODY) == "text_clearer"
    rebuilt = decision(prose_actions=["read", "simulate"], diagram_marks=["甲","乙"], encoding="position")
    assert derive_editorial(rebuilt, card, BODY) == "diagram_clearer"


def test_reference_numbers_restore_real_text_and_reject_unknown_or_mixed_reference():
    from app.analysis.visual_editorial import review_mark_refs, review_prose_refs
    refs = review_prose_refs([BODY, "Another visible paragraph."])
    marks = review_mark_refs(CARD_VIEW)
    p = next(key for key,v in refs.items() if v == BODY)
    m = [next(key for key,v in marks.items() if v == x) for x in ("A", "B")]
    value = decision()
    value["comparison"].pop("prose_quotes")
    value["comparison"].pop("diagram_marks")
    value["comparison"].update(prose_refs=[p], diagram_refs=m)
    assert derive_editorial(value, CARD_VIEW, BODY, prose_refs=refs, mark_refs=marks) == "diagram_clearer"
    assert value["comparison"]["prose_quotes"] == [BODY] and value["comparison"]["diagram_marks"] == ["A", "B"]
    bad = decision(prose_refs=[p])
    with pytest.raises(ValueError, match="prose_refs_exclusive"):
        derive_editorial(bad, CARD_VIEW, BODY, prose_refs=refs)
    bad = decision(prose_quotes=None, prose_refs=["P999"])
    with pytest.raises(ValueError, match="prose_refs_invalid"):
        derive_editorial(bad, CARD_VIEW, BODY, prose_refs=refs)


@pytest.mark.parametrize("malformed", ["too_many_marks", "joined_quote", "unsupported_fact"])
def test_invalid_cobatched_figure_does_not_erase_other_complete_review(malformed):
    from .test_visual_editorial_gate import BRANCH
    class BatchReviewer(Reviewer):
        result = None
        async def generate(self, operation, payload, validate):
            a, b = [decision(diagram_marks=payload["rendering"][fid]["visible_marks"][:2]) for fid in ("F1", "F2")]
            b["id"] = "F2"
            p = next(k for k,v in payload["prose_refs"].items() if v == BODY)
            m = list(payload["rendering"]["F2"]["mark_refs"])[:2]
            b["comparison"].update(prose_quotes=None, prose_refs=[p], diagram_marks=None, diagram_refs=m)
            if malformed == "too_many_marks":
                a["comparison"]["diagram_marks"] *= 5
            elif malformed == "joined_quote":
                a["comparison"]["prose_quotes"] = [BODY + " Not in the actual note."]
            self.result = validate({"editorial":[a,b], "reviews":[{"id":"F1E1", "supported":malformed != "unsupported_fact"}]})
            return self.result
    model = BatchReviewer(None)
    assert asyncio.run(_review_reading_value([CARD, BRANCH], VisualJob({"chapter_id":"C"}, BODY, (SOURCE,)), model)) == [BRANCH]
    if malformed != "unsupported_fact":
        assert model.result["invalid_editorial"] and model.result["invalid_editorial"][0].startswith("F1:")
    assert next(d for d in model.result["editorial"] if d["id"] == "F2")["comparison"]["prose_quotes"] == [BODY]


@pytest.mark.parametrize("wrong_ids", [[], ["F1", "F2"], ["F1M1", "F2M1"], ["M1"]])
def test_mechanical_figures_explicitly_have_no_required_fact_ids(wrong_ids):
    from .test_visual_editorial_gate import STEPS, BARS, editorial
    class MechanicalReviewer(Reviewer):
        failure = None
        async def generate(self, operation, payload, validate):
            from .visual_review_fakes import observed_review
            assert payload["required_fact_ids"] == {"F1": [], "F2": []}
            try:
                self.result = validate(observed_review({"editorial":[editorial("F1", "text_clearer"), editorial("F2", "text_clearer")],
                                                       "reviews":[{"id":key,"supported":True} for key in wrong_ids]}, payload))
            except ValueError as exc:
                self.failure = str(exc)
                raise
            return self.result
    model = MechanicalReviewer(None)
    assert asyncio.run(_review_reading_value([STEPS, BARS], VisualJob({"chapter_id":"C"}, BODY, (SOURCE,)), model)) == []
    if wrong_ids:
        assert "visual_review_ids_must_match" in model.failure
    else:
        assert [d["verdict"] for d in model.result["editorial"]] == ["text_clearer", "text_clearer"]


def test_required_fact_ids_only_list_actual_per_item_fact_checks():
    from .test_visual_editorial_gate import STEPS, editorial
    from .visual_review_fakes import observed_review
    class MixedReviewer(Reviewer):
        async def generate(self, operation, payload, validate):
            assert payload["required_fact_ids"] == {"F1":["F1E1"], "F2":[]}
            return validate(observed_review({"editorial":[editorial("F1", "diagram_clearer"), editorial("F2", "diagram_clearer")],
                                             "reviews":[{"id":"F1E1", "supported":True}, {"id":"F1E1", "supported":True}]}, payload))
    assert asyncio.run(_review_reading_value([CARD, STEPS], VisualJob({"chapter_id":"C"}, BODY, (SOURCE,)), MixedReviewer(None))) == [STEPS]
