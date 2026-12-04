"""在视频时间轴上恢复被逐字展开或滚动裁切的画面文字。"""
import re
from collections import Counter
from dataclasses import dataclass, replace

from ..recognition.ocr_text import OCR_SYMBOLS


OCR_REPEAT_SECONDS = 2
SLIDE_REPEAT_SECONDS = 30
NEGATIONS = "不没未无非别勿否"
OCR_SENTENCE_END = re.compile(r"(?<=。)|(?<=[\u3400-\u9fff][!?])|(?<=[!?])(?=[\u3400-\u9fff])")
RECOVERY_GAP_SECONDS = 3
RECOVERY_START_SECONDS = 6
TEXT_UNITS = re.compile(r"[\u3400-\u9fff]|[A-Za-z]+")
PROSE = re.compile(r"[A-Za-z\u3400-\u9fff ,:;.、。!?…《》“”‘’\"']+")
SENTENCE_END = re.compile(r"[.。!?][.。!?…《》“”‘’\"']*$")
CHINESE_NUMERALS = "零〇一二两三四五六七八九十百千万亿幺"
NUMBERED_HEADING = re.compile(rf"^(?:第[{CHINESE_NUMERALS}]+[题问章节讲幕]|[{CHINESE_NUMERALS}]+、)")
QUANTITY_END = re.compile(rf"[{CHINESE_NUMERALS}](?:[点半分秒岁次个])?$")
QUANTITY_START = re.compile(rf"^[{CHINESE_NUMERALS}点半分秒岁次个]")
QUANTITY_PREFIX = re.compile(rf"^[{CHINESE_NUMERALS}点半分秒岁次个]+")


