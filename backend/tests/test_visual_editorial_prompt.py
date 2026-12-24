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


def test_discovery_distinguishes_conditional_branches_from_actual_sequence():
    prompt = visual_messages({"finished_markdown":"正文", "sources":[], "visual_plan":"discover"})[0]["content"]
    assert "不同指标、不同条件或结果" in prompt
    assert "只有所有阶段都实际按同一顺序发生才用 flow" in prompt


def test_focused_feedback_identifies_exact_extraneous_and_misplaced_fields():
    from app.analysis.visual_pass import _candidate_feedback, _candidate_result
    from .test_trajectory_visuals import trajectory, ANCHOR, SOURCES
    from .test_visual_note_generation import COMP, BODY
    fig = trajectory()
    malformed = {**fig, "interpretation": [{"label":"additional explanation"}]}
    assert _candidate_result([malformed], ANCHOR, SOURCES) == ([], True)
    assert "不允许的字段: interpretation" in _candidate_feedback([malformed], ANCHOR, SOURCES)
    assert _candidate_result([fig], ANCHOR, SOURCES) == ([fig], False)
    misplaced = {k:v for k,v in COMP.items() if k != "evidence"}
    misplaced["cases"] = [{**c, "evidence": BODY} for c in COMP["cases"]]
    feedback = _candidate_feedback([misplaced], BODY, [])
    assert "缺少图级证据" in feedback and "cases[1] 存在不允许的字段: evidence" in feedback
    assert "cases[2] 存在不允许的字段: evidence" in feedback
    assert _candidate_result([misplaced], BODY, []) == ([], True)


def test_flow_branch_edges_do_not_turn_into_a_linear_sequence():
    from app.analysis.visual_pass import _candidate_feedback, _candidate_result
    body = "For A choose B; for C choose D; for E choose F."
    candidate = {"kind":"flow", "question":"Which option?", "anchor":body, "evidence":body,
                 "stages":["choose B", "choose D", "choose F"], "edges":[], "title":"Branches"}
    feedback = _candidate_feedback([candidate], body, [body])
    assert "不允许的字段: edges, title" in feedback
    assert "不能删掉条件改成串行图" in feedback
    assert _candidate_result([candidate], body, [body]) == ([], True)
    del candidate["edges"], candidate["title"]
    assert _candidate_result([candidate], body, [body]) == ([], True)


def test_editor_compares_existing_prose_not_a_newly_composed_answer():
    from app.analysis.visual_pass import interpretation_review_messages
    prompt = interpretation_review_messages({"reader_prose":"正文", "figures":[], "contexts":{}})[0]["content"]
    assert "不要把你新写的答案作为现成的替代文字" in prompt
    assert "能直接读取等价答案，无需自己模拟、跟踪或对齐，而且工作量与图相当" in prompt
    assert "同样结论出现在一处不代表工作量相当" in prompt
    assert "即使正文在一段内完整说明各动作" in prompt and "图实际消除了这项工作" in prompt
    assert "不得因事后能写成一句就判文字更清楚" in prompt
    assert "事实分散、内容正确本身都不是收益" in prompt
    assert "平手选文字" in prompt
    assert "候选排列不能自证先后" in prompt
    assert '"verdict":"text_clearer"' not in prompt
    assert '"supported":true' not in prompt
    assert "不输出主观的 verdict" in prompt
    assert "prose_actions" in prompt and "diagram_actions" in prompt
    assert "prose_quotes" in prompt and "diagram_marks" in prompt


def test_trajectory_focus_requires_consistent_axis_and_meaningful_phase_markers():
    prompt = visual_messages({"finished_markdown":"正文", "sources":[],
                              "visual_plan":{"kind":"trajectory"}})[0]["content"]
    assert "axis 是整图始终一致的对象或维度" in prompt
    assert "不混入另一维度的旁支或为凑点列出事件" in prompt
    assert "phase 用这些原有标记" in prompt
