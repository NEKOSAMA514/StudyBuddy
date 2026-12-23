"""Optional, source-grounded teaching figures: data only, independent of note validity."""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

from .markdown import heading_parser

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


def _resolve_node_names(item):
    """Map exact, unambiguous symbolic references to the persisted zero-based contract."""
    if not isinstance(item, dict):
        return item
    if item.get("kind") == "compare" and isinstance(item.get("cases"), list):
        # "电脑自身" and "电脑" are the very same node, not a second computer.
        def self_case(case):
            if isinstance(case, dict) and isinstance(src := case.get("subject"), str):
                if case.get("target") in (src + "自身", src + "自己", src + "本身", src + " itself"):
                    return {**case, "target": src}
            return case
        return {**item, "cases": [self_case(c) for c in item["cases"]]}
    if item.get("kind") != "steps":
        return item
    nodes = item.get("nodes")
    if (not isinstance(nodes, list) or not 2 <= len(nodes) <= 4
            or not all(isinstance(n, str) for n in nodes) or len(set(nodes)) != len(nodes)):
        return item
    # Model sometimes declares only the nodes being written, while giving the original
    # target a name explicitly in both initial and evidence. That terminal has no
    # depicted outgoing edge; never invent unknown operation operands or aliases.
    initial = item.get("initial")
    if isinstance(initial, dict) and set(initial) == set(nodes):
        initial = [initial[name] for name in nodes]
        item = {**item, "initial": initial}
    evidence = item.get("evidence")
    if isinstance(initial, list) and len(initial) == len(nodes) and isinstance(evidence, str):
        missing = list(dict.fromkeys(v for v in initial if isinstance(v, str) and v not in nodes))
        if missing and len(nodes) + len(missing) <= 4 and all(
            v.lower() not in {"null", "none", "nil", "undefined"}
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,39}", v)
            and re.search(r"(?<![A-Za-z0-9_])" + re.escape(v) + r"(?![A-Za-z0-9_])", evidence)
            for v in missing
        ):
            nodes = [*nodes, *missing]
            item = {**item, "nodes": nodes, "initial": [*initial, *([None] * len(missing))]}
    indices = {name: i for i, name in enumerate(nodes)}
    def resolve(ref):
        return indices.get(ref, ref) if isinstance(ref, str) else ref
    item = dict(item)
    if isinstance(item.get("initial"), list):
        item["initial"] = [resolve(ref) for ref in item["initial"]]
    if isinstance(item.get("tracks"), list):
        item["tracks"] = [
            {**t, "operations": [
                {k: resolve(v) if k in ("source", "ref") else v for k, v in op.items()}
                if isinstance(op, dict) else op for op in t["operations"]
            ]} if isinstance(t, dict) and isinstance(t.get("operations"), list) else t for t in item["tracks"]
        ]
    return item


def _plain_title(title):
    # Inline emphasis and code delimiters are not part of the displayed title.
    title = re.sub(r"^#{1,6}\s+", "", title.strip())
    title = re.sub(r"\s*\[[^\]]*\]\(#(?:source-|document-unit-|video-time-)[^)]*\)\s*$", "", title)
    return "".join(t.content for t in (heading_parser.parseInline(title)[0].children or [])
                   if t.type in {"text", "code_inline"}).strip()


def _section_anchor(markdown, heading):
    """Turn one explicitly named section into an exact, local body anchor for old readers."""
    if not isinstance(heading, str) or not heading.strip() or len(heading) > 180:
        return None
    lines = markdown.splitlines()
    tokens = heading_parser.parse(markdown)
    headings = [(_plain_title(tokens[i+1].content), i)
                for i, tok in enumerate(tokens) if tok.type == "heading_open" and tok.level == 0]
    name = _plain_title(heading)
    if not name:
        return None
    match = [j for j, (title, _) in enumerate(headings) if title == name]
    if len(match) != 1:
        return None
    j = match[0]
    start = headings[j][1] + 3  # heading_open / inline / heading_close
    end = headings[j+1][1] if j+1 < len(headings) else len(tokens)
    # Place after the explanation, not between an introductory colon and its steps.
    for tok in reversed(tokens[start:end]):
        if tok.type != "paragraph_open" or not tok.map:
            continue
        for line in lines[tok.map[0]:tok.map[1]]:
            anchor = line.strip()[:180]
            if len(anchor) >= 6 and markdown.count(anchor) == 1:
                return anchor
    return None


