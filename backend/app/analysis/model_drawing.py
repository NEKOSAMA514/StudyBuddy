"""Accept only small, self-contained, static SVG drawings from the model.

The original string is returned, not reserialized: layout and coordinates belong
to the authoring model. This is a deliberately limited SVG subset, not a general
SVG sanitizer. A rejected drawing must never be rendered.
"""

from __future__ import annotations

import io
import math
import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
MAX_BYTES = 40_000
MAX_NODES = 160
MAX_DEPTH = 12
MAX_NUMBERS = 4000
MAX_COORDINATE = 20_000

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_NUM = re.compile(_NUMBER, re.ASCII)
_SEPARATOR = re.compile(r"[\s,]*", re.ASCII)
_PAINT = re.compile(r"(?:#[0-9a-fA-F]{3,4}|#[0-9a-fA-F]{6}|#[0-9a-fA-F]{8}|[A-Za-z]{1,24})\Z")
_FONT = re.compile(r"[\w\s,\-']{1,80}\Z")
_PATH_COMMAND = re.compile(r"[MmZzLlHhVvCcSsQqTtAa]")
_TRANSFORM = re.compile(r"(translate|scale|rotate|skewX|skewY|matrix)\s*\(([^()]*)\)", re.ASCII)

_PAINT_ATTRS = {
    "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin",
    "stroke-dasharray", "stroke-dashoffset", "stroke-miterlimit", "opacity",
    "fill-opacity", "stroke-opacity", "fill-rule",
}
_TEXT_ATTRS = {
    "font-size", "font-family", "font-weight", "font-style", "text-anchor",
    "dominant-baseline", "letter-spacing",
}
_COMMON = _PAINT_ATTRS | {"transform"}
_ELEMENT_ATTRS = {
    "svg": {"viewBox", "width", "height", "preserveAspectRatio"} | _COMMON | _TEXT_ATTRS,
    "g": _COMMON | _TEXT_ATTRS,
    "rect": {"x", "y", "width", "height", "rx", "ry"} | _COMMON,
    "circle": {"cx", "cy", "r"} | _COMMON,
    "ellipse": {"cx", "cy", "rx", "ry"} | _COMMON,
    "line": {"x1", "x2", "y1", "y2"} | _COMMON,
    "polyline": {"points"} | _COMMON,
    "polygon": {"points"} | _COMMON,
    "path": {"d"} | _COMMON,
    "text": {"x", "y", "dx", "dy"} | _COMMON | _TEXT_ATTRS,
    "tspan": {"x", "y", "dx", "dy"} | _COMMON | _TEXT_ATTRS,
    "title": set(),
    "desc": set(),
}
_ENUMS = {
    "stroke-linecap": {"butt", "round", "square"},
    "stroke-linejoin": {"miter", "round", "bevel"},
    "fill-rule": {"nonzero", "evenodd"},
    "font-weight": {"normal", "bold", "bolder", "lighter", *map(str, range(100, 1000, 100))},
    "font-style": {"normal", "italic", "oblique"},
    "text-anchor": {"start", "middle", "end"},
    "dominant-baseline": {"auto", "alphabetic", "middle", "central", "hanging", "mathematical", "text-before-edge", "text-after-edge"},
}
_NONNEGATIVE = {"width", "height", "r", "rx", "ry", "stroke-width", "font-size", "stroke-miterlimit"}
_OPACITY = {"opacity", "fill-opacity", "stroke-opacity"}


def _numeric_tokens(value: str, *, allow_commands: bool = False) -> list[float] | None:
    """Tokenize a bounded list of numbers (and SVG path commands, if requested)."""
    numbers: list[float] = []
    pos = 0
    while pos < len(value):
        whitespace = _SEPARATOR.match(value, pos)
        pos = whitespace.end()
        if pos == len(value):
            break
        if allow_commands and _PATH_COMMAND.match(value, pos):
            pos += 1
            continue
        match = _NUM.match(value, pos)
        if not match:
            return None
        number = float(match.group())
        if not math.isfinite(number) or abs(number) > MAX_COORDINATE:
            return None
        numbers.append(number)
        if len(numbers) > MAX_NUMBERS:
            return None
        pos = match.end()
    return numbers


def _transform_numbers(value: str) -> list[float] | None:
    numbers = []
    pos = 0
    count = 0
    while pos < len(value):
        pos = _SEPARATOR.match(value, pos).end()
        if pos == len(value):
            break
        match = _TRANSFORM.match(value, pos)
        if not match:
            return None
        kind, args = match.groups()
        values = _numeric_tokens(args)
        lengths = {"translate": {1, 2}, "scale": {1, 2}, "rotate": {1, 3}, "skewX": {1}, "skewY": {1}, "matrix": {6}}
        if values is None or len(values) not in lengths[kind]:
            return None
        # A chain of huge scales needlessly magnifies rasterization work.
        if kind in {"scale", "matrix"} and any(abs(n) > 100 for n in values[:2 if kind == "scale" else 4]):
            return None
        numbers.extend(values)
        pos = match.end()
        count += 1
        if count > 6:
            return None
    return numbers if count else None


