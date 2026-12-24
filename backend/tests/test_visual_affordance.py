import pytest

from app.analysis.visual_affordance import choose_affordance


def select(text, question="两种次序为什么留下不同指针结构？", kind="interpretation", anchor=None):
    start = anchor or text.splitlines()[-1]
    return choose_affordance({"kind": kind, "question": question, "anchor_ref": "A2"}, text, {"A2": start})["kind"]


@pytest.mark.parametrize("text", ["顺序比较：x.next = y.next；y.next = x", "顺序比较：new_node->next = head->next； head->next = new_node"])
def test_nominated_pointer_order_uses_executable_arrows(text):
    assert select(text) == "steps"


@pytest.mark.parametrize("text", ["x.next == y.next; y.next = x", "x.next = y.next; z.next = x", "x.next = y; y.next = x", "x.next = x.next; x.next = x"])
def test_independent_comparisons_do_not_request_steps(text):
    assert select(text) == "interpretation"


def test_not_other_question_or_already_specialized():
    text = "x.next = y.next; y.next = x"
    assert select(text, "网络路径的顺序有什么区别？") == "interpretation"
    assert select(text, "哪些设备各自访问 localhost？") == "interpretation"
    assert select(text, kind="scene") == "scene"


def test_do_not_borrow_from_an_unrelated_section():
    text = "# 真实指针\nx.next = y.next; y.next = x\n# 另一种问题\n本段只说容器的排列"
    assert select(text) == "interpretation"



def test_discovery_does_not_prime_two_versions_of_the_same_text_graph():
    from app.analysis.visual_pass import visual_messages
    prompt = visual_messages({"finished_markdown": "正文", "sources": [], "visual_plan": "discover"})[0]["content"]
    assert '"kind":"interpretation"' not in prompt
    assert "两个机会不可重复同一判断" in prompt
    assert "原文明示" in prompt and "没有这些事实时跳过" in prompt
