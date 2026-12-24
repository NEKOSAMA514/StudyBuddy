"""Optional, source-grounded teaching figures: data only, independent of note validity."""
import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

from .markdown import heading_parser, text_parser
from .scene_visuals import grounded_scene, usable_scene
from .matrix_visuals import matrix_grounded
from .position_visuals import grounded_position
from .position_presentation import replacement_source, position_comparison_source, POSITION_COMPARISON_QUESTION

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Index = Annotated[int, Field(ge=0, le=3, strict=True)]


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class _Placement(_Data):
    question: str = Field(min_length=4, max_length=96)
    anchor: str = Field(min_length=6, max_length=180)


EvidenceText = Annotated[str, StringConstraints(min_length=6, max_length=300)]
Excerpt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Evidence = EvidenceText | Annotated[list[Excerpt], Field(min_length=2, max_length=12)]


class _Figure(_Placement):
    evidence: Evidence
    evidence_source: Literal["material", "note"] = "material"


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


class _Flow(_Figure):
    kind: Literal["flow"]
    stages: list[Short] = Field(min_length=3, max_length=6)


class _Bar(_Data):
    label: Short
    value: Annotated[float, Field(allow_inf_nan=False, strict=True)]


class _Bars(_Figure):
    kind: Literal["bars"]
    unit: Short
    series: list[_Bar] = Field(min_length=2, max_length=6)


class _Edge(_Data):
    source: Short
    target: Short
    label: Short
    evidence: str = Field(min_length=3, max_length=300)


class _InterpretationEdge(_Edge):
    evidence: Evidence
    evidence_source: Literal["material", "note"] = "material"


class _Graph(_Figure):
    kind: Literal["graph"]
    nodes: list[Short] = Field(min_length=2, max_length=8)
    edges: list[_Edge] = Field(min_length=1, max_length=12)


class _Interpretation(_Placement):
    kind: Literal["interpretation"]
    nodes: list[Short] = Field(min_length=2, max_length=8)
    edges: list[_InterpretationEdge] = Field(min_length=1, max_length=12)


class _Frame(_Data):
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96)]
    evidence: str = Field(min_length=3, max_length=300)
    states: list[Short | None] = Field(min_length=1, max_length=5)


class _Scene(_Figure):
    kind: Literal["scene"]
    entities: list[Short] = Field(min_length=1, max_length=5)
    frames: list[_Frame] = Field(min_length=2, max_length=5)


class _TrajectoryPoint(_Data):
    phase: Short
    label: Short
    move: Literal["start", "up", "down", "flat"]
    status: Literal["observed", "goal"]
    evidence: str = Field(min_length=3, max_length=300)


class _Trajectory(_Figure):
    kind: Literal["trajectory"]
    mode: Literal["process", "trend"]
    axis: Short
    points: list[_TrajectoryPoint] = Field(min_length=2, max_length=6)


class _MatrixOperation(_Data):
    mode: Literal["preserve", "collapse_rows", "collapse_columns"]
    label: Short
    evidence: str = Field(min_length=6, max_length=300)


class _Matrix(_Figure):
    kind: Literal["matrix"]
    input: Short
    rows: int = Field(ge=2, le=100000)
    columns: int = Field(ge=2, le=100000)
    operations: list[_MatrixOperation] = Field(min_length=1, max_length=2)


class _RelativeItem(_Data):
    label: Short
    position: Literal["above", "below", "left", "right", "nearer", "farther", "near", "away"]
    shape: Literal["horizontal", "vertical", "cluster", "unspecified"]
    evidence: str = Field(min_length=6, max_length=300)


class _PositionPresentation(_Data):
    mode: Literal["replace", "compare"]
    source: str = Field(min_length=6, max_length=180)


class _RelativePosition(_Figure):
    kind: Literal["position"]
    reference: Short
    observer: Short | None = None
    items: list[_RelativeItem] = Field(min_length=2, max_length=4)
    presentation: _PositionPresentation | None = None


_SPEC = TypeAdapter(Annotated[_Compare | _Steps | _Flow | _Bars | _Graph | _Scene | _Interpretation | _Trajectory | _Matrix | _RelativePosition, Field(discriminator="kind")])


