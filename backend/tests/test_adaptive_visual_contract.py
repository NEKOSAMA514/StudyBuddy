"""Adaptable graphs are validated relation-by-relation; bars keep source signs."""
from copy import deepcopy

import pytest

from app.analysis.inline_visuals import checked_visuals


ANCHOR = "This paragraph describes the relationships in the material."


def graph(source, nodes, relationships):
    return {"kind": "graph", "question": "What relationships exist?",
            "anchor": ANCHOR, "evidence": source, "nodes": nodes,
            "edges": [dict(source=a, label=r, target=b, evidence=q) for a, r, b, q in relationships]}


def accepted(item):
    return checked_visuals([item], ANCHOR, [item["evidence"]])


def test_branch_merge_and_cycle_can_share_one_adaptive_graph():
    source = "Input -> A. Input -> B. A and B feed Output. Output returns Input."
    item = graph(source, ["Input", "A", "B", "Output"], [
        ("Input", "->", "A", "Input -> A"),
        ("Input", "->", "B", "Input -> B"),
        ("A", "feed", "Output", "A and B feed Output"),
        ("B", "feed", "Output", "A and B feed Output"),
        ("Output", "returns", "Input", "Output returns Input"),
    ])
    assert accepted(item) == [item]


def test_classification_supports_later_list_members_but_not_bracketed_examples():
    source = "根据体系聚集态的不同，混合物也可分为气态混合物（如空气）、液态混合物（如石油）和固态混合物（如合金）。"
    nodes = ["混合物", "气态混合物", "液态混合物", "固态混合物"]
    item = graph(source, nodes, [(nodes[0], "也可分为", n, source) for n in nodes[1:]])
    assert accepted(item) == [item]
    compact = graph(source, nodes, [(nodes[0], "可分为", n, source) for n in nodes[1:]])
    assert accepted(compact) == [compact]
    unconditional = graph(source, nodes, [(nodes[0], "分为", n, source) for n in nodes[1:]])
    assert accepted(unconditional) == [item]  # restore the literal modal, never display an unconditional label
    conditional = source.replace("也可分为", "有时可分为")
    assert not accepted(graph(conditional, nodes, [(nodes[0], "可分为", n, conditional) for n in nodes[1:]]))
    for modifier in ("有时也可", "不一定可", "不可", "不可以", "不能", "可能"):
        qualified = source.replace("也可分为", modifier + "分为")
        assert not accepted(graph(qualified, nodes, [(nodes[0], "分为", n, qualified) for n in nodes[1:]]))
    ambiguous = "混合物不可分为气态混合物。" + source
    assert not accepted(graph(ambiguous, nodes, [(nodes[0], "分为", n, ambiguous) for n in nodes[1:]]))
    with_examples = graph(source, [*nodes, "空气", "石油", "合金"], [
        *[(nodes[0], "可分为", n, source) for n in nodes[1:]],
        (nodes[1], "如", "空气", source), (nodes[2], "如", "石油", source),
        (nodes[3], "如", "合金", source),
    ])
    assert accepted(with_examples) == [with_examples]
    wrong_example = deepcopy(with_examples)
    wrong_example["edges"][-1]["source"] = nodes[0]
    assert not accepted(wrong_example)
    bad = graph(source, ["混合物", "空气"], [("混合物", "也可分为", "空气", source)])
    assert not accepted(bad)


def test_cause_can_branch_to_multiple_explicit_outcomes():
    source = "溶剂化学势下降是造成凝固点下降、沸点升高和具有渗透压等依数性关系的根本原因。"
    nodes = ["溶剂化学势下降", "凝固点下降", "沸点升高", "具有渗透压"]
    item = graph(source, nodes, [(nodes[0], "是造成", n, source) for n in nodes[1:]])
    assert accepted(item) == [item]
    compact = graph(source, nodes, [(nodes[0], "造成", n, source) for n in nodes[1:]])
    assert accepted(compact) == [compact]
    shortened = deepcopy(compact)
    shortened["nodes"][-1] = "渗透压"
    shortened["edges"][-1]["target"] = "渗透压"
    assert accepted(shortened) == [compact]
    for edit in ("不具有渗透压", "不一定具有渗透压"):
        negative = source.replace("具有渗透压", edit)
        unsupported = graph(negative, shortened["nodes"], [(nodes[0], "造成", n, negative) for n in shortened["nodes"][1:]])
        assert not accepted(unsupported)
    unrelated = deepcopy(shortened)
    unrelated["edges"].append({"source": "渗透压", "target":"凝固点下降", "label":"决定", "evidence": source})
    assert not accepted(unrelated)
    for edit in ("不是造成", "不一定是造成"):
        negative = source.replace("是造成", edit)
        unsupported = graph(negative, nodes, [(nodes[0], "造成", n, negative) for n in nodes[1:]])
        assert not accepted(unsupported)


