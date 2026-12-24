"""Scene figures bind each stable entity to literal states in ordered source frames."""
from copy import deepcopy

import pytest

from app.analysis.inline_visuals import checked_visuals
from app.analysis.visual_pass import _candidate_result


ANCHOR = "The material describes how the observed states differ."


def scene(entities, frames):
    return {"kind": "scene", "question": "How do the states change?", "anchor": ANCHOR,
            "evidence": "。".join(q for _, q, _ in frames) + "。", "entities": entities,
            "frames": [dict(label=label, evidence=q, states=states) for label, q, states in frames]}


def accepted(item, source=None):
    return checked_visuals([item], ANCHOR, [source or item["evidence"]])


def pump():
    return scene(["水泵", "阀门"], [
        ("初始", "初始：水泵关闭，阀门开启", ["关闭", "开启"]),
        ("随后", "随后：水泵开启，阀门关闭", ["开启", "关闭"]),
        ("最后", "最后：水泵关闭，阀门开启", ["关闭", "开启"]),
    ])


@pytest.mark.parametrize("item", [
    pump(),
    scene(["硬币"], [("注水前", "注水前：硬币不可见", ["不可见"]),
                     ("注水后", "注水后：硬币可见", ["可见"])]),
    scene(["Search", "Cache"], [("first", "first: Search is pending", ["pending", None]),
                               ("then", "then: Search is complete, Cache is populated", ["complete", "populated"])]),
    scene(["温度", "正反应"], [
        ("对吸热反应", "对吸热反应，升高温度，对正反应有利", ["升高", "有利"]),
        ("对放热反应", "对放热反应，升高温度，对正反应不利", ["升高", "不利"]),
    ]),
    scene(["细胞膜", "细胞核"], [("第一步", "第一步：细胞膜完整，细胞核完整", ["完整", "完整"]),
                                ("第二步", "第二步：细胞膜完整，细胞核分裂", ["完整", "分裂"])]),
])
def test_literal_scene_accepts_different_domains(item):
    assert accepted(item) == [item]


@pytest.mark.parametrize("modify", [
    lambda x: x["frames"][1].update(states=["关闭", "开启"]),  # no real change / wrong subjects
    lambda x: x["frames"][1].update(states=["开启", "未关闭"]),
    lambda x: x["frames"][1].update(states=["开启"]),
    lambda x: x["frames"][1].update(states=["开启", None]),  # explicit state concealed
    lambda x: x["frames"][1].update(label="随后重启"),
    lambda x: x["frames"][1].update(evidence=x["frames"][0]["evidence"]),
    lambda x: x["frames"].reverse(),
    lambda x: x["frames"].pop(1),  # omitted explicit intermediate frame
    lambda x: x["entities"].reverse(),
    lambda x: x["entities"].append("虚构实体"),
    lambda x: x["frames"][1].update(states=["<svg>", "关闭"]),
])
def test_unsupported_states_and_order_are_discarded(modify):
    item = deepcopy(pump())
    source = item["evidence"]
    modify(item)
    assert not accepted(item, source)


def test_complete_clauses_cannot_omit_negation_or_trailing_qualification():
    item = scene(["灯"], [("初始", "初始：灯不亮", ["不亮"]),
                           ("随后", "随后：灯仅在通电时亮", ["亮"])])
    assert not accepted(item)
    item["frames"][1]["states"] = ["仅在通电时亮"]
    assert accepted(item) == [item]


def test_unrelated_words_do_not_bind_an_entity_to_a_state():
    item = scene(["甲", "乙"], [("初始", "初始：甲开启，乙关闭", ["开启", "关闭"]),
                               ("随后", "随后：甲，乙，开启，关闭", ["关闭", "开启"])])
    assert not accepted(item)