def _usable(spec):
    if isinstance(spec, _RelativePosition):
        return len({i.position for i in spec.items}) >= 2
    if isinstance(spec, _Matrix):
        return (len({op.mode for op in spec.operations}) == len(spec.operations)
                and any(op.mode != "preserve" for op in spec.operations))
    if isinstance(spec, _Trajectory):
        points = spec.points
        if (points[0].status != "observed" or points[0].move != "start"
                or any(p.move == "start" for p in points[1:])
                or any(p.status == "goal" for p in points[:-1])
                or len({(p.label, p.evidence) for p in points}) != len(points)):
            return False
        if spec.mode == "process":
            # A process is ordered but does not assert that anything rises,
            # falls, or has a numerical/ordinal value.
            return all(p.move == "flat" for p in points[1:])
        # A real observed trend can move steadily or reverse, but an aspiration
        # alone is not evidence of movement.
        return any(p.status == "observed" and p.move in {"up", "down"} for p in points)
    if isinstance(spec, _Scene):
        return usable_scene(spec)
    if isinstance(spec, _Compare):
        a, b = spec.cases
        return a.label != b.label and (a.subject, a.target, a.relation) != (b.subject, b.target, b.relation)
    if isinstance(spec, _Flow):
        return len(set(spec.stages)) == len(spec.stages)
    if isinstance(spec, _Bars):
        return (len({point.label for point in spec.series}) == len(spec.series)
                and any(point.value != 0 for point in spec.series))
    if isinstance(spec, (_Graph, _Interpretation)):
        nodes = set(spec.nodes)
        edges = {(e.source, e.target) for e in spec.edges}
        if (len(nodes) != len(spec.nodes) or len(edges) != len(spec.edges)
                or any(s == t or s not in nodes or t not in nodes for s, t in edges)):
            return False
        # Disjoint mini-diagrams need separate questions, not a single graph.
        seen = {spec.nodes[0]}
        while True:
            reached = seen | {t for s, t in edges if s in seen} | {s for s, t in edges if t in seen}
            if reached == seen:
                return seen == nodes
            seen = reached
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
        if tok.type not in {"paragraph_open", "table_open", "fence", "code_block"} or not tok.map:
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


def _exact_evidence(quote, sources):
    """Note citations do not inherit the OCR punctuation/whitespace repair."""
    return quote if isinstance(quote, str) and any(quote in source for source in sources) else None


def evidence_segments(quote):
    return quote if isinstance(quote, list) else [quote]


def exact_note_evidence(quote, sources):
    """Validate every excerpt independently; never claim a synthetic concatenation."""
    if isinstance(quote, list):
        if (not 2 <= len(quote) <= 12 or any(not isinstance(q, str) or not 1 <= len(q) <= 300 or not q.strip() for q in quote)
                or sum(map(len, quote)) < 6 or len(set(quote)) != len(quote)):
            return None
        return quote if all(_exact_evidence(q, sources) for q in quote) else None
    return _exact_evidence(quote, sources)


