"""Grounded rectangular-array operations. There are no invented cell values."""
import re


def matrix_note_candidate(markdown, passages):
    """Recover a narrow, exact code-backed comparison from completed reader prose.

    A discovery model may ask about an axis that is only defined, never used.
    This recovery requires two actually documented transformations of the same
    named rectangular input; general axis definitions never create an operation.
    The returned draft still needs the usual deterministic and editorial gates.
    """
    pattern = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_]\w*)`?\s*(?:为|是|具有|的形状为|的尺寸为|has\s+(?:dimensions|shape)|is|shape\s*=|[:：=])\s*(\d+)\s*[×xX*]\s*(\d+)(?!\d)", re.I)
    # Prefer small independently visible sentences, not neighboring paragraphs
    # stitched together or long code fences.
    quotes = list(dict.fromkeys(q.strip() for p in passages for q in re.split(r"(?<=[。！？；])|\n", p)
                               if 6 <= len(q.strip()) <= 300))
    for shape_quote in quotes:
        for match in pattern.finditer(shape_quote):
            name, rows, columns = match[1], int(match[2]), int(match[3])
            if min(rows, columns) < 2 or max(rows, columns) > 100000:
                continue
            pos = r"(?<![A-Za-z0-9_])" + re.escape(name)
            operation_patterns = [
                ("preserve", re.compile(pos + r"\s*[+*/-]\s*[+-]?\d+(?:\.\d+)?(?![\w.])"),
                 r"每个元素|逐个元素|逐项|逐元素|形状不变|保留形状|element.?wise|each (?:cell|element)|same shape"),
                ("collapse_rows", re.compile(pos + r"\.(?:sum|mean|max|min|prod|any|all|reduce|std|var|median)\(\s*axis\s*=\s*0\s*\)"), None),
                ("collapse_columns", re.compile(pos + r"\.(?:sum|mean|max|min|prod|any|all|reduce|std|var|median)\(\s*axis\s*=\s*1\s*\)"), None),
            ]
            ops = []
            for mode, expression, required in operation_patterns:
                for quote in quotes:
                    found = expression.search(quote)
                    if found and (required is None or re.search(required, quote, re.I)):
                        ops.append({"mode": mode, "label": found[0], "evidence": quote})
                        break
            if len(ops) != 2 or not any(op["mode"] != "preserve" for op in ops):
                continue
            # Placement uses the actual Markdown line that names the operation
            # question and the input, not a generated sentence or unmatched title.
            anchors = [line.strip()[:180] for line in markdown.splitlines() if pattern.search(line)
                       and pattern.search(line)[1] == name and not line.lstrip().startswith(("#", "```"))]
            if len(anchors) != 1 or markdown.count(anchors[0]) != 1:
                continue
            return {"kind":"matrix", "input":name, "rows":rows, "columns":columns,
                    "question":"两种操作怎样改变阵列形状？", "anchor":anchors[0],
                    "operations":ops, "evidence_source":"note",
                    "evidence":list(dict.fromkeys([shape_quote, *(op["evidence"] for op in ops)]))}
    return None


def matrix_grounded(spec, quote):
    parts = quote if isinstance(quote, list) else [quote]
    rows, columns = spec.rows, spec.columns
    def literal(text, source):
        pattern = re.escape(text)
        if text[0].isascii() and (text[0].isalnum() or text[0] == "_"):
            pattern = r"(?<![A-Za-z0-9_])" + pattern
        if text[-1].isascii() and (text[-1].isalnum() or text[-1] == "_"):
            pattern += r"(?![A-Za-z0-9_])"
        return bool(re.search(pattern, source))
    # Exact ordered dimensions, never two unrelated numbers or a substring.
    dimensions = rf"(?<!\d)(?:{rows}\s*[×xX*]\s*{columns}|\(\s*{rows}\s*[,，]\s*{columns}\s*\)|{rows}\s*行\s*[,，、]?\s*{columns}\s*列)(?!\d)"
    if not any(literal(spec.input, part) and re.search(dimensions, part) for part in parts):
        return False
    if len({op.mode for op in spec.operations}) != len(spec.operations):
        return False
    for op in spec.operations:
        q = op.evidence
        if not any(q in p for p in parts) or not literal(op.label, q) or not literal(spec.input, q):
            return False
        if re.search(r"(?i)\b(?:not|never)\b|并非|不是|不会|不能|不应", q):
            return False
        axes = set(re.findall(r"\baxis\s*=\s*(-?\d+)", q))
        if op.mode == "preserve":
            if axes or not re.search(r"每个元素|逐个元素|逐项|逐元素|形状不变|保留形状|element.?wise|each (?:cell|element)|same shape", q, re.I):
                return False
        else:
            expected = "0" if op.mode == "collapse_rows" else "1"
            wrong = "1" if expected == "0" else "0"
            direction = (r"按列|每列|逐列|消(?:去|掉|除)行|列汇总|column[- ]wise|each column"
                         if expected == "0" else
                         r"按行|每行|逐行|消(?:去|掉|除)列|行汇总|row[- ]wise|each row")
            # Axis numbers alone cannot imply aggregation (e.g. axis-specific sort).
            if axes and axes != {expected}:
                return False
            aggregation = r"求和|汇总|聚合|平均|均值|最大|最小|统计|\.(?:sum|mean|max|min|prod|any|all|reduce|std|var|median)\s*\(|aggregate|reduce|sum|mean|average"
            if not re.search(aggregation, q, re.I) or (not axes and not re.search(direction, q, re.I)):
                return False
            opposite = r"按行|逐行|row[- ]wise" if wrong == "1" else r"按列|逐列|column[- ]wise"
            if re.search(opposite, q, re.I):
                return False
            # Keeping the reduced dimension as size one is a different shape.
            if re.search(r"keepdims\s*=\s*(?:True|true|1)|保留维度|不降维", q):
                return False
    return True
