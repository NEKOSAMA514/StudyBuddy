"""Grounded rectangular-array operations. There are no invented cell values."""
import re


def matrix_grounded(spec, quote):
    parts = quote if isinstance(quote, list) else [quote]
    rows, columns = spec.rows, spec.columns
    # Exact ordered dimensions, never two unrelated numbers or a substring.
    dimensions = rf"(?<!\d)(?:{rows}\s*[×xX*]\s*{columns}|\(\s*{rows}\s*[,，]\s*{columns}\s*\)|{rows}\s*行\s*[,，、]?\s*{columns}\s*列)(?!\d)"
    if not any(spec.input in part and re.search(dimensions, part) for part in parts):
        return False
    if len({op.mode for op in spec.operations}) != len(spec.operations):
        return False
    for op in spec.operations:
        q = op.evidence
        if not any(q in p for p in parts) or op.label not in q or spec.input not in q:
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