def note_evidence_passages(markdown):
    """Reader-visible text and exact continuous Markdown ranges.

    Plain visible blocks omit formatting, links' destinations and hidden tokens.
    In addition, safe adjacent source blocks retain their original line breaks,
    formatting and list markers. Never synthesize a quote by skipping content.
    """
    lines = markdown.splitlines(keepends=True)
    passages = []
    environment = {}
    tokens = text_parser.parse(markdown, environment)
    hidden_ranges = [ref["map"] for ref in (*environment.get("references", {}).values(),
                     *environment.get("duplicate_refs", ())) if ref.get("map")]
    raw_ranges = []
    allowed_blocks = {"paragraph_open", "paragraph_close", "heading_open", "heading_close",
                      "ordered_list_open", "ordered_list_close", "bullet_list_open", "bullet_list_close",
                      "blockquote_open", "blockquote_close", "list_item_open", "list_item_close", "inline"}
    allowed_inline = {"text", "softbreak", "hardbreak", "code_inline", "em_open", "em_close",
                      "strong_open", "strong_close", "s_open", "s_close", "math_inline", "math_inline_double"}
    for i, token in enumerate(tokens):
        if token.type in allowed_blocks and token.level == 0 and token.map and token.nesting == 1:
            end = next((j for j in range(i + 1, len(tokens))
                        if tokens[j].type == token.type.replace("_open", "_close") and tokens[j].level == 0), i)
            if end > i and all(t.type in allowed_blocks and (t.type != "inline" or
                    all(c.type in allowed_inline for c in (t.children or ()))) for t in tokens[i+1:end]):
                raw_ranges.append(tuple(token.map))
        if token.type in {"fence", "code_block", "math_block"}:
            value = token.content.rstrip("\n")
            if token.type == "math_block":
                value = token.markup + value + token.markup
            if value.strip():
                passages.append(value)
        elif token.type == "table_open" and token.map:
            raw = "".join(lines[token.map[0]:token.map[1]]).strip()
            end = next((j for j in range(i + 1, len(tokens)) if tokens[j].type == "table_close"), i)
            cells = [t for t in tokens[i+1:end] if t.type == "inline"]
            # A table containing link destinations, hidden tags, images or surplus
            # cells is not safe to expose as raw evidence; its visible cells still are.
            rows = [line.strip() for line in raw.splitlines()]
            width = rows[0].count("|") if rows else 0
            if (rows and all(line.startswith("|") and line.endswith("|") and line.count("|") == width
                             for line in rows) and len(cells) == (len(rows) - 1) * (width - 1)
                    and all(all(c.type == "text" for c in (t.children or ())) for t in cells)):
                passages.append(raw)
                if token.level == 0:
                    raw_ranges.append(tuple(token.map))
        elif token.type == "inline":
            parts = []
            def flush():
                value = "".join(parts).strip()
                if value:
                    passages.append(value)
                parts.clear()
            for child in token.children or ():
                if child.type in {"text", "code_inline"}:
                    parts.append(child.content)
                elif child.type in {"math_inline", "math_inline_double"}:
                    parts.append(child.markup + child.content + child.markup)
                elif child.type in {"softbreak", "hardbreak"}:
                    parts.append("\n")
                elif child.type in {"image", "html_inline"}:
                    flush()
            flush()
    # A block quote can include several adjacent Markdown blocks. The only
    # allowable gaps between safe ranges are actual blank lines. This excludes
    # comments, references, and all other skipped source lines. O(number of
    # blocks), not a quadratic enumeration of every possible quote.
    start = end = None
    for left, right in raw_ranges:
        if any(left < stop and start_line < right for start_line, stop in hidden_ranges):
            continue
        raw = "".join(lines[left:right]).strip()
        if raw:
            passages.append(raw)
        if start is not None and left >= end and not "".join(lines[end:left]).strip():
            end = right
        else:
            if start is not None:
                passages.append("".join(lines[start:end]).strip())
            start, end = left, right
    if start is not None:
        passages.append("".join(lines[start:end]).strip())
    return tuple(dict.fromkeys(passages))


def note_visual_evidence_present(visual, passages):
    """Check only note provenance when moving an already validated figure."""
    if visual.get("kind") == "interpretation":
        return all(edge.get("evidence_source") != "note" or exact_note_evidence(edge["evidence"], passages)
                   for edge in visual["edges"])
    return visual.get("evidence_source") != "note" or bool(exact_note_evidence(visual["evidence"], passages))


def _literal(text, *, start_boundary=True):
    """Match an exact label while allowing OCR whitespace and guarding Latin tokens."""
    pattern = r"\s+".join(re.escape(part) for part in text.split())
    if start_boundary and text[0].isascii() and text[0].isalnum():
        pattern = r"(?<![A-Za-z0-9_])" + pattern
    if text[-1].isascii() and text[-1].isalnum():
        pattern += r"(?![A-Za-z0-9_])"
    return pattern


# Word order alone is not evidence of a process: require transition language or
# explicit arrows between successive quoted stages.
_TRANSITION = re.compile(
    r"[-=]+>|[→⇒➜⟶]|然后|随后|接着|再(?:进行|执行|到|次)?|之后|接下来|最后|最终|下一步|"
    r"\b(?:then|next|after(?:wards)?|finally|followed by|proceeds? to)\b",
    re.IGNORECASE,
)


def _grounded_flow(spec, quote, *, ordinal_offset=0):
    end = 0
    for index, stage in enumerate(spec.stages):
        match = re.search(_literal(stage), quote[end:])
        if not match:
            return False
        start = end + match.start()
        if index:
            gap = quote[end:start]
            if len(re.findall(r"[-=]+>|[→⇒➜⟶]", gap)) > 1:
                return False  # do not omit an explicit intervening stage
            if not (_TRANSITION.search(gap)
                    or re.search(r"(?:^|[\s；;。])\(?%d[.)、：:]" % (index + 1 + ordinal_offset), gap)):
                return False
        end += match.end()
    return True


_NUMBER = r"(?P<number>[+\-−＋－]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+\-−＋－]?\d+)?)"


