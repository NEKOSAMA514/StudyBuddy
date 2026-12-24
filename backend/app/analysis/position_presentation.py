"""A narrowly proven reversible presentation of an existing position sentence.

Never edit markdown. This deliberately does not accept arbitrary semantic
paraphrases, conditional comparisons, additional qualifiers, lists or tables.
"""
import re
from itertools import accumulate

from .markdown import heading_parser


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
