"""Conservative literal state-transition verification (never infer missing states)."""
import re


_MARKUP = re.compile(r"<\s*/?\s*[A-Za-z][A-Za-z0-9:_-]*(?:\s[^<>]*)?\s*/?>|<!--")
# A frame is a complete, explicitly ordered source clause, not an arbitrary
# list of words near one another. Ordinal/temporal markers are domain-neutral.
_FIRST = re.compile(r"(?:初始(?:时)?|起初|起始(?:时)?|开始(?:时)?|最初|首先|初态|第一(?:步|阶段|时刻)|(?:阶段|步骤)[一1]|.+(?:前|之前)|initial(?:ly)?|first|before .+|step 1|stage 1)", re.I)
_NEXT = re.compile(r"(?:然后|随后|接着|之后|最后|最终|此时|接下来|再|第二(?:步|阶段|时刻)|第[三四五2-5](?:步|阶段|时刻)|(?:阶段|步骤)[二三四五2-5]|.+(?:后|之后)|then|next|finally|after .+|step [2-5]|stage [2-5])", re.I)
_ORDINAL = re.compile(r"(?:第([一二三四五2-5])(?:步|阶段|时刻)|(?:阶段|步骤)([一二三四五1-5])|(?:step|stage) ([1-5]))", re.I)
_CONDITION = re.compile(r"(?:对.+|当.+|在.+(?:时|情况下|条件下)|.+(?:情况下|条件下)|(?:when|if|under|for) .+)", re.I)
_ACTION = re.compile(r"(?:不|未|继续|再次)?(?:升高|降低|增加|减小|减少|增大|打开|关闭|启动|停止|加热|冷却|切换|移除|添加|点亮|熄灭|压缩|拉伸|调高|调低|激活|禁用)")
_SPLIT = re.compile(r"[，,；;。！？!?\n]|(?<!\d)\.(?!\d)")
_CONNECTOR = r"(?:\s*[:：=]\s*|\s+(?:is|are|was|were)\s+|\s*(?:为|处于|是)\s*|\s*)"
_BOUNDARY = "，,；;。！？!?\n."

# Normalize only the typography of a simple TeX symbol, not its mathematics.
# A script may be one character or one control word, with or without braces.
# Do not normalize arbitrary TeX groups, macros, operators, script order,
# case, Unicode look-alikes, or a multi-token exponent into another entity.
_BASE_ATOM = re.compile(r"(?:\\[A-Za-z]+|[A-Za-z])")
_SCRIPT_ATOM = r"(?:\\[A-Za-z]+|[A-Za-z0-9+\-−⊖⊕])"
_SCRIPT = re.compile(r"\s*([_^])\s*(?:\{\s*(" + _SCRIPT_ATOM + r")\s*\}|(" + _SCRIPT_ATOM + r"))")
_COMPARISON = re.compile(r"(.+?)\s*(<=|>=|!=|<|>|=|≤|≥|≠|\\leq?|\\geq?|\\neq?)\s*([+\-−]?\d+(?:\.\d+)?)")
_QUALIFIER = re.compile(r"(?:不(?:可能|能|会|可|一定|再)|并非|并不|但(?:是)?|仅(?:当|在)|除非|but\b|not\b|cannot\b|unless\b|only\b)", re.I)


def _words(value):
    return r"\s+".join(re.escape(part) for part in value.split())


def _math_symbol(value):
    value = value.strip()
    if value.startswith("$") and value.endswith("$") and value.count("$") == 2:
        value = value[1:-1].strip()
    elif value.startswith(r"\(") and value.endswith(r"\)"):
        value = value[2:-2].strip()
    base = _BASE_ATOM.match(value)
    if not base:
        return None
    scripts, end = [], base.end()
    while end < len(value):
        script = _SCRIPT.match(value, end)
        if script is None:
            return None
        op, grouped, bare = script.groups()
        if any(op == old for old, _ in scripts):
            return None
        scripts.append((op, grouped or bare))
        end = script.end()
    return base.group(), tuple(scripts)


def _entity_pattern(entity):
    symbol = _math_symbol(entity)
    if symbol is None:
        return _words(entity)
    base, scripts = symbol
    atom = re.escape(base)
    for op, token in scripts:
        escaped = re.escape(token)
        # A control word must not be matched at the beginning of a different
        # command, e.g. \ominus in \ominusplus.
        if token.startswith("\\"):
            escaped += r"(?![A-Za-z])"
        atom += r"\s*" + re.escape(op) + r"\s*(?:\{\s*" + escaped + r"\s*\}|" + escaped + r")"
    return r"(?:\$\s*" + atom + r"\s*\$|\\\(\s*" + atom + r"\s*\\\)|" + atom + r")"


def _math_condition(label):
    # A comparison label is a verbatim complete inline formula. Do not parse
    # or simplify its left-hand expression; only require the same expression
    # in every condition and distinct written comparisons.
    if label.startswith("$") and label.endswith("$") and label.count("$") == 2:
        inner = label[1:-1].strip()
    elif label.startswith(r"\(") and label.endswith(r"\)"):
        inner = label[2:-2].strip()
    else:
        return None
    match = _COMPARISON.fullmatch(inner)
    if not match or re.search(r"[<>=≤≥≠]|\\(?:leq?|geq?|neq?)\b", match[1]):
        return None
    return match[1].strip(), match[2], match[3]


