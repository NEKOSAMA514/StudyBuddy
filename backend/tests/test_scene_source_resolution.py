from app.analysis.visual_pass import _scene_cover, _resolve_source_refs, _supported_compare_conditions


def test_long_source_reference_cannot_be_rebound_or_join_sources():
    a, b = "当环境变暗时，灯为亮。", "当环境变亮时，灯为灭。"
    frames = [{"evidence": a}, {"evidence": b}]
    row = {"kind": "scene", "source_ref": "R1", "frames": frames}
    passage = a + "\n" + b
    assert _resolve_source_refs([row], ["前文" * 170 + passage])[0]["evidence"] == passage
    assert not _resolve_source_refs([row], ["前文" * 170 + a, b])
    assert _scene_cover(frames[::-1], [passage]) is None
    assert _scene_cover(frames, [a + a + b]) is None
    assert _scene_cover(frames, [a + "过长" * 150 + b]) is None
    assert not _resolve_source_refs([{**row, "evidence": "不存在的总引文"}], [passage])


def test_same_object_conditional_comparison_needs_both_original_conditions():
    fig = {"kind": "compare", "evidence": "初始时，目标可见；遮挡时，目标不可见。",
           "cases": [{"subject": "目标", "target": "可见", "label": "初始时"},
                     {"subject": "目标", "target": "不可见", "label": "遮挡时"}]}
    assert _supported_compare_conditions(fig)
    fig["cases"][0]["label"] = "从侧面看"
    assert not _supported_compare_conditions(fig)


def test_deictic_excerpt_does_not_identify_the_two_topics():
    fig = {"kind":"compare","evidence":"这里的这个理解成本低，跟这里的理解成本低不是一个意思。",
           "cases":[{"subject":"赋","label":"赋","target":"本身的性质"},
                    {"subject":"比","label":"比","target":"解释的结果"}]}
    assert not _supported_compare_conditions(fig)


def test_block_id_selects_unique_real_markdown_but_rejects_mismatch():
    md = "## 第一节\n\n共享语句重复。\n\n共享语句重复。\n\n第二个结论包含数学符号 $a^2$。"
    good = {"kind":"scene","anchor_ref":"A1","evidence":"真实的原始材料证据"}
    assert _resolve_source_refs([good], [], md)[0]["anchor"] == "第二个结论包含数学符号 $a^2$。"
    assert not _resolve_source_refs([{**good,"anchor_ref":"A2"}, {**good,"anchor":"另一个无关段落"}], [], md)


def test_flow_does_not_repeat_an_already_visible_order():
    from app.analysis.visual_pass import _duplicates_readable_order
    fig = {"kind":"flow","stages":["出发","试炼","回归"]}
    assert _duplicates_readable_order(fig,"1. 出发\n2. 试炼\n3. 回归")
    assert _duplicates_readable_order(fig,"出发 → 试炼 → 回归。")
    assert not _duplicates_readable_order(fig,"回归 → 试炼 → 出发。")
    assert not _duplicates_readable_order(fig,"主人公出发后经历试炼，然后回归。")