def _number_value(number):
    """Preserve the sign of printed/OCR mathematical minus, including full-width signs."""
    return float(number.translate(str.maketrans({"−": "-", "－": "-", "＋": "+"})))


def _table_bars(spec, quote):
    """A complete rectangular Markdown table can bind categories by column or row, never proximity."""
    lines = [line.strip() for line in quote.strip().splitlines()]
    # A verbatim quote may include the introductory sentence, but never merge separate tables.
    table = [i for i, line in enumerate(lines) if line.startswith("|") and line.endswith("|")]
    if len(table) < 3 or table[-1] - table[0] + 1 != len(table):
        return False
    lines = lines[table[0]:table[-1]+1]
    if any("\\|" in line for line in lines):
        return False
    rows = [[cell.strip() for cell in line[1:-1].split("|")] for line in lines]
    header, rule, *data = rows
    if (len(header) < 2 or any(len(row) != len(header) for row in rows)
            or not all(re.fullmatch(r":?-{3,}:?", c) for c in rule)):
        return False
    def has_unit(cell):
        # No conversion: accept only an explicitly declared unit, including Metric/unit and Metric (unit).
        return (cell == spec.unit or cell.endswith("/" + spec.unit)
                or cell.endswith("(" + spec.unit + ")") or cell.endswith("（" + spec.unit + "）"))
    def agrees(labels, values):
        if len(set(labels)) != len(labels):
            return False
        columns = dict(zip(labels, values))
        return all(re.fullmatch(_NUMBER, columns.get(p.label, "")) and
                   math.isfinite(_number_value(columns[p.label])) and _number_value(columns[p.label]) == p.value
                   for p in spec.series)
    candidates = [(header[1:], row[1:]) for row in data if has_unit(row[0])]
    candidates.extend(([r[0] for r in data], [r[i] for r in data])
                      for i, h in enumerate(header[1:], 1) if has_unit(h))
    return len(candidates) == 1 and agrees(*candidates[0])


def _grounded_bars(spec, quote):
    if "|" in quote and "\n" in quote:
        return _table_bars(spec, quote)
    # A label and its value must occur together, not merely somewhere in the
    # quote. Accept explicitly repeated units, or a declared common unit on
    # unadorned values; a different explicit unit must never be discarded.
    unit = _literal(spec.unit, start_boundary=False)
    shared = re.search(r"(?:单位|unit)\s*[:：]\s*" + unit
                       + r"(?=\s*[,，;；。)）\n]|\s*\.(?!\d)|\s*$)", quote, re.IGNORECASE)
    for point in spec.series:
        prefix = _literal(point.label) + r"\s*(?:[:：=]|为|是|达(?:到)?|约|\|)?\s*"
        suffix = r"(?=\s*[,，;；。)）\n|]|\s*\.(?!\d)|\s*$)"
        if len(list(re.finditer(prefix + _NUMBER, quote))) != 1:
            return False  # ambiguous repeated label/value pair
        explicit = re.compile(prefix + _NUMBER + r"\s*" + unit + suffix)
        matches = list(explicit.finditer(quote))
        if shared:
            bare = re.compile(prefix + _NUMBER + suffix)
            matches.extend(bare.finditer(quote))
        if len(matches) != 1:
            return False
        try:
            value = _number_value(matches[0].group("number"))
        except ValueError:
            return False
        if not math.isfinite(value) or value != point.value:
            return False
    return True


_COORDINATE = r"(?:[,，、/]|\b(?:and|or)\b|以及|或者|或|和|与|及)"
_EXAMPLE = r"(?:\s*[（(]\s*(?:如|例如|比如|e\.g\.|such as)\s*[^()（）\n]+[）)])?"


