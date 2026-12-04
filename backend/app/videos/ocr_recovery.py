"""按局部时间查找完整 OCR 读数，再用有依据的接缝恢复滚动字幕。"""
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from itertools import accumulate

from ..recognition.ocr_text import OCR_SYMBOLS, requires_literal_match


OCR_REPEAT_SECONDS = 2
SLIDE_REPEAT_SECONDS = 30
RECOVERY_GAP_SECONDS = 3
RECOVERY_WINDOW_SECONDS = 10
NEGATIONS = "不没未无非别勿否"
NUMERALS = "零〇一二两三四五六七八九十百千万亿幺"
LAYOUT = re.compile(rf"^\s|^第[{NUMERALS}\d]+[题问章节讲幕]|^(?:[#>•]|\d+[.、)]\s)|"
                    r"^(?:def|class|return|const|let|function|import|SELECT)\b|\t| {2,}|\|")
SENTENCE_END = re.compile(r"[。!?！？]+[”’」』]*")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")
PROSE_MARKS = frozenset("。.,:;、!?…·“”‘’\"「」『』")
NEGATED_END = re.compile(rf"(?:[{NEGATIONS}]|不能|不会|没有|不可|无法|禁止|不是|不要|不得|不再|\b(?:not|never|without))\s*$", re.I)


