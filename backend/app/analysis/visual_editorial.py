"""Conservative decision from an independent, auditable reader-work comparison."""
import re


COMPARISON_GUIDANCE = '''不输出主观的 verdict，改做可核查的阅读动作对照。每张图 editorial 仍含 id 和 plain_answer，另含 comparison 对象（字段全部必填）：
- prose_refs：从 payload 的 prose_refs 选择 1–4 个 P 编号，指出读者在哪里找到答案或为何仍需进一步工作。若无 P 编号适合，改用 prose_quotes（1–4 段 reader_prose 逐字原句，各6–300字符）。两种写法只能选一种，不连接分开的段落，不从你新写的摘要或 contexts 抄。
- prose_actions：读者为得到问题的完整答案实际需要的动作数组。枚举 read=直接读出，locate=在分散段落查找，align=逐项对齐比较，simulate=逐步更新/跟踪多个状态，或必须在心中重建多个对象的相对空间布局，calculate=计算，trace=沿关系追踪，select_view=选择当前视图，unknown=不能判断。只记录实际必要的动作，不把读文字本身算为模拟；直接读出一个对象在何方等单项关系不需要重建布局。prose_task：简短描述具体要完成的工作。
- diagram_actions：使用同一组枚举描述实际读图必要动作，包括选择步骤、查找或推算；diagram_task：描述图上直接可看到的事实或仍需读者完成的工作。
- diagram_refs：从当前图 rendering.mark_refs 选择最多 8 个 M 编号，指向用来完成上述工作的实际图标记；优先只选2–4项关键标记。也可改用 diagram_marks（逐字抄实际画面标签/节点/阶段/值，最多8项，数字也写字符串），两种只能选一种，没标记则空数组。encoding：position（对齐位置）、connection（连线方向）、state（同步状态）、scale（共同尺度）、shape（形状）、phase（阶段分组）、text_only（只读文字）、unknown（不能判断）选一个实际编码，和 diagram_task 一致。
- rendering.painted_primitives 如存在，描述实际绘制的几何位置和形状，不是屏上文字，也不是新增证据。M 只选实际印出的标签；diagram_task 如有形状/位置收益，说明读者实际识别的几何关系，若答案只能通过标签文字得到则如实选择 text_only，而不是从后台字段推断屏上有字。
- complete（图中的可见关系能回答图题这一局部问题）、extra_effort（要额外完成等量或更重的查找、逐项读字或推算）、misleading（图在范围、顺序、事实或视觉表达上有误导）各为 JSON 布尔值。笔记与图解相辅相成：原文的前提、论证、术语定义和其他结论允许留在相邻正文，图不必重讲整节，但图题要求的关键关系/区别必须在图本身可见，不能依赖正文来补缺失或更正错误。诚实判断，不依据图种自动决定，也不以事实正确代替实际节省。图若只能读成相同文字，按直接读取/相同动作描述，不虚构编码收益。系统将据此推导阅读价值，仍须独立返回全部逐点/边事实 reviews。
只返回 JSON，顶层 editorial、reviews 两数组；其中 reviews 每项 id 和 supported（JSON 布尔值）。required_fact_ids 按图 ID 列出此轮唯一待逐项核实的事实编号；逐字使用这些编号，每个恰好一次。若所有 required_fact_ids 都是空数组，就返回 reviews:[]（不代表没有做独立阅读价值评审）。图 ID 只用于 editorial；P/M 编号只用于引用正文或显示标记，不是事实编号，不可将它们拼接成新 ID。每个图 editorial 各一次，不改图。'''

COMPARISON_GUIDANCE += """
replacement_candidates 若提供某个图 ID 的精确原句，另在该图 comparison 返回 replacement_covers（布尔值）：只有图本身直观、完整地呈现这段原句的每条事实、方向、对象和形态，且没有丢失条件、限定和上下文含义，才为 true；否则 false。选择 P 引文覆盖两项完整原句，并在 M 标记中包含两个实际图对象标签，证明你比较的是这两项。它是可逆图文原位二选一，不是允许重复附图，不能改原句，也不能用图题或展开证据补足缺失内容。未提供该图候选时省略此字段。
若 figure.presentation.mode 为 compare，正文两条连续条件、结论均完整保留；第一种/第二种以正文先后对应，图只回答两组位置的局部区别。checks 的原结论标签用于核对真实条件和对应关系，不是画面印出的文字。按相邻正文与实际小图的联合阅读工作正常判定，不因省掉长标签或存在几何标记自动保留；不允许折叠正文。
"""


_HIDDEN = {"id", "kind", "anchor", "question", "context_refs", "evidence", "evidence_source", "mode", "status", "move", "ref", "initial", "end_states"}
_WORK = {"locate", "align", "simulate", "calculate", "trace"}


def visible_marks(card):
    """Exact displayed model labels/values, excluding source evidence and ids."""
    if isinstance(card, dict):
        if card.get("kind") == "position":
            result = {card["reference"]}
            if card.get("presentation", {}).get("mode") == "compare":
                return result | {"第一种", "第二种"}
            if card.get("observer"):
                result.add(card["observer"])
            for row in card["checks"]:
                result.add(row["label"])
            return result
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


def review_prose_refs(passages):
    excerpts = []
    for passage in passages:
        for part in [passage, *re.split(r"(?<=[。！？；])|\n", passage)]:
            part = part.strip()
            if 6 <= len(part) <= 300:
                excerpts.append(part)
    return {f"P{i+1}": quote for i, quote in enumerate(dict.fromkeys(excerpts))}


def review_mark_refs(card):
    return {f"M{i+1}": mark for i, mark in enumerate(sorted(visible_marks(card)))}


def _resolve_refs(comparison, refs_key, text_key, refs):
    chosen, text = comparison.get(refs_key), comparison.get(text_key)
    if (chosen is None) == (text is None):
        raise ValueError(f"{refs_key}_exclusive: 只填写 {refs_key} 或 {text_key} 其中之一。")
    if chosen is not None:
        if any(ref not in refs for ref in chosen) or len(set(chosen)) != len(chosen):
            raise ValueError(f"{refs_key}_invalid: 只选提供的不同编号。")
        text = [refs[ref] for ref in chosen]
    # Keep the actual quoted/visible evidence in the validated diagnostic so
    # observers can audit it even after transient request IDs are gone.
    comparison[text_key], comparison[refs_key] = text, None
    return text


def derive_editorial(decision, card, prose, passages=(), prose_refs=None, mark_refs=None):
    comparison = decision.get("comparison")
    if not comparison:
        raise ValueError("comparison_required: 需要完整的原文与实际图阅读动作对照，不能只给 verdict。")
    quotes = _resolve_refs(comparison, "prose_refs", "prose_quotes", prose_refs or {})
    if len(set(quotes)) != len(quotes) or any(not any(q in text for text in (prose, *passages)) for q in quotes):
        raise ValueError("prose_quotes_invalid: 必须逐字摘录当前 reader_prose，不能新写答案或复制原始材料。")
    marks = _resolve_refs(comparison, "diagram_refs", "diagram_marks", mark_refs or {})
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
