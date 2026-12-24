"""Verify newly selected figures compress information, not just repeat its labels."""
from copy import deepcopy

from app.analysis.inline_visuals import checked_visuals
from app.analysis.visual_pass import _candidate_result, _literal_prose_replica


def test_simple_classification_remains_readable_without_an_echoing_graph():
    body = "耗材包括滤纸、试剂和手套。"
    graph = {"kind": "graph", "question": "耗材包括哪些？", "anchor": body,
             "nodes": ["耗材", "滤纸", "试剂", "手套"], "evidence": body,
             "edges": [{"source": "耗材", "target": t, "label": "包括", "evidence": body}
                       for t in ("手套", "试剂", "滤纸")]}
    assert checked_visuals([graph], body, [body])  # existing saved note remains intact
    assert _candidate_result([graph], body, [body]) == ([], False)  # no pointless retry
    # If a second layer really adds a relationship, this literal shortcut no longer applies.
    branched = deepcopy(graph)
    branched["edges"].append({"source": "滤纸", "target": "样品", "label": "过滤"})
    assert not _literal_prose_replica(branched, body)


def test_plain_sequence_connectives_are_not_a_second_reading_task():
    figure = {"kind": "flow", "stages": ["登记", "检查", "交付"]}
    assert _literal_prose_replica(figure, "先登记，再检查，最后交付。")
    assert not _literal_prose_replica(figure, "先登记；检查不通过则退回，通过才交付。")


def test_two_duties_do_not_become_two_cards_but_a_reversed_pointer_stays():
    body = "编辑审核稿件；作者修改正文。"
    figure = {"kind": "compare", "anchor": body, "cases": [
        {"label": "编辑", "subject": "编辑", "relation": "审核", "target": "稿件"},
        {"label": "作者", "subject": "作者", "relation": "修改", "target": "正文"}]}
    assert _literal_prose_replica(figure, body)
    figure["cases"][1]["label"] = "复审时"
    assert not _literal_prose_replica(figure, body)
    reversed_pair = {"kind": "compare", "cases": [
        {"label": a, "subject": a, "relation": "指向", "target": b} for a,b in (("A", "B"), ("B", "A"))]}
    assert not _literal_prose_replica(reversed_pair, "A指向B；B指向A。")