def _verbatim_evidence(quote, sources):
    """Recover original line breaks/typographic colon or comma, never rewrite words or operators."""
    if any(quote in source for source in sources):
        return quote
    punctuation = {":": "[:：]", "：": "[:：]", ",": "[,，]", "，": "[,，]"}
    parts = re.findall(r"\s+|[^\s]", quote)
    pattern = re.compile("".join(r"\s+" if part.isspace() else punctuation.get(part, re.escape(part))
                                 for part in parts))
    found = set()
    for source in sources:
        for match in pattern.finditer(source):
            original = match.group()
            if len(original) <= 300:
                found.add(original)
            if len(found) > 1:
                return None
    return next(iter(found), None)


def checked_visuals(raw, markdown, sources):
    """Discard bad decoration, never the surrounding note. Quotes must be exact and local."""
    if not isinstance(raw, list) or not raw:
        return []
    sources = tuple(s for s in sources if isinstance(s, str))
    accepted = []
    for item in raw[:2]:
        if isinstance(item, dict) and "section" in item:
            item = dict(item)
            section = item.pop("section")
            if "anchor" not in item or not isinstance(item["anchor"], str) or markdown.count(item["anchor"]) != 1:
                item["anchor"] = _section_anchor(markdown, section)
        try:
            spec = _SPEC.validate_python(_resolve_node_names(item))
        except ValidationError:
            continue
        if (markdown.count(spec.anchor) != 1 or any(v["anchor"] == spec.anchor for v in accepted)
                or not _usable(spec)):
            continue
        quote = _verbatim_evidence(spec.evidence, sources)
        if quote is not None:
            accepted.append({**spec.model_dump(), "evidence": quote})
    return accepted


VISUAL_GUIDANCE = """正文讲解图 visuals：按每个独立难点选择。原材料明确给出①同一对象在不同情境的两种去向（包括转交、路由、自指），或②操作顺序导致指向不同，请在相应正文段后各配一图（最多2张）；只给结论还不够，图要能回答“箭头到哪里/哪一步开始不同”。无这种材料就不配，不虚构动作、不把设备互联。简洁风格也保留适用的图，文字不重复画图。
每图字段 question（具体问题）、section（复制本图对应的小标题文字，不带 # 或来源链接；若正文无小标题，则改给 anchor：从你刚写的正文连续复制6–30字，不是从原材料复制）、evidence（从单条主材料直接复制支撑关系的连续6–300字，不拼接或改写）。按解释对象确定格式，只输出数据：有明确的初态与连续操作时必须用 steps，不能只用 compare 展示两个最终去向；compare 只用于没有操作过程的静态情境。
① kind:"compare", cases:[{label,subject,relation,target},{label,subject,relation,target}]。两组分别是场景、起点、关系、终点。自指示例：若甲终端查的是甲终端自身，写 subject:"甲终端",target:"甲终端"；不要把地址或动作当作起点。不同接收者则分别写出各自真实的起点和终点。
② kind:"steps", nodes:不重名的2–4个节点名, initial:按nodes顺序列出各节点起初所指的节点名或null, tracks:[{label,operations:[{source,ref,mode,label}]}]。节点是被指向的实体，不是字段：用对象名，不要把对象与它的引用字段拆成两个节点。source、ref 使用 nodes 中的原名。mode:"point" 是把 source 指向 ref 本身，"copy" 是把 ref 此刻所指的目标赋给 source。用简短的原操作作label；对比两种顺序时从同一初态给出两条等长轨迹，每条1–4步。未说明或不能推出的关系不添加；正文独立可读。"""