def _directed_edge(edge, nodes, quote, *, allow_additive=True):
    """Require a literal source / relation / target clause, including explicit coordinated lists.

    Other labels merely appearing in the same sentence aren't proof of a relation.
    Coordinated subjects/objects and bracketed examples may intervene, but arbitrary
    modifiers, omitted steps, opposite direction, or negation cannot be silently skipped.
    """
    peers = [n for n in nodes if n not in (edge.source, edge.target)]
    peer = "(?:" + "|".join(_literal(n) for n in sorted(peers, key=len, reverse=True)) + ")" if peers else None
    between_subjects = rf"(?:\s*{_COORDINATE}\s*{peer})*" if peer else ""
    between_objects = rf"(?:{peer}{_EXAMPLE}\s*{_COORDINATE}\s*)*" if peer else ""
    subject = _literal(edge.source) + between_subjects + r"\s*"
    predicate = _literal(edge.label) + r"\s*[:：]?\s*" + between_objects + _literal(edge.target)
    if re.search(subject + predicate, quote):
        return True
    # Additive "也" does not change the explicitly qualified classification.
    # Never discard the modal "可" or any condition, such as "有时".
    if allow_additive and edge.label == "可分为" and re.search(subject + r"也\s*" + predicate, quote):
        return True
    # A literal bracketed example is its own relation, not a class member of
    # some earlier parent category. Avoid matching the suffix of another
    # explicitly named node, e.g. 混合物 inside 气态混合物.
    if edge.label in {"如", "例如", "比如", "e.g.", "such as"}:
        example = _literal(edge.source)
        for peer in nodes:
            if peer != edge.source and peer.endswith(edge.source):
                prefix = peer[:-len(edge.source)]
                example = r"(?<!" + re.escape(prefix) + ")" + example
        if re.search(example + r"\s*[（(]\s*" + _literal(edge.label) + r"\s*"
                     + between_objects + _literal(edge.target) + r"\s*[）)]", quote):
            return True
    # "A 是造成 B、C 等…的根本原因" is an explicit causal clause, not a
    # weakened assertion. The grammatical copula may be omitted from the arrow
    # label, but qualifiers like "不是" and "不一定是" must never be skipped.
    if edge.label in {"造成", "导致", "引起", "产生", "形成", "促使"}:
        return bool(re.search(subject + r"是\s*" + predicate
                              + r"[^。！？!?;；\n]*?的(?:根本|直接|主要|重要|唯一)?原因(?=[。！；;，,\s]|$)", quote))
    return False


def _grounded_graph(spec, quote, verbatim=_verbatim_evidence):
    originals = []
    for edge in spec.edges:
        original = verbatim(edge.evidence, evidence_segments(quote))
        if original is None:
            return None
        originals.append(original)
    invalid = [(edge, original) for edge, original in zip(spec.edges, originals)
               if not _directed_edge(edge, spec.nodes, original)]
    if invalid:
        # A model may use an entity noun for an outcome (e.g. 压力) where the
        # material explicitly names the positive state (e.g. 具有压力). Restore
        # the literal state, never invent a paraphrase or strip a negative.
        # All edges, including those involving the renamed node, must still pass.
        names = {}
        for edge, original in invalid:
            match = re.findall(r"(?:具有|拥有|含有|存在|有)" + _literal(edge.target), original)
            candidates = {value for value in match if len(value) <= 40}
            if len(candidates) > 1:
                return None
            if candidates:
                restored = next(iter(candidates))
                if edge.target in names and names[edge.target] != restored:
                    return None
                names[edge.target] = restored
        if names:
            nodes = [names.get(node, node) for node in spec.nodes]
            edges = [edge.model_copy(update={"source": names.get(edge.source, edge.source),
                                             "target": names.get(edge.target, edge.target)}) for edge in spec.edges]
            spec = spec.model_copy(update={"nodes": nodes, "edges": edges})
        # A shortened classification arrow must not upgrade an optional class
        # relation to an unconditional one. Only recover a literal, affirmative
        # modal phrase when the same source/target clause confirms it uniquely.
        # Uncertain and negative forms are never eligible for this recovery.
        edges = []
        for edge, original in zip(spec.edges, originals):
            if edge.label == "分为" and not _directed_edge(edge, spec.nodes, original):
                candidates = [edge.model_copy(update={"label": prefix + edge.label})
                              for prefix in ("也可", "可", "也可以", "可以", "也能", "能")]
                matching = [candidate for candidate in candidates
                            if _directed_edge(candidate, spec.nodes, original, allow_additive=False)]
                conflicting = any(_directed_edge(edge.model_copy(update={"label": prefix + edge.label}),
                                                  spec.nodes, original)
                                  for prefix in ("不", "不可", "不可以", "不能", "不一定", "不一定可",
                                                 "有时", "有时可", "有时也可", "可能"))
                if len(matching) != 1 or conflicting:
                    return None
                edge = matching[0]
            edges.append(edge)
        spec = spec.model_copy(update={"edges": edges})
    if not _usable(spec) or any(not _directed_edge(edge, spec.nodes, original)
                                for edge, original in zip(spec.edges, originals)):
        return None
    return spec, originals


