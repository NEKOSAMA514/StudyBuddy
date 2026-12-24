"""A narrowly proven reversible presentation of an existing position sentence.

Never edit markdown. This deliberately does not accept arbitrary semantic
paraphrases, conditional comparisons, additional qualifiers, lists or tables.
"""
import re
from itertools import accumulate

from .markdown import heading_parser


_NAME = r"[\u4e00-\u9fffA-Za-z0-9_]{1,24}?"
_CLAUSE = re.compile(rf"(?P<label>{_NAME})(?:(?:在|位于|处于)(?P<reference>{_NAME})(?:的)?(?:正)?"
                     rf"(?P<cardinal>上方|上面|下方|下面|左侧|左边|左方|右侧|右边|右方)|"
                     rf"(?P<proximity>更靠近|更接近|更近于|更远离|更远于)(?P<observer>{_NAME}))"
                     r"[，,](?:并且|并|且)(?P<shape>横向拉长|横向伸长|呈横线|为横线|竖向拉长|竖向伸长|呈竖线|为竖线)[；。]")
_CARDINAL = {"上方":"above", "上面":"above", "下方":"below", "下面":"below", "左侧":"left", "左边":"left", "左方":"left",
             "右侧":"right", "右边":"right", "右方":"right"}


def _parse_position_clause(quote):
    match = _CLAUSE.fullmatch(quote)
    if not match:
        return None
    # A grammatical prefix must never get silently absorbed into an entity
    # or referent label, even when the model's question happens to repeat it.
    if any(re.search(r"不|未|可能|通常|大概|也许|仅|只|若|如果|当|有时|预计|似乎|约|与|和|或者|以及|同时|但是|其中", match[key])
           for key in ("label", "reference", "observer") if match[key]):
        return None
    position = (_CARDINAL[match["cardinal"]] if match["cardinal"] else
                "nearer" if match["proximity"] in {"更靠近", "更接近", "更近于"} else "farther")
    shape = "horizontal" if "横" in match["shape"] else "vertical"
    return ({"label":match["label"], "position":position, "shape":shape, "evidence":quote},
            match["reference"], match["observer"])


def position_note_candidate(plan, markdown, placements):
    """Compile a unique literal position pair only for an existing spatial plan.

    Discovery stays model-led. This merely avoids asking another model to
    copy a pair of relations that can be parsed without semantic inference.
    Ambiguous or differently scoped opportunities retain normal model drawing.
    """
    if plan.get("kind") != "position" or not isinstance(plan.get("question"), str):
        return None
    question = plan["question"]
    if not re.search(r"位置|方位|在哪|哪里|横线|竖线|横向|竖向|形状|靠近|上方|下方|左侧|右侧|远近", question):
        return None
    anchor = plan.get("anchor") or placements.get(plan.get("anchor_ref"))
    if not isinstance(anchor, str) or not anchor or markdown.count(anchor) != 1:
        return None
    at = markdown.index(anchor)
    offsets = list(accumulate(map(len, markdown.splitlines(keepends=True)), initial=0))
    starts = [offsets[t.map[0]] for t in heading_parser.parse(markdown) if t.type == "heading_open" and t.level == 0 and t.map]
    section = markdown[max([p for p in starts if p <= at], default=0):min([p for p in starts if p > at], default=len(markdown))]
    sentences = list(re.finditer(r"[^。！？\r\n]+[。！？]", section))
    pairs = []
    for index, match in enumerate(sentences):
        text = match.group().strip()
        if text.count("；") == 1:
            left, right = text.split("；")
            pairs.append((left+"；", right))
        elif text.endswith("。") and index+1 < len(sentences) and match.end() == sentences[index+1].start():
            pairs.append((text, sentences[index+1].group().strip()))
    candidates = []
    for quotes in pairs:
        parsed = [_parse_position_clause(q) for q in quotes]
        if not all(parsed):
            continue
        items = [p[0] for p in parsed]
        references = {p[1] for p in parsed if p[1]}
        observers = {p[2] for p in parsed if p[2]}
        if (len(references) != 1 or len(observers) > 1 or len({i["position"] for i in items}) != 2
                or len({i["label"] for i in items}) != 2):
            continue
        candidate = {"kind":"position", "anchor":"".join(quotes), "question":"两者的位置与形状有何不同？",
                     "reference":next(iter(references)), "items":items, "evidence_source":"note", "evidence":list(quotes)}
        if observers:
            candidate["observer"] = next(iter(observers))
        if replacement_source(candidate, markdown) == candidate["anchor"]:
            candidates.append(candidate)
    if len(candidates) != 1 or not all(item["label"] in question for item in candidates[0]["items"]):
        return None
    return candidates[0]


def replacement_source(figure, markdown):
    if figure.get("kind") != "position" or figure.get("evidence_source") != "note":
        return None
    items = figure.get("items")
    if not isinstance(items, list) or len(items) != 2:
        return None

    def name(value):
        return re.escape(value) if isinstance(value, str) and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9_]{1,40}", value) else None

    reference, observer = name(figure.get("reference")), name(figure.get("observer"))
    if not reference or figure.get("observer") is not None and not observer:
        return None
    directions = {"above": r"(?:在|位于|处于)" + reference + r"(?:的)?(?:正)?(?:上方|上面)",
                  "below": r"(?:在|位于|处于)" + reference + r"(?:的)?(?:正)?(?:下方|下面)",
                  "left": r"(?:在|位于|处于)" + reference + r"(?:的)?(?:正)?(?:左侧|左边|左方)",
                  "right": r"(?:在|位于|处于)" + reference + r"(?:的)?(?:正)?(?:右侧|右边|右方)"}
    if observer:
        directions.update(nearer=r"(?:更靠近|更接近|更近于)" + observer,
                          farther=r"(?:更远离|更远于)" + observer)
    shapes = {"horizontal": r"(?:横向拉长|横向伸长|呈横线|为横线)",
              "vertical": r"(?:竖向拉长|竖向伸长|呈竖线|为竖线)"}
    clauses = []
    for i, item in enumerate(items):
        label = name(item.get("label"))
        direction, shape = directions.get(item.get("position")), shapes.get(item.get("shape"))
        quote = item.get("evidence")
        if not label or not direction or not shape or not isinstance(quote, str):
            return None
        terminator = "。" if i == len(items)-1 else "[；。]"
        if not re.fullmatch(label + direction + r"[，,](?:并且|并|且)" + shape + terminator, quote):
            return None
        clauses.append(quote)
    source = "".join(clauses)
    if not 6 <= len(source) <= 180 or markdown.count(source) != 1:
        return None
    start = markdown.index(source)
    offsets = list(accumulate(map(len, markdown.splitlines(keepends=True)), initial=0))
    tokens = heading_parser.parse(markdown)
    for index, token in enumerate(tokens):
        if token.type != "paragraph_open" or token.level != 0 or not token.map:
            continue
        left, right = offsets[token.map[0]], offsets[token.map[1]]
        if not left <= start < start+len(source) <= right:
            continue
        prefix = markdown[left:start].rstrip()
        if prefix and prefix[-1] not in "。！？":
            return None  # e.g. attribution/qualification introduced by a colon
        # Frontend can split an actual plain text child without removing any
        # neighboring emphasis, link, math, heading, list or code content.
        inline = tokens[index+1]
        if inline.type == "inline" and any(child.type == "text" and source in child.content for child in inline.children or ()):
            return source
    return None
