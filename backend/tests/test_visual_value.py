"""Generation-only value selection; persisted legacy figures remain readable."""
import pytest

from app.analysis.inline_visuals import checked_visuals
from app.analysis.visual_pass import _candidate_result, _checked_candidates, visual_messages

TABLE = """| Item | Entropy/J |
| --- | --- |
| MgCO3 | 65.7 |
| MgO | 27 |
| CO2 | 213.6 |"""
BARS = {"kind": "bars", "question": "Which values are larger?",
        "anchor": "| Item | Entropy/J |", "evidence": TABLE, "unit": "J",
        "series": [{"label": "MgCO3", "value": 65.7}, {"label": "MgO", "value": 27},
                   {"label": "CO2", "value": 213.6}]}
CLAIM = "CO2 has 186.6 J more than MgO; this is the largest separation."
FOCUS = {"relation": "difference", "labels": ["CO2", "MgO"], "value": 186.6, "claim": CLAIM}


def test_table_replica_is_silently_omitted_without_changing_old_storage():
    assert checked_visuals([BARS], TABLE, [TABLE]) == [BARS]
    assert _candidate_result([BARS], TABLE, [TABLE]) == ([], False)
    assert _candidate_result([], TABLE, [TABLE]) == ([], False)


def test_grounded_difference_can_be_displayed_with_its_own_conclusion():
    body = CLAIM + "\n\n" + TABLE
    chart = {**BARS, "anchor": CLAIM}
    assert _candidate_result([{**chart, "focus": FOCUS}], body, [TABLE]) == ([chart], False)


@pytest.mark.parametrize("focus", [
    {**FOCUS, "value": 187},
    {**FOCUS, "labels": ["MgO", "CO2"]},
    {**FOCUS, "labels": ["CO2", "MgCO3"]},
    {**FOCUS, "claim": "Completely new unsupported claim."},
    {**FOCUS, "relation": "max"},
])
def test_false_supplied_focus_is_invalid_not_silent_skip(focus):
    body = CLAIM + "\n\n" + TABLE
    chart = {**BARS, "anchor": CLAIM, "focus": focus}
    assert _candidate_result([chart], body, [TABLE]) == ([], True)


def test_table_claim_cannot_replace_non_table_explanation():
    body = "| Conclusion |\n| --- |\n| " + CLAIM + " |\n\n" + TABLE
    chart = {**BARS, "anchor": CLAIM, "focus": FOCUS}
    assert _candidate_result([chart], body, [TABLE]) == ([], True)


def test_compare_cannot_disguise_a_table_of_numeric_measurements():
    chart = {"kind": "compare", "anchor": BARS["anchor"], "question": "Which has bigger entropy?",
             "evidence": TABLE,
             "cases": [{"label": "MgCO3", "subject": "MgCO3", "relation": "entropy", "target": "65.7 J"},
                       {"label": "MgO", "subject": "MgO", "relation": "entropy", "target": "27 J"}]}
    assert checked_visuals([chart], TABLE, [TABLE])
    assert _candidate_result([chart], TABLE, [TABLE]) == ([], False)


def test_graph_cannot_disguise_label_value_pairs_as_relationships():
    source = "Item A has 43 kg; Item B has 17 kg."
    graph = {"kind": "graph", "anchor": source, "question": "What does A weigh?",
             "evidence": source, "nodes": ["Item A", "43 kg"],
             "edges": [{"source": "Item A", "target": "43 kg", "label": "has",
                        "evidence": "Item A has 43 kg"}]}
    assert checked_visuals([graph], source, [source])
    assert _candidate_result([graph], source, [source]) == ([], False)


def test_same_figure_twice_anchored_at_different_text_is_not_a_second_figure():
    source = "Collect data -> Validate data -> Publish report."
    first = "The production sequence starts with collection."
    second = "Final publishing follows the validation."
    flow = {"kind": "flow", "question": "What is the order?", "anchor": first,
            "evidence": source, "stages": ["Collect data", "Validate data", "Publish report"]}
    assert _checked_candidates([flow, {**flow, "anchor": second}], first + "\n\n" + second, [source]) == [flow]


def test_empty_is_not_a_format_error_but_unsupported_evidence_is():
    assert _candidate_result([], TABLE, [TABLE]) == ([], False)
    assert _candidate_result([{**BARS, "evidence": "No original evidence."}], TABLE, [TABLE]) == ([], True)
    assert _candidate_result({"not": "array"}, TABLE, [TABLE]) == ([], True)


def test_prompt_discourages_numeric_replica_even_in_other_kinds():
    system = visual_messages({"finished_markdown": TABLE, "sources": [TABLE]})[0]["content"]
    assert "focus" in system
    assert "compare、graph" in system


def test_long_display_text_requests_correction_without_invalidating_legacy_note():
    anchor = "The report describes the combined effect of the two conditions."
    quote = "作者指出如果天气变差，路面湿滑可能增加风险。"
    long_node = "天气变差时路面湿滑并且作者提醒驾驶风险可能增加"
    figure = {"kind": "interpretation", "question": "影响风险的因素？", "anchor": anchor,
              "nodes": [long_node, "风险"], "edges": [
                  {"source": long_node, "target": "风险", "label": "可能增加", "evidence": quote}]}
    assert checked_visuals([figure], anchor, [quote]) == [figure]
    assert _candidate_result([figure], anchor, [quote]) == ([], True)
    short = {**figure, "nodes": ["路面湿滑", "风险"], "edges": [
        {"source": "路面湿滑", "target": "风险", "label": "作者认为可能增加", "evidence": quote}]}
    assert _candidate_result([short], anchor, [quote]) == ([short], False)


@pytest.mark.parametrize("source,label,corrected", [
    ("频繁切换任务可能降低专注力。", "降低", "可能降低"),
    ("样本不足时结果不一定可靠。", "可靠", "不一定可靠"),
    ("Rising demand might increase the price.", "increase", "might increase"),
])
def test_exact_literal_omission_of_qualifier_requests_correction(source, label, corrected):
    figure = {"kind": "interpretation", "question": "What is the relationship?", "anchor": source,
              "nodes": ["Condition", "Outcome"], "edges": [
                  {"source": "Condition", "target": "Outcome", "label": label, "evidence": source}]}
    assert checked_visuals([figure], source, [source]) == [figure]
    assert _candidate_result([figure], source, [source]) == ([], True)
    figure["edges"][0]["label"] = corrected
    assert _candidate_result([figure], source, [source]) == ([figure], False)


def test_display_budget_does_not_limit_full_evidence_or_hide_conditions():
    source = "The author's contextual explanation: " * 3 + "A might increase B."
    figure = {"kind": "interpretation", "question": "What may change?", "anchor": source,
              "nodes": ["A", "B"], "edges": [
                  {"source": "A", "target": "B", "label": "might increase", "evidence": source}]}
    assert _candidate_result([figure], source, [source]) == ([figure], False)