def _grounded_payload(spec, quote):
    if isinstance(spec, _RelativePosition):
        return grounded_position(spec, quote)
    if isinstance(spec, _Matrix):
        return matrix_grounded(spec, quote)
    if isinstance(spec, _Trajectory):
        # Each point is a literal excerpt of one original passage. Display
        # labels must also be literal; semantic review checks the shared axis,
        # chronology, direction, and distinction between observation and goal.
        return all(any(p.evidence in part for part in evidence_segments(quote))
                   and p.label in p.evidence and re.search(_literal(p.label), p.evidence)
                   for p in spec.points)
    if isinstance(spec, _Flow):
        if isinstance(quote, list):
            # Each transition must appear explicitly inside one excerpt; a gap
            # between excerpts is not itself a transition.
            return all(any(_grounded_flow(spec.model_copy(update={"stages": [a, b]}), part, ordinal_offset=i)
                           for part in quote) for i, (a, b) in enumerate(zip(spec.stages, spec.stages[1:])))
        return _grounded_flow(spec, quote)
    if isinstance(spec, _Bars):
        if isinstance(quote, list):
            for point in spec.series:
                matches = [part for part in quote if _grounded_bars(
                    spec.model_copy(update={"series": [point]}), part)]
                if len(matches) != 1:
                    return False
                # No conflicting value or unit for the same literal category.
                if any(part not in matches and re.search(_literal(point.label) + r"\s*(?:[:：=]|为|是|约|达(?:到)?|\|)?\s*" + _NUMBER, part)
                       for part in quote):
                    return False
            return True
        return _grounded_bars(spec, quote)
    return True


def checked_visuals(raw, markdown, sources, *, note_passages=None):
    """Discard bad decoration, never the surrounding note. Quotes must be exact and local."""
    if not isinstance(raw, list) or not raw:
        return []
    sources = tuple(s for s in sources if isinstance(s, str))
    note_passages = note_evidence_passages(markdown) if note_passages is None else tuple(note_passages)
    lines = markdown.splitlines(keepends=True)
    from itertools import accumulate
    offsets = list(accumulate(map(len, lines), initial=0))
    spans = [(offsets[tok.map[0]], offsets[tok.map[1]])
             for tok in heading_parser.parse(markdown) if tok.level == 0 and tok.map and tok.type in
             {"paragraph_open", "ordered_list_open", "bullet_list_open", "table_open", "blockquote_open", "fence", "code_block"}]
    def renderable(anchor):
        if not isinstance(anchor, str) or markdown.count(anchor) != 1:
            return False
        pos = markdown.index(anchor)
        return any(left <= pos and pos + len(anchor) <= right for left, right in spans)
    accepted = []
    for index, item in enumerate(raw):
        if index >= 2 and not (isinstance(item, dict) and item.get("kind") == "drawing"):
            continue  # Preserve the legacy optional-layout contract.
        if isinstance(item, dict) and item.get("kind") == "drawing":
            from .model_drawing import checked_svg
            anchor, quote, question = (item.get(key) for key in ("anchor", "evidence", "question"))
            if (item.get("evidence_source") == "note" and isinstance(anchor, str) and 6 <= len(anchor) <= 180
                    and renderable(anchor) and not any(v["anchor"] == anchor for v in accepted)
                    and isinstance(question, str) and 2 <= len(question.strip()) <= 96
                    and isinstance(quote, str) and 6 <= len(quote.strip()) <= 300
                    and _exact_evidence(quote, note_passages) and (svg := checked_svg(item.get("svg")))):
                accepted.append({"kind":"drawing", "question":question.strip(), "anchor":anchor,
                                 "evidence_source":"note", "evidence":quote, "svg":svg})
            continue
        if isinstance(item, dict) and "section" in item:
            item = dict(item)
            section = item.pop("section")
            if not renderable(item.get("anchor")):
                item["anchor"] = _section_anchor(markdown, section)
        try:
            spec = _SPEC.validate_python(_resolve_node_names(item))
        except ValidationError:
            continue
        if (not renderable(spec.anchor) or any(v["anchor"] == spec.anchor for v in accepted)
                or not _usable(spec)):
            continue
        if isinstance(spec, _Interpretation):
            # Each edge has its own original quote; never join independent passages.
            # This is structural/source verification, not semantic approval. New
            # interpretations must additionally pass the independent model review.
            if all(exact_note_evidence(edge.evidence, note_passages) if edge.evidence_source == "note"
                   else _exact_evidence(edge.evidence, sources) for edge in spec.edges):
                accepted.append(spec.model_dump(exclude_defaults=True))
            continue
        note_source = spec.evidence_source == "note"
        verbatim = _exact_evidence if note_source else _verbatim_evidence
        if isinstance(spec, (_Trajectory, _Matrix, _RelativePosition)):
            # Trajectories may integrate separated excerpts; no punctuation
            # repair or synthesis, for either note or material provenance.
            quote = exact_note_evidence(spec.evidence, note_passages if note_source else sources)
        else:
            quote = (exact_note_evidence(spec.evidence, note_passages) if note_source else
                     verbatim(spec.evidence, sources) if isinstance(spec.evidence, str) else None)
        if quote is not None and _grounded_payload(spec, quote):
            value = {**spec.model_dump(exclude_defaults=True), "evidence": quote}
            if isinstance(spec, _RelativePosition) and spec.presentation is not None:
                expected = (replacement_source(value, markdown) if spec.presentation.mode == "replace"
                            else position_comparison_source(value, markdown) if spec.question == POSITION_COMPARISON_QUESTION else None)
                if spec.presentation.source != spec.anchor or expected != spec.anchor:
                    continue  # malformed/stale replacement must not become a duplicate appendix
            if isinstance(spec, _Graph):
                grounded = _grounded_graph(spec, quote, verbatim)
                if grounded is None:
                    continue
                resolved, originals = grounded
                value = {**resolved.model_dump(exclude_defaults=True), "evidence": quote}
                for edge, original in zip(value["edges"], originals):
                    edge["evidence"] = original
            if isinstance(spec, _Scene):
                originals = grounded_scene(spec, quote, verbatim)
                if originals is None:
                    continue
                for frame, original in zip(value["frames"], originals):
                    frame["evidence"] = original
            accepted.append(value)
    return accepted


