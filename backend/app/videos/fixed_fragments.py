"""用固定文字的实际读数确认裁切残片。"""
from collections import defaultdict
from unicodedata import category

from ..recognition.ocr_text import FORMULA_SYMBOLS, OCR_SYMBOLS, requires_literal_match
from .ocr_recovery import (LAYOUT, RECOVERY_GAP_SECONDS, RECOVERY_WINDOW_SECONDS,
                           SLIDE_REPEAT_SECONDS, _coverage_offset)


def _expression_marks(text):
    return tuple(char for char in text
                 if char.isnumeric() or char in FORMULA_SYMBOLS or category(char) == "Sm")


def _coexists(left, right):
    if not set(left.sources).isdisjoint(right.sources):
        return True
    return (left.start <= right.end and right.start <= left.end
            and any(a == c or a < d and c < b for a, b in left.sightings for c, d in right.sightings))


def _target(fragment, run, global_keys, near):
    anchored, before, after = [], [], []
    first, last = fragment.start, fragment.end
    context = fragment.context - global_keys
    for whole in run:
        if whole.end + SLIDE_REPEAT_SECONDS < first or last + SLIDE_REPEAT_SECONDS < whole.start:
            continue
        same_slot = fragment.slot == whole.slot
        other_context = whole.context - global_keys
        shared = context & other_context
        gap = min(max(0, a - d, c - b) for a, b in fragment.sightings for c, d in whole.sightings)
        if (gap <= SLIDE_REPEAT_SECONDS and len(shared) >= 2) or (gap <= near and same_slot and shared):
            anchored.append((gap, whole.index))
        if same_slot and (shared or not context or not other_context):
            if any(0 <= first - end <= near for _, end in whole.sightings):
                before.append((gap, whole.index))
            if any(0 <= start - last <= near for start, _ in whole.sightings):
                after.append((gap, whole.index))
    if anchored:
        return min(anchored)
    if before and after:
        return min(before)
    return None


def _negated_crop_target(fragment, wholes, crops, global_keys):
    # 聚合行的槽位和背景只对应代表帧，越过否定边界必须核对原始单帧读数。
    background = fragment.context - global_keys
    if not background or fragment.sources != (fragment.owner,):
        return None

    before, after = [], []
    for whole in wholes:
        if (whole.sources != (whole.owner,) or whole.slot != fragment.slot
                or not background & whole.context):
            continue
        if 0 <= fragment.start - whole.end <= RECOVERY_WINDOW_SECONDS:
            before.append(whole)
        if 0 <= whole.start - fragment.end <= RECOVERY_WINDOW_SECONDS:
            after.append(whole)

    for left in before:
        for right in after:
            shared = background & left.context & right.context
            if not shared:
                continue
            # 两次完整读数之间还要看到两个独立、切去长度不同的后缀。
            corroborated = []
            for crop in crops:
                if (crop.key == fragment.key or crop.sources != (crop.owner,)
                        or crop.slot != fragment.slot or not shared & crop.context
                        or not left.end <= crop.start <= crop.end <= right.start
                        or any(_coexists(crop, other) for other in (left, fragment, right))):
                    continue
                if any(other.key != crop.key and shared & other.context & crop.context
                       and not _coexists(other, crop) for other in corroborated):
                    return fragment.start - left.end, left.index
                corroborated.append(crop)
    return None


def fragment_targets(by_key, runs_by_key, global_keys, cadence):
    near = min(RECOVERY_WINDOW_SECONDS, max(RECOVERY_GAP_SECONDS, 2 * cadence))
    complete = {
        key: [run for run in runs if len({start for line in run for start, _ in line.sightings}) > 1
              or any(end - start >= near for line in run for start, end in line.sightings)]
        for key, runs in runs_by_key.items() if key not in global_keys
    }
    complete.update((key, [by_key[key]]) for key in global_keys)
    texts = {key: lines[0].text.translate(OCR_SYMBOLS) for key, lines in by_key.items() if key}
    expressions = {key: _expression_marks(text) for key, text in texts.items() if not LAYOUT.search(text)}
    widths = {min(3, len(key)) for key in expressions}
    containing = defaultdict(set)
    for key in expressions:
        if complete.get(key) or sum(len(line.sightings) for line in by_key[key]) > 1:
            for width in widths:
                for i in range(len(key) - width + 1):
                    containing[key[i:i + width]].add(key)

    def suffix_crops(whole, expression):
        for offset in range(1, len(whole)):
            suffix = whole[offset:]
            if (suffix in expressions and expressions[suffix] == expression
                    and _coverage_offset(whole, suffix, requires_literal_match(texts[suffix]),
                                         allow_negated_prefix_crop=True) is not None):
                yield from by_key[suffix]

    targets = {}
    for key, expression in expressions.items():
        width = min(3, len(key))
        # 选最稀有的字串查完整候选，长度不足三个字仍按原长度查找。
        possible = min((containing.get(key[i:i + width], ()) for i in range(len(key) - width + 1)), key=len)
        literal = requires_literal_match(texts[key])
        candidates = []
        for other in possible:
            if expressions[other] != expression:
                continue
            if _coverage_offset(other, key, literal) is not None:
                if complete.get(other):
                    candidates.append((other, None))
            elif other.endswith(key) and _coverage_offset(other, key, literal, allow_negated_prefix_crop=True) is not None:
                candidates.append((other, tuple(suffix_crops(other, expression))))
        if not candidates:
            continue
        for line in by_key[key]:
            if any(other is not line and _coexists(line, other) for other in by_key[key]):
                continue
            choices = {}
            for candidate, crops in candidates:
                if candidate in line.context or any(_coexists(line, whole) for whole in by_key[candidate]):
                    continue
                if crops is not None:
                    match = _negated_crop_target(line, by_key[candidate], crops, global_keys)
                    if match is not None:
                        choices[candidate] = match
                    continue
                matches = [match for run in complete[candidate]
                           if (match := _target(line, run, global_keys, near)) is not None]
                if matches:
                    choices[candidate] = min(matches)
            if len(choices) == 1:
                targets[line.index] = next(iter(choices.values()))[1]
    # 每条覆盖都由当前画面支持，不能沿不同时间的覆盖关系继续追溯。
    return {fragment: whole for fragment, whole in targets.items() if whole not in targets}
