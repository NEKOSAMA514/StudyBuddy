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


def test_symbolic_model_references_are_canonical_without_mutating_draft():
    expected, body = example()
    draft = deepcopy(expected)
    nodes = draft["nodes"]
    draft["initial"] = [nodes[r] if r is not None else None for r in draft["initial"]]
    for track in draft["tracks"]:
        for op in track["operations"]:
            op["source"], op["ref"] = nodes[op["source"]], nodes[op["ref"]]
    original = deepcopy(draft)
    assert checked_visuals([draft], body, [draft["evidence"]]) == [expected]
    assert draft == original


@pytest.mark.parametrize("ref", ["unknown", "0", False, [], {}])
def test_invalid_or_ambiguous_reference_never_becomes_a_node(ref):
    draft, body = example()
    draft["tracks"][0]["operations"][0]["ref"] = ref
    assert not checked_visuals([draft], body, [draft["evidence"]])


def test_section_locators_choose_real_body_and_preserve_existing_contract():
    visual, _ = example(0)
    draft = {k: v for k, v in visual.items() if k != "anchor"}
    body = "## 两台设备 [来源：第1行](#document-unit-D1)\n\n" + visual["anchor"]
    assert checked_visuals([{**draft, "section": "两台设备"}], body, [visual["evidence"]]) == [visual]
    assert not checked_visuals([{**draft, "section": "两台设备"}], body + "\n\n## 两台设备", [visual["evidence"]])
    assert not checked_visuals([{**draft, "section": "两台设备"}], "```md\n" + body + "\n```", [visual["evidence"]])
    assert checked_visuals([{**draft, "section": "## 两台设备[来源](#source-D1)"}], body, [visual["evidence"]]) == [visual]
    assert checked_visuals([{**draft, "section": "两台设备"}], body.replace("## 两台设备", "## `两台设备`"), [visual["evidence"]]) == [visual]
    assert not checked_visuals([{**draft, "section": "其他章节"}], body, [visual["evidence"]])
    assert not checked_visuals([{**draft, "section": "两台设备"}], body, ["并不相关的材料"])


def test_section_without_body_does_not_attach_to_next_heading():
    visual, _ = example(0)
    visual.pop("anchor")
    body = "## 第一题\n\n## 第二题\n\n这是只属于第二题的独特段落。"
    assert not checked_visuals([{**visual, "section": "第一题"}], body, [visual["evidence"]])


def test_declared_initial_leaf_requires_its_exact_name_in_grounded_evidence():
    expected, body = example()
    draft = {**expected, "nodes": ["p", "s"], "initial": ["r", None]}
    assert checked_visuals([draft], body, [draft["evidence"]]) == [expected]
    for name in ["R", "ghost", "ple", "原文外新关系"]:
        assert not checked_visuals([{**draft, "initial": [name, None]}], body, [draft["evidence"]])
    assert not checked_visuals([draft], body, ["不相关的材料"])


def test_same_object_wording_does_not_invent_a_second_terminal():
    expected, body = example(0)
    draft = {**expected, "cases": [{**c, "target": c["subject"] + "自身"} for c in expected["cases"]]}
    assert checked_visuals([draft], body, [draft["evidence"]]) == [expected]

def test_visual_evidence_restores_original_ocr_newlines_and_typographic_colon():
    spec, body = example(0)
    quote = "先到甲组：取出文件，交给乙组。"
    source = quote.replace("取出", "\n取出")
    draft = {**spec, "evidence": source.replace("\n", " ").replace("：", ":")}
    assert checked_visuals([draft], body, [source])[0]["evidence"] == source
    assert not checked_visuals([draft], body, [source.replace("交给", "不交给")])
    assert not checked_visuals([draft], body, [source[:8], source[8:]])
    assert not checked_visuals([{**spec, "evidence": "值必须小于等于 1"}], body, ["值必须大于等于 1"])


def test_named_initial_state_requires_all_and_only_declared_nodes():
    expected, body = example()
    draft = {**expected, "initial": {"s": None, "r": None, "p": "r"}}
    assert checked_visuals([draft], body, [draft["evidence"]]) == [expected]
    for bad in [{"p":"r","s":None}, {**draft["initial"], "extra":None}]:
        assert not checked_visuals([{**draft, "initial": bad}], body, [draft["evidence"]])

def test_grounded_flow_only_accepts_evidenced_sequence():
    md = "## Process\n\nThe production stages are described here in order."
    visual = {"kind": "flow", "question": "What is the order?", "section": "Process",
              "evidence": "Collect data -> Validate data -> Publish report.",
              "stages": ["Collect data", "Validate data", "Publish report"]}
    expected = {k: v for k, v in visual.items() if k != "section"}
    expected["anchor"] = md.splitlines()[-1]
    assert checked_visuals([visual], md, [visual["evidence"]]) == [expected]
    for source in ["Collect data, Validate data, Publish report.",
                   "Validate data -> Collect data -> Publish report.",
                   "Collect data -> Ignore data -> Publish report.",
                   "Collect data -> Validate data -> Additional step -> Publish report."]:
        assert not checked_visuals([{**visual, "evidence": source}], md, [source])
    for stages in [visual["stages"][:2], visual["stages"] * 3,
                   ["Collect data", "Collect data", "Publish report"],
                   ["Collect data", "Publish report", "Validate data"]]:
        assert not checked_visuals([{**visual, "stages": stages}], md, [visual["evidence"]])


