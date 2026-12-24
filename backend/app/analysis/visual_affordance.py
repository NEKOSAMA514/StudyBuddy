"""Choose a concrete reader affordance only for an already nominated question."""
import re
from .position_visuals import position_question_plan

# Match an actual write to a pointer field, rather than an arrow in a diagram,
# equality/pseudocode comparison or the incidental mention of list/graph theory.
_NEXT_WRITE = re.compile(
    r"(?<![\w.])([A-Za-z_]\w*)\s*(?:\.|->)\s*next\s*(?<![=!])=(?!=)\s*"
    r"([A-Za-z_]\w*)(?:\s*(?:\.|->)\s*(next))?", re.ASCII)
_HEAD = re.compile(r"(?m)^#{1,6}\s+.+$")


def choose_affordance(plan, markdown, placements):
    """A copied pointer and a write to its source can differ by execution order.

    Never create an opportunity or invent any pointer state. This only routes an
    existing question to the executable steps renderer; the model still draws
    it and every original evidence, schema and reading-value check still runs.
    """
    positioned = position_question_plan(plan, markdown, placements)
    if positioned is not plan:
        return positioned
    if plan["kind"] not in {"graph", "interpretation"}:
        return plan
    q = plan["question"]
    if not re.search(r"顺序|次序|顺逆|颠倒|先.{0,15}[后再]|先.{0,15}先|order|revers", q, re.I):
        return plan
    if not re.search(r"指针|后继|前驱|自指|断链|链表|\.next|->next|pointer|successor", q, re.I):
        return plan
    anchor = plan.get("anchor") or placements.get(plan.get("anchor_ref"), "")
    if not anchor or markdown.count(anchor) != 1:
        return plan
    at = markdown.index(anchor)
    bounds = [h.start() for h in _HEAD.finditer(markdown)]
    section = markdown[max([h for h in bounds if h <= at], default=0):
                       min([h for h in bounds if h > at], default=len(markdown))]
    writes = set(_NEXT_WRITE.findall(section))
    # dst.next = src.next; src.next = dst: reversing these changes a
    # subsequent read without requiring invented variable values.
    if any(dst != src and (src, dst, "") in writes for dst, src, field in writes if field):
        return {**plan, "kind": "steps"}
    return plan
