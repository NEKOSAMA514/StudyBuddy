"""Optional, source-grounded teaching figures: data only, independent of note validity."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Index = Annotated[int, Field(ge=0, le=3, strict=True)]


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class _Figure(_Data):
    question: str = Field(min_length=4, max_length=96)
    anchor: str = Field(min_length=6, max_length=180)
    evidence: str = Field(min_length=6, max_length=300)


class _Case(_Data):
    label: Short
    subject: Short
    target: Short
    relation: Short


class _Compare(_Figure):
    kind: Literal["compare"]
    cases: list[_Case] = Field(min_length=2, max_length=2)


class _Op(_Data):
    source: Index
    ref: Index
    mode: Literal["point", "copy"]
    label: Short


class _Track(_Data):
    label: Short
    operations: list[_Op] = Field(min_length=1, max_length=4)


class _Steps(_Figure):
    kind: Literal["steps"]
    nodes: list[Short] = Field(min_length=2, max_length=4)
    initial: list[Index | None] = Field(min_length=2, max_length=4)
    tracks: list[_Track] = Field(min_length=1, max_length=2)


_SPEC = TypeAdapter(Annotated[_Compare | _Steps, Field(discriminator="kind")])


def _usable(spec):
    if isinstance(spec, _Compare):
        a, b = spec.cases
        return a.label != b.label and (a.subject, a.target, a.relation) != (b.subject, b.target, b.relation)
    n = len(spec.nodes)
    if len(set(spec.nodes)) != n or len(spec.initial) != n or any(i is not None and i >= n for i in spec.initial):
        return False
    if len({len(t.operations) for t in spec.tracks}) != 1 or len({t.label for t in spec.tracks}) != len(spec.tracks):
        return False
    paths = []
    for track in spec.tracks:
        state, path = list(spec.initial), []
        for op in track.operations:
            if max(op.source, op.ref) >= n:
                return False
            state[op.source] = op.ref if op.mode == "point" else state[op.ref]
            path.append(tuple(state))
        paths.append(tuple(path))
    return any(frame != tuple(spec.initial) for path in paths for frame in path) and len(set(paths)) == len(paths)


def checked_visuals(raw, markdown, sources):
    """Discard bad decoration, never the surrounding note. Quotes must be exact and local."""
    if not isinstance(raw, list) or not raw:
        return []
    sources = tuple(s for s in sources if isinstance(s, str))
    accepted = []
    for item in raw[:2]:
        try:
            spec = _SPEC.validate_python(item)
        except ValidationError:
            continue
        if (markdown.count(spec.anchor) != 1 or any(v["anchor"] == spec.anchor for v in accepted)
                or not any(spec.evidence in s for s in sources) or not _usable(spec)):
            continue
        accepted.append(spec.model_dump())
    return accepted


VISUAL_GUIDANCE = """可选正文讲解图 visuals（通常省略，最多2张）：只在读者需比较两种情境的指向、或逐步跟踪对象引用变化，且本段主材料能直接支持时使用。不为普通介绍、数字列表配装饰图；不得编造题目、把不同设备画成互联或杜撰操作。每图提供 question（具体问题）、anchor（正文某一段或列表中唯一连续原文6–180字，不跨段、非标题）、evidence（本段单条主材料逐字连续引文6–300字，能支持关系）。其余按下列格式择一，只写数据，不写HTML或图形代码。
情境对照：kind:"compare"，cases 是两个 {label,subject,relation,target}；分别为情境名、起点、关系、终点。指回自身时 subject 和 target 必须完全相同。
分步变化：kind:"steps"，nodes 为2–4个不重名的节点名，initial 是每个节点最初指向的目标下标或null，下标从0开始；tracks 为1–2条 {label,operations}，每条1–4步且等长，每步 {source,ref,mode,label}。point 表示 source 指向 ref 节点本身；copy 表示把 ref 此刻所指目标复制给 source。操作短标签忠于实际赋值，不确定初态、步骤或出处就省略 visuals。图不能替代完整正文。"""
