from app.analysis.inline_visuals import checked_visuals
from app.analysis.visual_pass import _resolve_source_refs

BODY = "## 调度关系\n\n调度器分派两个队列的工作。"
Q1, Q2 = "调度器分派甲队任务。", "调度器分派乙队任务。"
SOURCE = Q1 + Q2


def graph():
    return {"kind": "graph", "section": "调度关系", "nodes": ["调度器", "甲队", "乙队"],
            "edges": [{"source": "调度器", "target": "甲队", "label": "分派", "evidence": Q1},
                      {"source": "调度器", "target": "乙队", "label": "分派", "evidence": Q2}]}


def accept(row, sources):
    return checked_visuals(_resolve_source_refs([row], sources, BODY), BODY, sources)


def test_recover_original_shared_span_and_real_section_caption():
    item, = accept(graph(), ["前言。" + SOURCE + "随后结束。"])
    assert item["evidence"] == SOURCE
    assert item["question"] == "图解：调度关系"
    assert [e["evidence"] for e in item["edges"]] == [Q1, Q2]


def test_do_not_join_unrelated_sources_or_gaps_that_are_too_wide():
    assert not accept(graph(), [Q1, Q2])
    assert not accept(graph(), [Q1 + "内容" * 180 + Q2])
    assert not accept(graph(), [Q1 + "甲" + Q2, Q1 + "乙" + Q2])
    assert not accept({**graph(), "section": "虚构小节"}, [SOURCE])


def test_compact_edges_still_verify_every_arrow_and_never_override_bad_quote():
    row = graph()
    row["source_ref"] = "R1"
    for edge in row["edges"]:
        edge.pop("evidence")
    item, = accept(row, [SOURCE])
    assert all(e["evidence"] == SOURCE for e in item["edges"])
    row["edges"][1]["target"] = "调度器"
    assert not accept(row, [SOURCE])
    bad = graph()
    bad["evidence"] = "证据不是原文。"
    assert not accept(bad, [SOURCE])


def test_invalid_compact_graph_does_not_break_other_optional_figures():
    bad = graph()
    bad["edges"][0]["evidence"] = ["fake"]
    assert not accept(bad, [SOURCE])
    assert not accept({**graph(), "source_ref": ["R1"]}, [SOURCE])

def test_split_only_independent_complete_passages_and_reanchor_them():
    from app.analysis.visual_pass import _checked_candidates

    separate = "备用任务只在繁忙时启用。"
    quote = "调度器分派甲队、乙队。"
    edges = [{"source":"调度器","target":team,"label":"分派","evidence":quote}
             for team in ("甲队", "乙队")]
    bad_edge = {"source":"备用任务","target":"繁忙","label":"开启","evidence":separate}
    merged = {"kind":"graph","question":"合并多个话题的图？","nodes":["调度器","甲队","乙队","备用任务","繁忙"],
              "edges":[*edges, bad_edge], "evidence":quote+separate, "section":"另一节"}
    md = "## 两队调度\n\n调度器将工作分给甲队和乙队。\n\n## 另一节\n\n这里介绍备用任务。"
    figures = _checked_candidates([merged], md, [quote+separate])
    assert len(figures) == 1
    assert figures[0]["anchor"] == "调度器将工作分给甲队和乙队。"
    assert figures[0]["evidence"] == quote and figures[0]["edges"] == edges
    # A false edge within that same statement makes the entire group unusable.
    merged["edges"].append({"source":"乙队","target":"调度器","label":"分派","evidence":quote})
    assert _checked_candidates([merged], md, [quote+separate]) == []