VISUAL_GUIDANCE = """正文生成完成后，独立请求可选讲解图。只为正文中最值得可视化的问题选择图形：同一实体随条件改变用 scene；同一初态的赋值轨迹用 steps；非线性影响用 graph。先问删除图后会更难看清什么，再选表达。不重复正文，不编造实例、设备、数据、关系或阶段。
每图提供 question（读者的问题，4–96 字）、section（对应正文唯一小标题的显示文字，不带 # 或来源链接）或 anchor（正文独一无二的原样文字，6–180 字）、evidence（原始材料的一段原文，或已完成笔记可见正文的一段字符串或2–12段字符串数组，每段非空、最多300字，合计至少6字，不拼接不改写）。引用笔记须写 evidence_source:"note"，不要求引文同时存在于原材料；引用材料则省略该字段。以下“原文”均指所选证据原文。compare 仅用于没有实际操作过程的静态情境；steps 用于有明确初态和逐步操作的状态变化。
① kind:"compare", cases:[{label,subject,relation,target},{label,subject,relation,target}]。两组分别是场景、起点、关系、终点。自指示例：若甲终端查的是甲终端自身，写 subject:"甲终端",target:"甲终端"；不要把地址或动作当作起点。不同接收者则分别写出各自真实的起点和终点。
② kind:"steps", nodes:不重名的2–4个节点名, initial:按nodes顺序列出各节点起初所指的节点名或null, tracks:[{label,operations:[{source,ref,mode,label}]}]。节点是被指向的实体，不是字段：用对象名，不要把对象与它的引用字段拆成两个节点。source、ref 使用 nodes 中的原名。mode:"point" 是把 source 指向 ref 本身，"copy" 是把 ref 此刻所指的目标赋给 source。用简短的原操作作label；对比两种顺序时从同一初态给出两条等长轨迹，每条1–4步。未说明或不能推出的关系不添加；正文独立可读。"""