@pytest.mark.parametrize("source", [
    "A: 0 ms; B: 12.5 ms.",
    "A:0ms; B:12.5ms.",
    "Unit: ms; A: 0; B: 12.5.",
    "单位：ms；A：0；B：12.5。",
])
def test_grounded_bars_support_exact_nonnegative_numbers_with_common_unit(source):
    visual = {"kind": "bars", "question": "How long did each method take?",
              "anchor": "The measurements are compared as follows.", "evidence": source,
              "unit": "ms", "series": [{"label": "A", "value": 0}, {"label": "B", "value": 12.5}]}
    assert checked_visuals([visual], visual["anchor"], [source]) == [visual]
    for value in [True, "12.5", -1, float("inf"), float("nan"), 12, 5, 0]:
        edited = deepcopy(visual)
        edited["series"][1]["value"] = value
        assert not checked_visuals([edited], visual["anchor"], [source])
    for edited in [{**visual, "unit": "s"},
                   {**visual, "series": [visual["series"][0], visual["series"][0]]},
                   {**visual, "series": visual["series"][:1]},
                   {**visual, "series": visual["series"] * 4}]:
        assert not checked_visuals([edited], visual["anchor"], [source])


@pytest.mark.parametrize("source", [
    "A: 0 ms; B: 12.50 s.",
    "A: 12.5 ms; B: 0 ms.",
    "A: 0 ms; B: 112.5 ms.",
    "A: 0 ms; B: 12.57 ms.",
    "A: 0 ms; B: 12.5 ms; B: 10 ms.",
    "A: 0 ms; B: 12.5 ms; B: 10 s.",
    "Unit: ms; A: 0; B: 12.5 s.",
])
def test_bars_reject_mixed_units_and_wrong_pairing(source):
    visual = {"kind": "bars", "question": "How long did each method take?",
              "anchor": "The measurements are compared as follows.", "evidence": source,
              "unit": "ms", "series": [{"label": "A", "value": 0}, {"label": "B", "value": 12.5}]}
    assert not checked_visuals([visual], visual["anchor"], [source])


def test_new_figures_cannot_use_body_as_evidence_and_do_not_break_good_sibling():
    valid, body = example(0)
    flow = {"kind": "flow", "question": "What is the order?", "anchor": body.splitlines()[-1],
            "evidence": "Collect data -> Validate data -> Publish report.",
            "stages": ["Collect data", "Validate data", "Publish report"]}
    assert checked_visuals([flow, valid], body + "\n" + flow["evidence"],
                           [valid["evidence"]]) == [valid]


def test_numeric_table_keeps_metric_units_and_category_coordinates():
    quote = "|  | A | B | C |\n| --- | --- | --- | --- |\n| other/kg | 14 | 17 | 18 |\n| distance/m | 8 | 10 | 0 |"
    anchor = "The measured distance differs across samples."
    bars = {"kind": "bars", "question": "Which went furthest?", "anchor": anchor, "evidence": quote,
            "unit": "m", "series": [{"label":"A","value":8}, {"label":"B","value":10}, {"label":"C","value":0}]}
    assert checked_visuals([bars], anchor, [quote])
    for bad in ({**bars, "series":[{"label":"A","value":10},{"label":"B","value":8}]},
                {**bars, "unit":"kg"}, {**bars, "evidence":quote.split("\n", 2)[-1]}):
        assert not checked_visuals([bad], anchor, [quote])
    assert checked_visuals([{**bars, "evidence": "Measured data:\n\n"+quote}], anchor, ["Measured data:\n\n"+quote])
    vertical = "| Point | distance/m |\n| --- | --- |\n| B | 10 |\n| C | 0 |\n| A | 8 |"
    assert checked_visuals([{**bars, "evidence":vertical}], anchor, [vertical])


def test_visual_anchor_must_be_inside_rendered_body_even_when_heading_is_unique():
    item = {"kind":"flow","question":"What order is specified?", "evidence":"Read → Save → Publish",
            "stages":["Read","Save","Publish"],"anchor":"Unique heading only"}
    md = "## Unique heading only\n\n| A | B |\n| --- | --- |\n| x | y |"
    assert not checked_visuals([item], md, [item["evidence"]])
    saved, = checked_visuals([{**item,"section":"Unique heading only"}], md, [item["evidence"]])
    assert saved["anchor"] in md.split("\n\n",1)[-1]
