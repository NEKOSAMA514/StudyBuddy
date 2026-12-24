"""Keep editorial omission consistent across first draft, field correction and redraw."""

from app.analysis.visual_pass import CORRECTION_GUIDANCE, visual_messages


def test_selection_requires_a_visual_explanation_not_a_topic_shape():
    prompt = visual_messages({"finished_markdown": "正文", "sources": []})[0]["content"]
    assert "若一读就懂，图只会增加阅读步骤，返回空数组" in prompt
    assert "人物分工、因素汇合或有先后顺序本身都不是画图理由" in prompt
    assert "而不是把一句话拆成主谓宾、连接语或同义复述" in prompt
    assert "实质状态变化才用 scene" in prompt
    assert "静态关系且存在容易误解的区别时才用 compare" in prompt


def test_correction_and_redraw_can_drop_unhelpful_candidates():
    assert "直接返回空数组；无需补画或修补旧图" in CORRECTION_GUIDANCE
    payload = {"finished_markdown": "正文", "sources": [], "unsupported_relations": []}
    prompt = visual_messages(payload)[0]["content"]
    assert "不要因为已经尝试过绘图而必须重画" in prompt
    assert "若无，返回空数组" in prompt
    assert "不照搬旧断言，不换图种规避核查" in prompt