def _clause_spans(text):
    result, start = [], 0
    for cut in _SPLIT.finditer(text):
        if text[start:cut.start()].strip():
            result.append((start, cut.start(), text[start:cut.start()].strip()))
        start = cut.end()
    if text[start:].strip():
        result.append((start, len(text), text[start:].strip()))
    return result


def _ordered_label(label, index):
    ordinal = _ORDINAL.fullmatch(label)
    if ordinal:
        raw = next(v for v in ordinal.groups() if v)
        number = "一二三四五".find(raw) + 1 if not raw.isdigit() else int(raw)
        return number == index + 1
    return bool((_FIRST if index == 0 else _NEXT).fullmatch(label))


def usable_scene(spec):
    n = len(spec.entities)
    names = [(_math_symbol(e) or e) for e in spec.entities]
    if len(set(names)) != n or len({f.label for f in spec.frames}) != len(spec.frames):
        return False
    display = [spec.question, *spec.entities, *(f.label for f in spec.frames)]
    display.extend(s for frame in spec.frames for s in frame.states if s is not None)
    if any(_MARKUP.search(s) for s in display):
        return False
    if any(len(f.states) != n for f in spec.frames):
        return False
    if any(all(frame.states[i] is None for frame in spec.frames) for i in range(n)):
        return False
    # Unknown is neither an empty state nor a state change. Every adjacent
    # frame must contain a change of at least one explicitly observed entity.
    return all(any(x is not None and y is not None and x != y
                   for x, y in zip(a.states, b.states))
               for a, b in zip(spec.frames, spec.frames[1:]))


def grounded_scene(spec, quote, verbatim):
    originals = []
    end = 0
    previous_part = -1
    excerpts = quote if isinstance(quote, list) else [quote]
    conditional = all(_CONDITION.fullmatch(f.label) for f in spec.frames)
    formulas = [_math_condition(f.label) for f in spec.frames]
    math_conditions = (all(formulas) and len({f[0] for f in formulas}) == 1
                       and len({f[1:] for f in formulas}) == len(formulas))
    for index, frame in enumerate(spec.frames):
        original = verbatim(frame.evidence, excerpts)
        matching = [i for i, part in enumerate(excerpts) if original is not None and original in part]
        if (len(matching) != 1 or excerpts[matching[0]].count(original) != 1
                or (not conditional and not math_conditions and not _ordered_label(frame.label, index))):
            return None
        part_index = matching[0]
        if part_index < previous_part:
            return None
        same_part = part_index == previous_part
        passage = excerpts[part_index]
        start = passage.index(original)
        gap = passage[end:start] if same_part else passage[:start]
        if (same_part and start < end) or (index and any(c not in _BOUNDARY and not c.isspace() for c in gap)):
            return None
        previous_part = part_index
        end = start + len(original)
        tail = passage[end:].lstrip(" \t\r")
        if tail and original[-1] not in _BOUNDARY and tail[0] not in _BOUNDARY:
            return None
        # Binding starts at the phase literal; never omit an inserted modal,
        # negation, extra entity, or trailing qualifier from a state clause.
        label = re.match(_words(frame.label) + (r"\s*[:：，,]\s*" if conditional else
                         r"(?:\s*[:：，,]\s*|\s+)" if math_conditions else r"\s*[:：，,]?\s*"), original)
        if label is None:
            return None
        body = original[label.end():]
        spans = _clause_spans(body)
        clauses = [clause for _, _, clause in spans]
        for entity, state in zip(spec.entities, frame.states):
            name = _entity_pattern(entity)
            prefix = r"(?:对)?" + name + r"(?=\s|[:：=]|[^A-Za-z0-9_]|$)"
            action = _ACTION.pattern + name + r"$"
            mentioned = sum(bool(re.match(prefix, clause) or re.fullmatch(action, clause)) for clause in clauses)
            if state is None:
                # Unknown cannot stand in for a source clause that actually
                # names this entity and may give its state.
                if mentioned:
                    return None
                continue
            pattern = r"(?:对)?" + name + _CONNECTOR + _words(state)
            reverse = _words(state) + name if _ACTION.fullmatch(state) else None
            matches = 0
            for i, (left, right, clause) in enumerate(spans):
                # A directly following dependent negation or qualifier is
                # part of the state, not a detachable independent outcome.
                j = i + 1
                while j < len(spans) and _QUALIFIER.match(spans[j][2]):
                    right = spans[j][1]
                    j += 1
                complete = body[left:right].strip()
                matches += bool(re.fullmatch(pattern, complete) or (reverse and re.fullmatch(reverse, complete)))
            if matches != 1:
                return None
            # Another clause explicitly mentioning the same entity makes the
            # snapshot ambiguous (e.g. X on, X off).
            if mentioned != 1:
                return None
        originals.append(original)
    return originals
