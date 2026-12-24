"""Evidence-bound relative positions, with no invented distance or projection."""
import re


def position_reference_repair(row):
    """Use the unique *literal* directional reference, not an inferred synonym.

    This is a candidate repair only. The ordinary structural/evidence gates
    and independent factual review must still verify the complete figure.
    We never merge different names into one reference or retitle a claim about
    the old reference as if they were proven aliases.
    """
    if not isinstance(row, dict) or row.get("kind") != "position" or not isinstance(row.get("items"),list):
        return None
    endings = {"above":r"(?:正)?(?:上方|上面)", "below":r"(?:正)?(?:下方|下面)",
               "left":r"(?:正)?(?:左侧|左边|左方)", "right":r"(?:正)?(?:右侧|右边|右方)"}
    references = set()
    for item in row["items"]:
        if not isinstance(item,dict):
            return None
        direction = item.get("position")
        if direction not in endings:
            continue
        label, quote = item.get("label"), item.get("evidence")
        if not isinstance(label,str) or not label or not isinstance(quote,str):
            return None
        # Only recover an explicitly named referent in the very clause naming
        # this item: no adjective expansion, inference, or adjacent sentence.
        pattern = re.escape(label) + r"\s*(?:在|位于|处于)\s*([\u4e00-\u9fffA-Za-z0-9_]{1,20}?)(?:的)?" + endings[direction] + r"(?=[，。；、,.;\s]|$)"
        found = set(re.findall(pattern,quote))
        if len(found) != 1:
            return None
        original = next(iter(found))
        if re.search(r"和|或者|或是|以及|与|及其|同时|并", original):
            return None
        if re.search(r"不对|错误|并非|不是|不在|\b(?:not|wrong|incorrect|never)\b",quote,re.I):
            return None
        references.add(original)
    if len(references)!=1:
        return None
    actual=next(iter(references))
    if actual == row.get("reference") or actual == row.get("observer") or any(i.get("label")==actual for i in row["items"]):
        return None
    return {**row,"reference":actual,"question":"它们相对参照的位置与形状有何不同？"}


def position_result_labels(row):
    """Restore explicit conditional results as the label of each spatial case.

    Do not turn a paraphrase into a fact. Only copy the result clause of a
    single quoted if-then case, whose spatial condition is already depicted.
    Preserve qualifiers (e.g. 'not necessarily') and reject ambiguous clauses.
    The normal evidence and independent review checks still run afterwards.
    """
    if not isinstance(row, dict) or row.get("kind") != "position" or not isinstance(row.get("items"),list):
        return None
    items=[]
    changed=False
    for item in row["items"]:
        if not isinstance(item,dict):
            return None
        label, quote = item.get("label"), item.get("evidence")
        if not isinstance(label,str) or not isinstance(quote,str):
            return None
        if label in quote:
            items.append(item)
            continue
        if item.get("shape") != "cluster" or item.get("position") not in {"near","away"}:
            return None
        match = re.fullmatch(r"(?:若|如果|当)([^；。！？\n]+?)[，,]\s*(?:则|说明|表明|意味着)([^；。！？\n]{1,40})[；。！？]?",quote.strip())
        if not match or re.search(r"若|如果|则|说明|表明|意味着|但是|例如",match[2]):
            return None
        result=match[2].strip()
        if not result or result==row.get("reference"):
            return None
        items.append({**item,"label":result})
        changed=True
    if not changed or len({i['label'] for i in items})!=len(items):
        return None
    return {**row,"items":items,"question":"两种相对位置分别说明什么？"}