@pytest.mark.parametrize("source,relation", [
    ("Alpha does not cause Beta.", "cause"),
    ("Beta causes Alpha.", "causes"),
    ("Alpha and causes were discussed; Beta appeared.", "causes"),
    ("Alpha -> Gamma -> Beta.", "->"),
])
def test_graph_does_not_invent_edges_from_word_cooccurrence(source, relation):
    assert not accepted(graph(source, ["Alpha", "Beta"], [("Alpha", relation, "Beta", source)]))


@pytest.mark.parametrize("modify", [
    lambda v: v["nodes"].append("Unknown"),
    lambda v: v["nodes"].append("Input"),
    lambda v: v["edges"].append(deepcopy(v["edges"][0])),
    lambda v: v["edges"][0].update(target="Missing"),
    lambda v: v["edges"][0].update(target="Input"),
    lambda v: v["edges"][0].update(evidence="Input routes to Data"),
    lambda v: v.update(html="<script>bad</script>"),
])
def test_bad_graph_is_rejected_without_removing_other_figures(modify):
    item = graph("Input -> Data. Data -> Output.", ["Input", "Data", "Output"], [
        ("Input", "->", "Data", "Input -> Data"), ("Data", "->", "Output", "Data -> Output")])
    sibling = {"kind":"flow", "question":"What follows?", "anchor":"These stages appear in order.",
               "evidence":"Read -> Edit -> Save", "stages":["Read", "Edit", "Save"]}
    modify(item)
    assert checked_visuals([item, sibling], ANCHOR+"\n\n"+sibling["anchor"],
                           [item["evidence"], sibling["evidence"]]) == [sibling]


def test_graph_restores_edge_quotes_from_original_ocr_text():
    source = "Input\n-> Data. Data -> Output."
    item = graph(source.replace("\n", " "), ["Input", "Data", "Output"], [
        ("Input", "->", "Data", "Input -> Data"), ("Data", "->", "Output", "Data -> Output")])
    saved, = checked_visuals([item], ANCHOR, [source])
    assert saved["evidence"] == source
    assert saved["edges"][0]["evidence"] == "Input\n-> Data"


@pytest.mark.parametrize("source", [
    "A: −8 kJ; B: 12 kJ; C: 0 kJ.",
    "Unit: kJ; A: -8; B: +12; C: 0.",
    "| Substance | Enthalpy/kJ |\n| --- | --- |\n| A | －8 |\n| B | ＋12 |\n| C | 0 |",
])
def test_bars_accept_explicit_signed_numbers_without_losing_sign(source):
    item = {"kind":"bars", "question":"Which values differ?", "anchor":ANCHOR, "evidence":source,
            "unit":"kJ", "series":[{"label":"A","value":-8},{"label":"B","value":12},{"label":"C","value":0}]}
    assert accepted(item) == [item]
    for v in [8, -7, float("inf"), float("nan")]:
        edited = deepcopy(item)
        edited["series"][0]["value"] = v
        assert not accepted(edited)


def test_bars_accept_all_negative_but_not_all_zero():
    item = {"kind":"bars", "question":"Which values differ?", "anchor":ANCHOR,
            "evidence":"A: -8 kJ; B: -12 kJ.", "unit":"kJ",
            "series":[{"label":"A","value":-8},{"label":"B","value":-12}]}
    assert accepted(item) == [item]
    zero = {**item, "evidence":"A: 0 kJ; B: 0 kJ.", "series":[{"label":"A","value":0},{"label":"B","value":0}]}
    assert not accepted(zero)