def _attribute(element: str, key: str, value: str) -> int | None:
    """Return scalar complexity or None for a forbidden attribute value."""
    if key not in _ELEMENT_ATTRS[element] or not value.strip():
        return None
    value = value.strip()
    if key in {"fill", "stroke"}:
        return 0 if _PAINT.fullmatch(value) else None
    if key == "font-family":
        return 0 if _FONT.fullmatch(value) else None
    if key in _ENUMS:
        return 0 if value in _ENUMS[key] else None
    if key == "preserveAspectRatio":
        return 0 if re.fullmatch(r"(?:none|x(?:Min|Mid|Max)Y(?:Min|Mid|Max)(?:\s+(?:meet|slice))?)", value) else None
    if key == "transform":
        numbers = _transform_numbers(value)
    elif key == "d":
        if len(value) > 8000 or value[0] not in "Mm":
            return None
        numbers = _numeric_tokens(value, allow_commands=True)
        if numbers is not None:
            return len(numbers) + len(_PATH_COMMAND.findall(value)) if len(numbers) >= 2 else None
    elif key == "points":
        numbers = _numeric_tokens(value)
        if numbers is not None:
            return len(numbers) if len(numbers) >= (6 if element == "polygon" else 4) and len(numbers) % 2 == 0 else None
    elif key == "stroke-dasharray":
        if value == "none":
            return 0
        numbers = _numeric_tokens(value)
        if numbers is not None:
            return len(numbers) if 0 < len(numbers) <= 16 and min(numbers) >= 0 else None
    elif key == "viewBox":
        numbers = _numeric_tokens(value)
        if numbers is not None:
            return 4 if len(numbers) == 4 and 0 < numbers[2] <= 4096 and 0 < numbers[3] <= 4096 else None
    else:
        # Optional px lengths are safe, but arbitrary CSS expressions are not.
        if value.endswith("px") and key not in _OPACITY:
            value = value[:-2]
        if not _NUM.fullmatch(value):
            return None
        numbers = _numeric_tokens(value)
        if numbers is None or len(numbers) != 1:
            return None
        number = numbers[0]
        if key in _NONNEGATIVE and number < 0:
            return None
        if key in _OPACITY and not 0 <= number <= 1:
            return None
        if element == "svg" and key in {"width", "height"} and not 0 < number <= 4096:
            return None
    return len(numbers) if numbers is not None else None


def _has_geometry(name: str, attrs: dict[str, str]) -> bool:
    """Require at least one actual drawing primitive, not merely text or groups."""
    def length(key: str) -> float:
        return float(attrs.get(key, "0").strip().removesuffix("px"))

    if name == "rect":
        return length("width") > 0 and length("height") > 0
    if name == "circle":
        return length("r") > 0
    if name == "ellipse":
        return length("rx") > 0 and length("ry") > 0
    if name == "line":
        return (length("x1"), length("y1")) != (length("x2"), length("y2"))
    if name in {"polyline", "polygon"}:
        numbers = _numeric_tokens(attrs.get("points", "")) or []
        points = set(zip(numbers[::2], numbers[1::2]))
        return len(points) >= (3 if name == "polygon" else 2)
    if name == "path":
        # A move-only path has coordinates but no drawing segment. Recognize
        # explicit draw commands or a move followed by implicit line points.
        data = attrs.get("d", "")
        commands = list(_PATH_COMMAND.finditer(data))
        minimum = {"m": 4, "l": 2, "h": 1, "v": 1, "c": 6, "s": 4, "q": 4, "t": 2, "a": 7}
        for index, command in enumerate(commands):
            end = commands[index + 1].start() if index + 1 < len(commands) else len(data)
            count = minimum.get(command.group().lower())
            values = _numeric_tokens(data[command.end():end]) or []
            if count is not None and len(values) >= count:
                return True
    return False


def checked_svg(value: object) -> str | None:
    """Check a standalone SVG image without mutating it or fetching resources."""
    if not isinstance(value, str) or not value.strip():
        return None
    # XML declarations, DOCTYPE, entities, CDATA, comments, PIs and encoding
    # tricks are unnecessary for this tiny drawing language.
    try:
        if len(value.encode("utf-8")) > MAX_BYTES or "<!" in value or "<?" in value or "\x00" in value:
            return None
        depth = nodes = complexity = 0
        has_geometry = False
        stack: list[str] = []
        namespaced = f"{{{SVG_NS}}}"
        for event, token in ET.iterparse(io.StringIO(value), events=("start-ns", "start", "end")):
            if event == "start-ns":
                _, uri = token
                if uri != SVG_NS:
                    return None
                continue
            # Require the actual SVG namespace, not lookalike HTML/XML tags.
            if not token.tag.startswith(namespaced):
                return None
            name = token.tag[len(namespaced):]
            if event == "start":
                nodes += 1
                depth += 1
                if nodes > MAX_NODES or depth > MAX_DEPTH or name not in _ELEMENT_ATTRS:
                    return None
                if not stack:
                    if name != "svg" or "viewBox" not in token.attrib:
                        return None
                else:
                    parent = stack[-1]
                    if name == "svg" or (parent not in {"svg", "g", "text", "tspan"}) or (parent in {"text", "tspan"} and name != "tspan") or (name == "tspan" and parent not in {"text", "tspan"}):
                        return None
                for key, attr_value in token.attrib.items():
                    amount = _attribute(name, key, attr_value)
                    if amount is None:
                        return None
                    complexity += amount
                if complexity > MAX_NUMBERS:
                    return None
                has_geometry = has_geometry or _has_geometry(name, token.attrib)
                stack.append(name)
            else:
                stack.pop()
                depth -= 1
                if name not in {"text", "tspan", "title", "desc"} and (token.text or "").strip():
                    return None
                if stack and stack[-1] not in {"text", "tspan"} and (token.tail or "").strip():
                    return None
        return value if has_geometry else None
    except (ET.ParseError, UnicodeError, ValueError, OverflowError):
        return None