def position_question_plan(plan, markdown, placements):
    """Reroute an existing spatial question, never invent a diagram opportunity."""
    if plan["kind"] not in {"graph", "interpretation", "compare", "position"}:
        return plan
    question = plan["question"]
    if not re.search(r"位置|方位|哪里|形状|横向|竖向|接近|偏离|position|shape|location", question, re.I):
        return plan
    anchor = plan.get("anchor") or placements.get(plan.get("anchor_ref"), "")
    if not anchor or markdown.count(anchor) != 1:
        return plan
    at = markdown.index(anchor)
    headings = [m.start() for m in re.finditer(r"(?m)^#{1,6}\s+.+$", markdown)]
    section = markdown[max([h for h in headings if h <= at], default=0):
                       min([h for h in headings if h > at], default=len(markdown))]
    # Require two distinct geometric signals, not generic nodes/relationships.
    directions = [r"正上方|上面",r"正下方|下面",r"左侧|左边",r"右侧|右边",r"更靠近|更接近",r"更远离",r"偏离.{1,12}(?:值|心|参照)",r"(?:接近|靠近).{1,12}(?:值|心|参照)|(?:值|心|参照).{0,2}附近"]
    if sum(bool(re.search(p, section)) for p in directions) < 2:
        return plan
    # A literal position mark cannot explain a mechanism or a ray path. Narrow
    # an already asked position question to that same question's visual part.
    if re.search(r"形成|成(?:何|什么)像|光线|光路|为何|为什么|原理|mechanism|why", question, re.I):
        question = "它们相对于共同参照的位置和形状有何不同？"
    return {**plan, "kind": "position", "question": question}


def grounded_position(spec, quote):
    parts = quote if isinstance(quote, list) else [quote]
    if not any(spec.reference in part for part in parts):
        return False
    if len({i.label for i in spec.items}) != len(spec.items):
        return False
    if len({i.position for i in spec.items}) < 2:
        return False
    if spec.reference in {i.label for i in spec.items} or spec.observer in {i.label for i in spec.items}:
        return False
    proximity = any(i.position in {"nearer", "farther"} for i in spec.items)
    if proximity != bool(spec.observer) or spec.observer == spec.reference:
        return False
    literal = re.escape(spec.reference)
    observer = re.escape(spec.observer or "")
    directions = {
        "above": literal + r"(?:的)?(?:正)?(?:上方|上面)|(?:above|over)\s+" + literal,
        "below": literal + r"(?:的)?(?:正)?(?:下方|下面)|(?:below|under)\s+" + literal,
        "left": literal + r"(?:的)?(?:正)?(?:左侧|左边|左方)|(?:left of)\s+" + literal,
        "right": literal + r"(?:的)?(?:正)?(?:右侧|右边|右方)|(?:right of)\s+" + literal,
        "nearer": r"(?:更靠近|更接近|更近于)\s*" + observer + r"|(?:离|距)\s*" + observer + r"(?:更近|较近)|(?:closer|nearer)\s+to\s+" + observer,
        "farther": r"(?:更远离|更远于)\s*" + observer + r"|(?:离|距)\s*" + observer + r"(?:更远|较远)|(?:farther|further)\s+from\s+" + observer,
        "near": r"(?:靠近|接近|集中在)\s*" + literal + r"(?:附近)?|" + literal + r"(?:附近|周围)|(?:near|close to)\s+" + literal,
        "away": r"(?:偏离|远离)\s*" + literal + r"|(?:away from|far from|offset from)\s+" + literal,
    }
    for item in spec.items:
        q = item.evidence
        if not any(q in part for part in parts) or item.label not in q:
            return False
        # Each selected quote is independently true; no synthetic clauses and
        # no incorrect positions taken from examples of what *not* to draw.
        if re.search(r"不对|错误|并非|不是|不在|不靠近|不远离|\b(?:not|wrong|incorrect|never)\b", q, re.I):
            return False
        if not re.search(directions[item.position], q, re.I):
            return False
        if item.shape == "cluster":
            if not re.search(r"密集|集中|彼此接近|cluster|grouped|concentrated", q, re.I):
                return False
        elif item.shape != "unspecified":
            wanted = (r"横向|横线|水平(?:线|拉长|伸长)|horizontal" if item.shape == "horizontal" else
                      r"竖向|竖线|垂直(?:线|拉长|伸长)|vertical")
            other = (r"竖向|竖线|垂直(?:线|拉长|伸长)|vertical" if item.shape == "horizontal" else
                     r"横向|横线|水平(?:线|拉长|伸长)|horizontal")
            if not re.search(wanted, q, re.I) or re.search(other, q, re.I):
                return False
    return True