def test_real_heat_scene_matches_equivalent_inline_math_without_rewriting_evidence():
    frames = [
        ("对吸热反应", r"对吸热反应， $\Delta_{r}H_{m}^{\ominus}>0$ 。升高温度， $K^{\ominus}$ 升高，对正反应有利。", ["升高"]),
        ("对放热反应", r"对放热反应， $\Delta_r H_m^\ominus < 0$ 。升高温度， $K^\ominus$ 降低，对正反应不利。", ["降低"]),
    ]
    item = scene([r"K^{\ominus}"], frames)
    source = r"$$\boxed{K^\ominus}$$" + "\n\n" + "\n\n".join(q for _, q, _ in frames)
    item.pop("evidence")
    item["source_ref"] = "R1"
    item["anchor"] = r"因此，升温提高 \(K^\ominus\)，但也可能降低 \(K^\ominus\)。"
    figures, invalid = _candidate_result([item], item["anchor"], [source])
    assert not invalid and len(figures) == 1
    assert figures[0]["entities"] == item["entities"]
    assert [f["evidence"] for f in figures[0]["frames"]] == [q for _, q, _ in frames]
    assert figures[0]["evidence"] == source
    assert not _candidate_result([item], "# " + item["anchor"], [source])[0]
    assert not _candidate_result([item], item["anchor"] + "\n\n" + item["anchor"], [source])[0]
    # Even literal frame quotes cannot leap over an unrelated intervening claim.
    assert not _candidate_result([item], item["anchor"], [source.replace("\n\n对放热", "\n\n未说明此处关系。\n\n对放热")])[0]


@pytest.mark.parametrize("second", [r"\( K ^ { \ominus } \)", r"$ K ^ \ominus $", r"K^\ominus"])
def test_simple_math_symbol_preserves_delimiters_whitespace_and_single_atom_grouping(second):
    item = scene([r"K^{\ominus}"], [("初始", r"初始：$K^{\ominus}$ 上升", ["上升"]),
                                   ("随后", "随后：" + second + " 下降", ["下降"])])
    assert accepted(item) == [item]


@pytest.mark.parametrize("second", [r"$K_\ominus$", r"$K^{\oplus}$", r"$k^\ominus$",
                                   r"$K^{\ominus 2}$", r"$K^\ominusplus$", r"$K^\ominus_2$",
                                   r"$K^⊖$", r"$L^\ominus$"])
def test_math_scripts_operators_and_variable_differences_are_not_normalized(second):
    item = scene([r"K^{\ominus}"], [("初始", r"初始：$K^{\ominus}$ 上升", ["上升"]),
                                   ("随后", "随后：" + second + " 下降", ["下降"])])
    assert not accepted(item)


def test_subscript_braces_do_not_change_variable_but_extra_subscript_tokens_do():
    item = scene([r"T_{1}"], [("初始", r"初始：$T_1$ 上升", ["上升"]),
                             ("随后", r"随后：\(T _ {1}\) 下降", ["下降"])])
    assert accepted(item) == [item]
    item["evidence"] = item["evidence"].replace("{1}", "{12}")
    item["frames"][1]["evidence"] = item["frames"][1]["evidence"].replace("{1}", "{12}")
    assert not accepted(item)


def test_real_direction_math_conditions_keep_the_full_compound_negative_state():
    base = r"$(\Delta_{\mathrm{r}}G_{\mathrm{m}})_{T,p} "
    states = ["自发地向右进行", "自发地向左进行，不可能自发向右进行", "达到平衡"]
    labels = [base + op + " 0$" for op in ("<", ">", "=")]
    frames = [(label, label + " 反应" + state, [state]) for label, state in zip(labels, states)]
    item = scene(["反应"], frames)
    item["evidence"] = "\n\n".join(q for _, q, _ in frames)
    assert accepted(item) == [item]
    wrong = deepcopy(item)
    wrong["frames"][1]["states"] = ["自发地向左进行"]
    assert not accepted(wrong)
    wrong = deepcopy(item)
    wrong["frames"][1]["states"] = ["可能自发向右进行"]
    assert not accepted(wrong)
    wrong = deepcopy(item)
    wrong["frames"][1]["label"] = labels[1].replace(">", "<")
    assert not accepted(wrong)