VISUAL_GUIDANCE += """
本次为正文完成后的独立可选图解请求，只返回 JSON 对象 {"visuals":[...]}；最多两张，没有合适图解时返回 {"visuals":[]}。笔记正文可同时用于定位插入处和提供独立证据；不得引用隐藏标记、被删除的段落或其他图。保留上述 compare、steps，另支持：
· kind:"flow", stages:["阶段一","阶段二","阶段三"]：3–6 个不同的简短阶段，按证据原文的实际连续先后顺序逐字选取；每对相邻阶段均需在某段证据原文中有明确箭头、先后词或编号证明顺序。普通并列清单不画流程。
· kind:"bars", unit:"共同单位", series:[{"label":"类别甲","value":12},{"label":"类别乙","value":8}]：2–6 个不同类别，一个类别对应一个原文明确的有限数值，至少一个非零，允许正负数；value 为 JSON 数字，不得写字符串，不得估算、换算、补零、混用量纲、改变正负号或错配数值。每个类别及其紧邻的数字和相同单位必须出现在某一段 evidence 中（或原文明示共同单位的无单位数值），使用原文中的准确标签与单位；证据无明确数字或对应关系则不要画。
对 Markdown 表格，若行或列共用单位，evidence 须逐字复制完整小表（包含栏目、分隔行、数据行）；label 与 unit 照抄原表，不自行美化单位或化学式，数值逐格对应。
对于 sources 中可完整支撑本图的短材料（6–300 字），优先只给 source_ref（原样填写 R 编号），程序会逐字显示那一条原始材料，无须重抄。长材料仍给 evidence（逐字摘取连续文字）。笔记证据直接给 evidence_source:"note" 与逐字 evidence，无须 R 编号；可跨段、跨章逐段原样引用，不把分散文字拼接成一句。只选能支持图中关键区别的证据。
每张图必须有真实证据，优先正文实有的唯一 section 或原样 anchor，不修改正文。
"""


VISUAL_GUIDANCE += """
· kind:"graph"，nodes:["原文节点甲","原文节点乙",...]（2–8 个不同节点），edges:[{source,target,label,evidence},...]（1–12 条方向关系）。适合非线性分支、汇合、分类、依赖或循环；不强制固定节点数和布局。source/target 必须是 nodes 中的原文名称，label 为原文中的实际连接词或箭头，保留必要限定和否定；每条 edge.evidence 是图的 evidence 某一段内的原文，单字符串时缺省可继承整段；必须明确支持该边的方向及关系。可引用同一句并列分类作为多条不同边的依据，如“甲包括乙、丙”支持两条“包括”边，nodes 需含甲乙丙；括号内举例不要当成分类。原文明确给出下一层实例或汇合后的关系、且能增进理解时优先展开；并列关系不必强凑深度。节点用完整的原文状态表达，保留动词、条件与否定。不可只根据三个词都出现就建边，不要跨句拼接、漏掉关系词前的限定，不能有自环、孤立节点或重复方向边。普通连续顺序用 flow；同一实体在条件切换时改变状态用 scene；compare 只对照两个不同起点或目标的静态关系；数表默认不画。
"""

VISUAL_GUIDANCE += """
- kind:"scene", entities:["原文实体",...], frames:[{label,evidence,states:["原文状态",null,...]},...]。适用于同一组实体在阶段或明确条件下真正改变状态的机制，不限学科。1–5 个稳定实体、2–5 帧，states 固定与 entities 一一对应；未明确说明用 null，不推断。每帧 label 为 evidence 开头的明确顺序词（如“初始”“随后”“最后”“实验前”“实验后”“第一步”），或全部为明确条件原词（如“对…反应”“当…时”），条件与时间顺序不可混用。各帧 evidence 为总 evidence 所列段落中按顺序、不重叠的完整原句片段；每个非空状态必须是同一片段中“实体:状态”“实体为状态”“实体+状态”“对实体+状态”这类明确、独立的原文分句，可呈现原文明确的前置动作（如“升高温度”），保留完整动作、条件和否定，不能从其他实体或其他阶段借状态。相邻帧至少一实体两个已知状态不同；只列流程、定义、静态关系或无法核对状态时不用 scene。
"""

VISUAL_GUIDANCE += """
- kind:"trajectory", mode:"process"|"trend", axis, points:[{phase,label,move,status,evidence},...]（2–6 点）。同一维度的有源阶段或定性变化：process 仅表达有据的经历/发展顺序，首点 "start"，后续一律 "flat"，不暗示高低；trend 首点 "start"，后续 "up"|"down"|"flat" 相对前点表示定性趋势，实际观察必须至少一次升降，允许持续同向或转折，不虚构数值、比例或时间间隔。首点 status:"observed"，可选末尾 "goal" 只表示未实现意向，不计为实际趋势。phase 可连续复用，label 照录原文，各点 evidence 必须出现于总 evidence 的单个原文片段内，原始材料或可见笔记可用多段独立引文，不拼接。顺序、变化方向、目标归属均须有上下文依据；不同对象、地区、单位或孤立事实不能当作连续趋势。只罗列事件而不能提供理解价值时省略。
"""