def _ocr_line_endings(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def quote_source_text(item):
    text = item["text"]
    return _ocr_line_endings(text).translate(OCR_SYMBOLS) if item.get("kind") == "frame" else text


def _normalized(text):
    return re.sub(r'[\s，,。；;：:、！？!?“”"‘’]', "", text)


def _ocr_text_parts(text):
    return [(row, part) for row, line in enumerate(text.split("\n"))
            for part in OCR_SENTENCE_END.split(line) if part or not line]


def _short_ocr_label(raw):
    return raw.isalpha() and (len(raw) <= 3 or (raw.isascii() and len(raw) < 12))


@dataclass(frozen=True, slots=True)
class OCRCandidate:
    frame_id: str
    row: int
    part: int
    source_ids: tuple[str, ...]
    start_seconds: float | None
    end_seconds: float | None
    text: str
    joined: bool = False


@dataclass(slots=True, eq=False)
class _Track:
    candidate: OCRCandidate
    last: OCRCandidate
    prose_row: int | None
    active: bool = True

    def add(self, current, text, prose_row):
        first = self.candidate
        self.candidate = replace(first, text=text, source_ids=first.source_ids + current.source_ids,
                                 start_seconds=min(first.start_seconds, current.start_seconds),
                                 end_seconds=max(first.end_seconds, current.end_seconds),
                                 joined=first.joined or current.joined or first.text != current.text)
        self.last = current
        self.prose_row = prose_row


def _near(previous, current):
    return (previous.start_seconds is not None and previous.end_seconds is not None
            and current.start_seconds is not None and current.end_seconds is not None
            and 0 <= current.start_seconds - previous.start_seconds <= RECOVERY_START_SECONDS
            and current.start_seconds <= previous.end_seconds + RECOVERY_GAP_SECONDS)


def _repeat_rows(lines, previous, gap, distance):
    if gap is None:
        return set()
    nearby = 0 <= gap <= OCR_REPEAT_SECONDS
    if lines == previous and nearby:
        return set(range(len(lines)))
    if distance <= 0 or (not nearby and distance > SLIDE_REPEAT_SECONDS):
        return set()
    minimum = 6 if nearby else 12
    current_counts, previous_counts = Counter(lines), Counter(previous)
    repeated = {row for row, (line, past) in enumerate(zip(lines, previous))
                if line == past and len(_normalized(line)) >= minimum
                and current_counts[line] == previous_counts[line]
                and TEXT_UNITS.search(line) and not any(separator in line for separator in ("|", "\t", "  "))
                and not _short_ocr_label("".join(line.split()))}
    if nearby or (len(repeated) >= 2 and
            2 * sum(len(lines[row]) for row in repeated) >= sum(map(len, lines))):
        return repeated
    return set()


def _prose(text):
    return bool(PROSE.fullmatch(text) and len(TEXT_UNITS.findall(text)) > 1 and not NUMBERED_HEADING.match(text)
                and text == text.strip() and "  " not in text)


def _splits_word(left, right):
    return bool(left and right and left[-1].isascii() and left[-1].isalpha()
                and right[0].isascii() and right[0].isalpha())


def _clip_position(whole, fragment, corroborating=""):
    position = whole.find(fragment)
    if position < 0 or whole.find(fragment, position + 1) >= 0:
        return None
    prefix = whole[:position]
    suffix = whole[position + len(fragment):]
    if (_splits_word(prefix, fragment) or _splits_word(fragment, suffix)
            or any(char in NEGATIONS for char in prefix + suffix)
            or re.search(r"\b(?:no|not|never|without)\b", prefix + " " + suffix, re.I)):
        return None
    if QUANTITY_END.search(fragment) and QUANTITY_START.match(suffix):
        return None
    if QUANTITY_END.search(prefix) and QUANTITY_START.match(fragment):
        # 数词的开头也必须见于另一份原始读数，且两份读数共同覆盖部分后文。
        overlap = corroborating[position:position + len(fragment)]
        beyond_quantity = QUANTITY_PREFIX.sub("", overlap)
        if not (whole.startswith(corroborating) and len(TEXT_UNITS.findall(overlap)) >= 3
                and len(TEXT_UNITS.findall(beyond_quantity)) >= 2):
            return None
    return position


def _prose_part(text):
    return _prose(text) and not _short_ocr_label(text)


def _continuation(left, right, grown):
    if left == right or not (_prose_part(left) and _prose_part(right)):
        return None
    if right.startswith(left) and not SENTENCE_END.search(left):
        added = right[len(left):]
        # 末尾的数量可能变化，单凭前缀不足以证实这类扩展。
        if _splits_word(left, added) or QUANTITY_END.search(left) and QUANTITY_START.match(added):
            return None
        strength = len(TEXT_UNITS.findall(left))
        return strength, right, strength < 5
    whole, fragment = sorted((left, right), key=len, reverse=True)
    if _clip_position(whole, fragment) is not None:
        strength = len(TEXT_UNITS.findall(fragment))
        suffix = whole.endswith(fragment)
        if grown and whole == left:
            minimum = 8 if not suffix else 4 if SENTENCE_END.search(fragment) else 5
        elif suffix and SENTENCE_END.search(fragment):
            minimum = max(6, len(TEXT_UNITS.findall(whole)) // 3)
        else:
            minimum = max(8, len(TEXT_UNITS.findall(whole)) // 2)
        return strength, whole, strength < minimum
    if SENTENCE_END.search(left):
        return None
    # 横向滚动时，旧片段的末尾与新片段开头必须确切重叠。
    for size in range(min(len(left), len(right)) - 1, 0, -1):
        overlap = right[:size]
        if left.endswith(overlap):
            if left.find(overlap) != len(left) - size or right.find(overlap, 1) >= 0:
                return None
            if _splits_word(left[:-size], overlap) or _splits_word(overlap, right[size:]):
                return None
            strength = len(TEXT_UNITS.findall(overlap))
            cuts_quantity = QUANTITY_END.search(left[:-size]) and QUANTITY_START.match(right)
            return strength, left + right[size:], strength < 5 or bool(cuts_quantity)
    return None


def _recover(track, earlier, others, labels_at):
    """最终读到长文本后，吸收此前重叠方向一致的中间残片。"""
    first, last = track.candidate, track.last
    for other in others:
        middle = other.candidate
        if (other is track or not other.active or other.last.frame_id == last.frame_id
                or not first.start_seconds < middle.start_seconds < last.start_seconds
                or (other.last.row != last.row and other.prose_row != track.prose_row)
                or _label_changed(labels_at[middle.frame_id], labels_at[last.frame_id])
                or not _prose_part(middle.text)):
            continue
        minimum = 4 if SENTENCE_END.search(middle.text) else 8
        corroborating = earlier.text if earlier.start_seconds < middle.start_seconds and last.text == first.text else ""
        if (_clip_position(first.text, middle.text, corroborating) is None
                or len(TEXT_UNITS.findall(middle.text)) < minimum):
            continue
        track.add(middle, first.text, track.prose_row)
        track.last = last
        other.active = False


def _label_changed(previous, current):
    return bool(previous - current and current - previous)


def recover_ocr(frames, confirm_join):
    """合并时间相邻且内容连续的候选，保留原行句位置和覆盖的原始帧。"""
    tracks, recent = [], []
    labels_at = {}
    previous_labels = set()
    previous_lines, previous_start, previous_end, previous_parts = [], None, None, {}
    frame_order = {frame["id"]: index for index, frame in enumerate(frames)}
    for frame in frames:
        frame_id, text = frame["id"], quote_source_text(frame).strip("\n")
        start, end = frame.get("start_seconds"), frame.get("end_seconds")
        lines, parts = text.split("\n"), _ocr_text_parts(text)
        labels = {line.strip() for line in lines if _short_ocr_label(line.strip())}
        labels_at[frame_id] = labels
        timed = start is not None and end is not None and previous_end is not None
        gap = max(0, start - previous_end) if timed else None
        distance = start - previous_start if timed else None
        repeated = _repeat_rows(lines, previous_lines, gap, distance) if not _label_changed(previous_labels, labels) else set()
        counts, ordinals = Counter(part for _, part in parts), Counter()
        prose_rows = {row: slot for slot, row in enumerate(dict.fromkeys(row for row, part in parts if _prose_part(part)))}
        current_parts = {}
        incoming = OCRCandidate(frame_id, 0, 0, (frame_id,), start, end, "")
        recent = [track for track in recent if track.active and _near(track.last, incoming)]
        for row, part in parts:
            order = ordinals[row]
            ordinals[row] += 1
            current = replace(incoming, row=row, part=order, text=part)
            prose_row = prose_rows.get(row)
            track = previous_parts.get((row, order)) if row in repeated else None
            if track is not None and not track.active:
                track = None
            if track is None and part:
                options = []
                for past in recent:
                    candidate, last = past.candidate, past.last
                    if not past.active or last.start_seconds >= start or _label_changed(labels_at[last.frame_id], labels):
                        continue
                    shifted = last.row != row
                    if shifted and (prose_row is None or prose_row != past.prose_row):
                        continue
                    if (part == last.text and order == last.part and counts[part] == 1
                            and start <= last.end_seconds + OCR_REPEAT_SECONDS
                            and len(_normalized(part)) >= (6 if shifted else 4) and SENTENCE_END.search(part)):
                        options.append((past, candidate.text, len(part), False, False))
                    elif merged := _continuation(candidate.text, part, candidate.joined):
                        strength, result, weak = merged
                        if strength and counts[part] == 1:
                            options.append((past, result, strength, True, weak or shifted and strength < 6))
                if options:
                    strongest = max(option[2] for option in options)
                    ambiguous = sum(strength >= max(strongest - 1, 2) for _, _, strength, _, _ in options) > 1
                    supported = [(past, result, changed) for past, result, strength, changed, weak in options
                                 if strength == strongest and (not changed or not weak and not ambiguous
                                     or confirm_join(result, past.candidate.start_seconds, max(end, past.candidate.end_seconds)))]
                    if len(supported) == 1:
                        track, result, changed = supported[0]
                        earlier = track.last
                        track.add(current, result, prose_row)
                        if changed:
                            _recover(track, earlier, recent, labels_at)
            elif track is not None:
                track.add(current, track.candidate.text, prose_row)
                if track not in recent:
                    recent.append(track)
            if track is None:
                track = _Track(current, current, prose_row)
                tracks.append(track)
                if start is not None and end is not None:
                    recent.append(track)
            current_parts[row, order] = track
        previous_lines, previous_start, previous_end, previous_parts = lines, start, end if start is not None else None, current_parts
        previous_labels = labels
    return [replace(track.candidate, source_ids=tuple(sorted(set(track.candidate.source_ids), key=frame_order.__getitem__)))
            for track in tracks if track.active]