def _ocr_line_endings(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def quote_source_text(item):
    text = item["text"]
    return _ocr_line_endings(text).translate(OCR_SYMBOLS) if item.get("kind") == "frame" else text


def _normalized(text):
    return re.sub(r'[\s，,。；;：:、！？!?“”"‘’]', "", text)


def _ascii_word(char):
    return char.isascii() and (char.isalnum() or char == "_")


def _comparison(raw, literal):
    """每个比较字符都指向原文位置，输出可直接切回原标点和空白。"""
    text = raw.translate(OCR_SYMBOLS)
    positions = []
    for i, char in enumerate(text):
        if not literal:
            left, right = text[i-1:i], text[i+1:i+2]
            if char.isspace():
                if not (positions and _ascii_word(text[positions[-1]]) and _ascii_word(right)):
                    continue
            elif char in PROSE_MARKS and not (char == "." and _ascii_word(left) and _ascii_word(right)):
                continue
        positions.append(i)
    return "".join(text[i] if not text[i].isspace() or literal else " " for i in positions), tuple(positions)


@dataclass(frozen=True, slots=True)
class _Reading:
    order: int
    frame: int
    frame_id: str
    row: int
    part: int
    start: float | None
    end: float | None
    positions: tuple
    at: int = 0  # 这份原始读数在合并文本中的比较字符起点。


@dataclass(frozen=True, slots=True)
class OCRCandidate:
    text: str
    key: str
    positions: tuple
    sources: tuple
    structural: bool
    literal: bool

    @property
    def first(self):
        return self.sources[0]

    @property
    def frame_id(self):
        return self.first.frame_id

    @property
    def row(self):
        return self.first.row

    @property
    def part(self):
        return self.first.part

    @property
    def offset(self):
        return self.first.positions[-self.first.at] if self.first.at < 0 else 0

    @property
    def source_ids(self):
        return tuple(dict.fromkeys(s.frame_id for s in self.sources))

    @property
    def start_seconds(self):
        return self.first.start

    @property
    def end_seconds(self):
        return max((s.end for s in self.sources if s.end is not None), default=None)

    def slice(self, start, end):
        begin, stop = bisect_left(self.positions, start), bisect_left(self.positions, end)
        sources = tuple(replace(s, at=s.at - begin) for s in self.sources
                        if s.at < stop and begin < s.at + len(s.positions))
        if not sources:  # 仅有排版字符的片段跟随邻近的原读数。
            sources = (self.first,)
        return OCRCandidate(self.text[start:end], self.key[begin:stop],
                            tuple(i - start for i in self.positions[begin:stop]), sources, self.structural, self.literal)


def _parts(line):
    comparison = line.translate(OCR_SYMBOLS)
    structural = bool(LAYOUT.search(comparison) or (
        requires_literal_match(comparison) and not re.search(r"[\u3400-\u9fff]", comparison)
        and any(symbol in comparison for symbol in "|={}[]")))
    if structural or not line:
        yield 0, line, structural
        return
    start = 0
    for mark in SENTENCE_END.finditer(line):
        # != 等代码和公式内的标点不作为句界。
        if mark[0] in ("!", "！") and comparison[mark.end():mark.end()+1] == "=":
            continue
        yield start, line[start:mark.end()], False
        start = mark.end()
    if start < len(line):
        yield start, line[start:], False


def _near(a, b, gap):
    return (a.frame != b.frame and a.start is not None and a.end is not None
            and b.start is not None and b.end is not None
            and a.start <= b.end + gap and b.start <= a.end + gap)


def _cuts_token(text, i):
    if not 0 < i < len(text):
        return False
    a, b = text[i-1:i], text[i:i+1]
    before, after = text[:i].rstrip(), text[i:].lstrip()
    if before and after and before[-1].isdigit() and (_ascii_word(after[0]) or after[0] in ".:%/+-°℃"):
        return True
    return (_ascii_word(a) and _ascii_word(b)
            or a in NUMERALS and b in NUMERALS + "点半"
            or a.isdigit() and b in ".:%/+-" or a in ".:%/+-" and b.isdigit())


def _coverage_offset(whole, fragment, literal, *, allow_negated_prefix_crop=False):
    if not fragment or len(whole) <= len(fragment):
        return None
    pos = whole.find(fragment)
    if pos < 0 or whole.find(fragment, pos + 1) >= 0:
        return None
    end = pos + len(fragment)
    if literal:
        # 独立表达式只接受整条相等；含数值的讲解不能截在数值与单位之间。
        if not re.search(r"[\u3400-\u9fff]", fragment):
            return None
        after = whole[end:].lstrip()
        if _ascii_word(fragment[-1]) and after and after[0] not in PROSE_MARKS:
            return None
    if (NEGATED_END.search(whole[:pos]) and not (allow_negated_prefix_crop and end == len(whole))
            or _cuts_token(whole, pos) or _cuts_token(whole, end)):
        return None
    return pos


def _same_frame_overlap(left, right, shift):
    by_frame = defaultdict(list)
    for s in left.sources:
        by_frame[s.frame].append((s.at, s.at + len(s.positions)))
    return any(a < shift + s.at + len(s.positions) and shift + s.at < b
               for s in right.sources for a, b in by_frame.get(s.frame, ()))


class _LocalOCR:
    def __init__(self, frames):
        self.items, self.owners = {}, []
        self.rows, self.counts = [], []
        self.starts, self.ends, self.by_frame = [], [], defaultdict(list)
        for f, frame in enumerate(frames):
            lines = _ocr_line_endings(frame["text"]).strip("\n").split("\n")
            self.rows.append(tuple(line.translate(OCR_SYMBOLS) for line in lines))
            counts = Counter()
            self.counts.append(counts)
            if frame.get("start_seconds") is not None:
                self.starts.append(frame["start_seconds"])
                self.ends.append(frame.get("end_seconds") or frame["start_seconds"])
            for row, line in enumerate(lines):
                for part, text, structural in _parts(line):
                    literal = structural or requires_literal_match(text.translate(OCR_SYMBOLS))
                    key, positions = _comparison(text, literal)
                    order = len(self.owners)
                    s = _Reading(order, f, frame["id"], row, part, frame.get("start_seconds"),
                                 frame.get("end_seconds"), positions)
                    self.items[order] = OCRCandidate(text, key, positions, (s,), structural, literal)
                    self.by_frame[f].append(order)
                    self.owners.append(order)
                    counts[key] += 1
        self.max_ends = list(accumulate(self.ends, max))
        # 同一行的标题/角色名留在画面上，其他行在更新。这种结构是由实际画面提供的。
        for item in list(self.items.values()):
            s = item.first
            if not item.text.isalpha():
                continue
            overlays = set()
            for f in self.frames_near(s, SLIDE_REPEAT_SECONDS):
                rows = self.rows[f]
                if f == s.frame:
                    continue
                if (len(rows) > 1 and len(self.rows[s.frame]) > 1 and s.row == 0
                        and rows[0] == self.rows[s.frame][0] and rows != self.rows[s.frame]):
                    self.items[s.order] = replace(item, structural=True)
                    break
                if (s.start < self.starts[f] < s.end and not any(item.key in k or k in item.key for k in self.counts[f])):
                    overlays.add(rows)
                if len(overlays) > 1:
                    self.items[s.order] = replace(item, structural=True)
                    break

    def frames_near(self, s, gap):
        if s.start is None or s.end is None:
            return ()
        low = s.start - gap
        left, right = bisect_left(self.max_ends, low), bisect_right(self.starts, s.end + gap)
        return (i for i in range(left, right) if self.ends[i] >= low)

    def neighbors(self, item, gap):
        return {self.owners[i] for s in item.sources for f in self.frames_near(s, gap)
                for i in self.by_frame[f]} - {item.first.order}

    def _same_reading(self, left, right):
        # 比较原始读数的时间，连续显示可以一直延续至最后一个相邻读数。
        a, b = min(((a, b) for a in (left.first, left.sources[-1]) for b in (right.first, right.sources[-1])),
                   key=lambda pair: abs(pair[0].frame - pair[1].frame))
        if _same_frame_overlap(left, right, 0):
            return False
        rows_a, rows_b = self.rows[a.frame], self.rows[b.frame]
        if self.counts[a.frame][left.key] != self.counts[b.frame][left.key]:
            return False
        if self.counts[a.frame][left.key] > 1 and (a.row, a.part) != (b.row, b.part):
            return False
        if left.structural or right.structural or LATIN_WORD.fullmatch(left.text):
            if a.row != b.row or (rows_a != rows_b and (left.structural or right.structural)):
                return False
            if any(left.key not in self.counts[f] for f in range(min(a.frame, b.frame) + 1, max(a.frame, b.frame))):
                return False
        if _near(a, b, OCR_REPEAT_SECONDS):
            return True
        shared = set(rows_a) & set(rows_b)
        return (_near(a, b, SLIDE_REPEAT_SECONDS) and not left.structural and not right.structural
                and len(shared - {""}) >= 2 and 2 * len(shared) >= min(len(rows_a), len(rows_b)))

    def _covers(self, whole, fragment):
        if whole.structural or fragment.structural:
            return None
        pos = _coverage_offset(whole.key, fragment.key, fragment.literal)
        if pos is None or _same_frame_overlap(whole, fragment, pos):
            return None
        end = pos + len(fragment.key)
        if any(_near(a, b, RECOVERY_WINDOW_SECONDS) for a in whole.sources for b in fragment.sources
               if a.at < end and pos < a.at + len(a.positions)):
            return pos
        return None

    def merge(self, base, other, shift, text=None, key=None, positions=None):
        sources = sorted((*base.sources, *(replace(s, at=s.at + shift) for s in other.sources)), key=lambda s: s.order)
        for s in sources:
            self.owners[s.order] = sources[0].order
        del self.items[base.first.order], self.items[other.first.order]
        merged = replace(base, sources=tuple(sources), structural=base.structural or other.structural,
            text=base.text if text is None else text, key=base.key if key is None else key,
            positions=base.positions if positions is None else positions)
        self.items[merged.first.order] = merged
        return merged

    def cover(self, orders):
        pending = deque(sorted(orders, key=lambda i: (-len(self.items[i].key), i)))
        queued = set(pending)
        while pending:
            order = pending.popleft()
            queued.remove(order)
            fragment = self.items.get(order)
            if not fragment or not fragment.key:
                continue
            options, repeats = [], []
            for i in self.neighbors(fragment, SLIDE_REPEAT_SECONDS):
                other = self.items[i]
                if other.key == fragment.key:
                    if self._same_reading(fragment, other):
                        repeats.append(other)
                elif (pos := self._covers(other, fragment)) is not None:
                    options.append((other, pos))
            if options:
                whole, pos = max(options, key=lambda p: (len(p[0].key), -p[0].first.order))
                if not all(other.key in whole.key for other, _ in options):
                    continue
                merged = self.merge(whole, fragment, pos)
            elif repeats:
                other = min(repeats, key=lambda p: (abs(p.start_seconds - fragment.start_seconds), p.first.order))
                first, second = sorted((other, fragment), key=lambda p: p.first.order)
                merged = self.merge(first, second, 0)
            else:
                continue
            affected = (self.neighbors(merged, SLIDE_REPEAT_SECONDS) | {merged.first.order}) - queued
            pending.extend(sorted(affected))
            queued.update(affected)

    def seams(self, left, right):
        if left.structural or right.structural or left.literal or right.literal or not right.key:
            return
        pairs = [(a, b) for a in left.sources if a.at + len(a.positions) == len(left.key)
                 for b in right.sources if b.at == 0 and a.frame < b.frame and _near(a, b, RECOVERY_GAP_SECONDS)]
        if not pairs:
            return
        a, b = min(pairs, key=lambda p: abs(p[0].end - p[1].start))
        for size in range(1, min(len(left.key), len(right.key))):
            overlap = right.key[:size]
            shift = len(left.key) - size
            if not left.key.endswith(overlap) or _same_frame_overlap(left, right, shift):
                continue
            if _cuts_token(left.key, shift) or _cuts_token(right.key, size):
                continue
            weak = (len(overlap) == 1 or left.key.find(overlap) != shift or overlap in right.key[1:]
                    or bool(SENTENCE_END.search(left.text[left.positions[-1]+1:])))
            yield (left.first.order, right.first.order, shift, size, a, b, weak)

    def roll(self, confirm_join):
        outgoing, incoming = defaultdict(list), Counter()
        for left in self.items.values():
            if not left.key or left.structural or left.literal:
                continue
            for i in self.neighbors(left, RECOVERY_GAP_SECONDS):
                for seam in self.seams(left, self.items[i]):
                    outgoing[seam[0]].append(seam)
                    incoming[i] += 1
        confirmed, predecessors = defaultdict(list), Counter()
        for i, choices in outgoing.items():
            left = self.items[i]
            for _, j, shift, size, a, b, weak in choices:
                right = self.items[j]
                offset, end = left.positions[shift], right.positions[size-1] + 1
                if weak or len(choices) > 1 or incoming[j] > 1:
                    # 两侧各有原文，才足以从邻近的另一帧或语音证实这处接缝。
                    context = left.key[shift-1:] + right.key[size:size+1]
                    used_frames = {s.frame for s in (*left.sources, *right.sources)}
                    corroborated = any(context in row for f in self.frames_near(b, RECOVERY_GAP_SECONDS)
                                       if f not in used_frames for row in self.counts[f])
                    if not corroborated and not confirm_join(left.text, right.text, offset, end, a.start, max(a.end, b.end)):
                        continue
                confirmed[i].append((j, shift, size, end))
                predecessors[j] += 1
        used = set()
        for i, choices in confirmed.items():
            if len(choices) != 1:
                continue
            j, shift, size, end = choices[0]
            if predecessors[j] != 1 or i in used or j in used:
                continue
            left, right = self.items[i], self.items[j]
            if left.text[left.positions[-1]+1:] and right.text[end:right.positions[size]]:
                end = right.positions[size]
            text = left.text + right.text[end:]
            positions = left.positions + tuple(len(left.text) + p - end for p in right.positions[size:])
            self.merge(left, right, shift, text, left.key + right.key[size:], positions)
            used.update((i, j))
        return {self.owners[i] for i in used}


def recover_ocr(frames, confirm_join):
    """固定点上的每次变更都减少一个候选。只比较原始时间窗相交或相邻的材料。"""
    index = _LocalOCR(frames)
    index.cover(index.items)
    while merged := index.roll(confirm_join):
        nearby = {i for order in merged for i in index.neighbors(index.items[order], SLIDE_REPEAT_SECONDS)}
        index.cover(merged | nearby)
    return list(index.items.values())
