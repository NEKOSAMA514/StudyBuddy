"""Conservative decision from an independent, auditable reader-work comparison."""


COMPARISON_GUIDANCE = '''不输出主观的 verdict，改做可核查的阅读动作对照。每张图 editorial 仍含 id 和 plain_answer，另含 comparison 对象（字段全部必填）：
- prose_quotes：1–4 段 reader_prose 的逐字原句，能指出读者在哪里找到答案或为何仍需进一步工作；不从你新写的摘要或 contexts 抄。
- prose_actions：读者为得到问题的完整答案实际需要的动作数组。枚举 read=直接读出，locate=在分散段落查找，align=逐项对齐比较，simulate=逐步更新/跟踪多个状态，calculate=计算，trace=沿关系追踪，select_view=选择当前视图，unknown=不能判断。只记录实际必要的动作，不把读文字本身算为模拟。prose_task：简短描述具体要完成的工作。
- diagram_actions：使用同一组枚举描述实际读图必要动作，包括选择步骤、查找或推算；diagram_task：描述图上直接可看到的事实或仍需读者完成的工作。
- diagram_marks：逐字抄实际图中用来完成上述工作的标签/节点/阶段/值（数字也写字符串），不能用证据原句代替实际图标记。没有则空数组。encoding：position（对齐位置）、connection（连线方向）、state（同步状态）、scale（共同尺度）、shape（形状）、phase（阶段分组）、text_only（只读文字）、unknown（不能判断）选一个实际编码，和 diagram_task 一致。
- complete（图本身能完整回答问题）、extra_effort（要额外完成等量或更重的查找、逐项读字或推算）、misleading（图在范围、顺序、事实或视觉表达上有误导）各为 JSON 布尔值；诚实判断，不依据图种自动决定，也不以事实正确代替实际节省。图若只能读成相同文字，按直接读取/相同动作描述，不虚构编码收益。系统将据此推导阅读价值，仍须独立返回全部逐点/边事实 reviews。
只返回 JSON，顶层 editorial、reviews 两数组；其中 reviews 每项 id 和 supported（JSON 布尔值）。每个图、每个待核验项各一次，不改图。'''


_HIDDEN = {"id", "kind", "anchor", "question", "context_refs", "evidence", "evidence_source", "mode", "status", "move", "ref", "initial", "end_states"}
_WORK = {"locate", "align", "simulate", "calculate", "trace"}


def visible_marks(card):
    """Exact displayed model labels/values, excluding source evidence and ids."""
    if isinstance(card, dict):
        if card.get("kind") == "matrix":
            rows, columns = card["rows"], card["columns"]
            marks = {card["input"], f"{rows} × {columns}", f"{rows}×{columns}"}
            for op in card["checks"][1:]:
                marks.add(op["label"])
                if op["mode"] == "preserve":
                    marks.add("形状不变")
                else:
                    vertical = op["mode"] == "collapse_rows"
                    count = columns if vertical else rows
                    marks.update({"每列一个结果" if vertical else "每行一个结果", f"{count} 项", f"{count} 个结果"})
            return marks
        if card.get("kind") == "bars":
            marks = {p["label"] for p in card["series"]}
            marks.update(f"{_number(p['value'])} {card['unit']}" for p in card["series"])
            return marks
        if card.get("kind") == "steps":
            return {*card["nodes"], *(track["label"] for track in card["tracks"]),
                    *(op["label"] for track in card["tracks"] for op in track["operations"])}
        return {v for k, value in card.items() if k not in _HIDDEN for v in visible_marks(value)}
    if isinstance(card, (tuple, list)):
        return {v for value in card for v in visible_marks(value)}
    if isinstance(card, str) or type(card) in (int, float):
        return {str(card)}
    return set()


def _number(value):
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def derive_editorial(decision, card, prose, passages=()):
    comparison = decision.get("comparison")
    if not comparison:
        raise ValueError("comparison_required: 需要完整的原文与实际图阅读动作对照，不能只给 verdict。")
    quotes = comparison["prose_quotes"]
    if len(set(quotes)) != len(quotes) or any(not any(q in text for text in (prose, *passages)) for q in quotes):
        raise ValueError("prose_quotes_invalid: 必须逐字摘录当前 reader_prose，不能新写答案或复制原始材料。")
    marks = comparison["diagram_marks"]
    if len(set(marks)) != len(marks) or any(mark not in visible_marks(card) for mark in marks):
        raise ValueError("diagram_marks_invalid: 仅逐字填写图中真实出现的标签或数字，不使用证据引文。")
    prose_actions, diagram_actions = set(comparison["prose_actions"]), set(comparison["diagram_actions"])
    if len(prose_actions) != len(comparison["prose_actions"]) or len(diagram_actions) != len(comparison["diagram_actions"]):
        raise ValueError("reading_actions_duplicate: 每种实际动作最多列一次。")
    if (not comparison["complete"] or comparison["misleading"] or "unknown" in prose_actions | diagram_actions):
        verdict = "unclear"
    elif (comparison["extra_effort"] or not ((prose_actions & _WORK) - diagram_actions)
          or ((diagram_actions & _WORK) - prose_actions) or comparison["encoding"] in {"text_only", "unknown"}
          or len(marks) < 2):
        verdict = "text_clearer"
    else:
        verdict = "diagram_clearer"
    if decision.get("verdict") is not None and decision["verdict"] != verdict:
        raise ValueError("editorial_conflict: 不输出 verdict，只完整记录可核查的阅读动作与实际可见标记。")
    return verdict
