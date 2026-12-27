"""准备视频笔记材料并组装模型请求，原始识别记录保留供引用。"""
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import accumulate
from ..recognition.ocr_text import FORMULA_SYMBOLS, OCR_SYMBOLS, requires_literal_match
from .fixed_material import deduplicate_fixed_lines
from .ocr_recovery import (NEGATIONS, OCR_REPEAT_SECONDS, SLIDE_REPEAT_SECONDS, _normalized,
                           _ocr_line_endings, quote_source_text, recover_ocr)


CONTEXT_SECONDS = 60
SPEECH_LINK_SECONDS = 1
MATERIAL_PAUSE_SECONDS = 0.24
MATERIAL_FRAME_TAIL_SECONDS = 5
SLIDE_LEAD_SECONDS = 5
MATERIAL_GROUP_CHARS = 180
MATERIAL_TAIL_CHARS = 45
TOPIC_STARTS = ("另一", "那么", "想要", "当然", "比如", "接下来", "下面", "我们再", "再看", "来看",
                "换句话说", "除此之外", "回到", "说到", "现在我们")
EXPRESSION_DELIMITERS = ".,:。!?;；、…“”‘’\"'"
SPEECH_PUNCTUATION = frozenset(".,·。,:，：、;；!?！？…“”‘’\"'")
SPEECH_BOUNDARIES = frozenset(".,。,:，：、;；!?！？…\n")
OCR_CLAUSE_END = re.compile(r'(?:[。!?;；]+|\.(?![A-Za-z\dＡ-Ｚａ-ｚ])|[,，])["’”』」]*')
DEPENDENT_CLAUSE = re.compile(
    r"^(?:如果|假如|假设|倘若|若是|若|只要|只有|除非|即使|哪怕|尽管|虽然|"
    r"无论|不管|既然|一旦|因为|由于|之所以|不是|与其|就|则|那么|才|否则|"
    r"所以|因此|因而|但|不过|却|也|还|仍|再|并且|而且|而非|其中|"
    r"(?:从|自).+(?:起|开始)$|(?:当|等到|在).+(?:时|时候|之前|之后|以前|以后)$)"
)
SPEECH_NEGATION = re.compile(
    rf"(?:[{NEGATIONS}]|不能|不会|没有|禁止|不得|不要|无法|不可|不再|并非|"
    r"(?<![A-Za-z])(?:no|not|never|without))$", re.I
)
CHINESE_NUMBERS = frozenset("零〇一二两三四五六七八九十百千万亿幺")
SPOKEN_WORD = re.compile(r"[A-Za-zＡ-Ｚａ-ｚ][A-Za-zＡ-Ｚａ-ｚ0-9_.-]*")


def ocr_request_text(text):
    return _ocr_line_endings(text).translate(OCR_SYMBOLS).replace("\n", " ")


def evidence_request_text(item):
    return ocr_request_text(item["text"]) if item.get("kind") == "frame" else item["text"]


def outline_source_aliases(records):
    """为当前大纲请求分配来源编号，保留本地证据编号的映射。"""
    counts, aliases = Counter(), {}
    for item in records:
        prefix = "F" if item.get("kind") == "frame" else "S"
        counts[prefix] += 1
        aliases[item["id"]] = f"{prefix}{counts[prefix]}"
    return aliases


def find_source_quote(quote, sources, *, legacy_ocr_line_join=False):
    for item in sources:
        candidate, source = quote, quote_source_text(item)
        if item.get("kind") == "frame":
            candidate = _ocr_line_endings(quote).translate(OCR_SYMBOLS)
            if legacy_ocr_line_join:
                candidate, source = candidate.replace("\n", ""), source.replace("\n", "")
        if candidate and candidate in source:
            return candidate
    return None


def _start_order(item):
    start = item.get("start_seconds")
    return (start is None, start)


def preceding_context(evidence, start):
    """取起点前一分钟，保留跨过窗口起点的整条识别记录。"""
    left = max(0, start - CONTEXT_SECONDS)
    return [item for item in evidence if item["start_seconds"] < start and
            (item["start_seconds"] >= left or item["end_seconds"] > left)]


def _overlap_lookup(records):
    timed = sorted((item for item in records if item.get("start_seconds") is not None and
                    item.get("end_seconds") is not None), key=_start_order)
    starts = [item["start_seconds"] for item in timed]
    # 即使短片段落在长片段内，也保留仍有时间交集的长片段。
    ends = list(accumulate((item["end_seconds"] for item in timed), max))

    def overlapping(start, end):
        left, right = bisect_left(ends, start), bisect_right(starts, end)
        return [item for item in timed[left:right] if item["end_seconds"] >= start]

    return overlapping


def _speech_at_frames(frames, records, tolerance):
    overlapping = _overlap_lookup(item for item in records if item["kind"] == "speech")
    for frame in frames:
        t = frame["start_seconds"]
        yield frame, overlapping(t - tolerance, t + tolerance)


def _expression_edge(char):
    return (char.isdigit() or char in FORMULA_SYMBOLS + "." or
            (char.isalpha() and not "\u3400" <= char <= "\u9fff"))


def _literal_in_speech(candidate, speech):
    if candidate not in speech:
        return False
    starts_expression = _expression_edge(candidate[0])
    ends_expression = _expression_edge(candidate[-1]) or candidate[-1] in ",:"
    pattern = rf"(?<![{NEGATIONS}]){re.escape(candidate)}"
    for match in re.finditer(pattern, speech):
        before = speech[:match.start()].rpartition("\n")[2].rstrip()
        after = speech[match.end():].partition("\n")[0].lstrip()
        # 空格、千位分隔和单位可能仍属于同一表达式，只有明确的边界才允许去重。
        if starts_expression and before and (
                _expression_edge(before[-1]) or before.endswith(("正", "负")) or re.search(r"\d[^\S\r\n]*[,:]$", before)):
            continue
        if ends_expression and after and (after[0] not in EXPRESSION_DELIMITERS or re.match(r"[.,:][^\S\r\n]*\d", after)):
            continue
        return True
    return False


def _without_repeated_lines(lines, current, previous, gap):
    minimum = 6 if gap <= OCR_REPEAT_SECONDS else 12
    repeats = {line for line, count in current.items()
               if previous[line] == count and len(_normalized(line)) >= minimum}
    if gap <= OCR_REPEAT_SECONDS or (len(repeats) >= 2 and
            2 * sum(map(len, repeats)) >= sum(map(len, current))):
        return [line for line in lines if line.strip() not in repeats]
    return lines


# 只折叠短时间连续画面中的重复行，以及同一时刻已经出现在转录中的字幕。
def deduplicate_ocr(payload):
    if "chapters" in payload:
        return {**payload, "chapters": [deduplicate_ocr(chapter) for chapter in payload["chapters"]]}
    if "chapter" in payload:
        return {**payload, "chapter": deduplicate_ocr(payload["chapter"])}
    keys = [key for key in ("evidence", "primary", "context") if key in payload]
    if not keys:
        return payload

    result, primary_frames = dict(payload), set()
    for key in keys:
        items = payload[key]
        frames = [item for item in items if item["kind"] == "frame" and "start_seconds" in item]
        overlapping = {frame["id"]: speech for frame, speech in _speech_at_frames(frames, items, 0)} if frames else {}
        previous_time, previous_text, previous_lines = None, None, Counter()
        retained = []
        for item in items:
            if item["kind"] != "frame":
                retained.append(item)
                continue
            frame_text = item["text"].translate(OCR_SYMBOLS)
            identity = (item["id"], frame_text)
            if key == "context" and identity in primary_frames:
                continue
            if key != "context":
                primary_frames.add(identity)
            start = item.get("start_seconds")
            gap = start - previous_time if start is not None and previous_time is not None else float("inf")
            spoken = [_ocr_line_endings(record["text"]).translate(OCR_SYMBOLS)
                      for record in overlapping.get(item["id"], [])]
            normalized_speech = [_normalized(text) for text in spoken]
            visible = []
            for line in frame_text.splitlines(keepends=True):
                text = line.strip()
                if spoken and len(plain := _normalized(text)) >= 6:
                    # 数字和公式只作原文匹配，保留符号与小数点。
                    literal = requires_literal_match(text)
                    candidate, voices = (text, spoken) if literal else (plain, normalized_speech)
                    # 短标签碰巧出现在同期口播时，仍保留对应画面。
                    if len(plain) < 12:
                        repeated = candidate in voices
                    elif literal:
                        repeated = any(_literal_in_speech(candidate, voice) for voice in voices)
                    else:
                        repeated = any(candidate in voice for voice in voices)
                    if repeated:
                        continue
                visible.append(line)
            visible_text = "".join(visible).strip("\r\n")
            current = Counter(line.strip() for line in visible)
            text = visible_text
            if 0 <= gap <= OCR_REPEAT_SECONDS and visible_text == previous_text:
                text = ""
            elif 0 <= gap <= SLIDE_REPEAT_SECONDS:
                # 同一帧内的重复行成组处理，保留出现次数变化的表格与矩阵行。
                # 稀疏采样时，多行长文字相同才视为同一页的持续画面。
                text = "".join(_without_repeated_lines(visible, current, previous_lines, gap)).strip("\r\n")
            previous_time, previous_text, previous_lines = start, visible_text, current
            if text.strip():
                retained.append({**item, "text": text})
        result[key] = retained
    if "anchors" in payload and "evidence" in payload:
        retained_ids = {item["id"] for item in result["evidence"]}
        result["anchors"] = [item for item in payload["anchors"] if item["id"] in retained_ids]
    return result


def nearby_speech_ids(primary, context):
    frames = [item for item in primary if item["kind"] == "frame" and "start_seconds" in item]
    if not frames:
        return {}
    links = {}
    for frame, nearby in _speech_at_frames(frames, [*primary, *context], SPEECH_LINK_SECONDS):
        if not nearby:
            continue
        t = frame["start_seconds"]
        closest = min(nearby, key=lambda item: (max(item["start_seconds"] - t, t - item["end_seconds"], 0),
                                               abs(item["start_seconds"] - t)))
        links[frame["id"]] = closest["id"]
    return links


def align_slide_starts(starts, evidence, times, end):
    """仅将紧邻口播、提前翻页且正文吻合的整页画面划给下一章。"""
    def hits(lines, left, right):
        speech = "".join(_speech_comparison_text(item["text"]).casefold()
                         for item in evidence[left:right] if item["kind"] == "speech")
        return {line for line in lines if line in speech}

    for i in range(1, len(starts)):
        start, owner = starts[i]
        pos = bisect_left(times, start)
        frame = evidence[pos - 1]
        shown = times[pos - 1]
        # 不拆同刻材料，不移动显式锚点或夹在画面和边界之间的其他记录。
        if (frame["kind"] != "frame" or evidence[pos]["kind"] != "speech"
                or shown <= starts[i - 1][0] or times[pos - 2] == shown
                or start - shown > SLIDE_LEAD_SECONDS):
            continue
        stop = min(frame["end_seconds"], starts[i + 1][0] if i + 1 < len(starts) else end)
        if stop - start <= start - shown:
            continue
        lines = {_speech_comparison_text(line).casefold() for line in frame["text"].splitlines()}
        lines = {line for line in lines if len(line) >= 8}
        if len(lines) < 2:
            continue
        after = hits(lines, pos, bisect_left(times, stop))
        before = hits(lines, bisect_left(times, starts[i - 1][0]), pos)
        if len(after - before) >= 2 and len(after) > len(before):
            starts[i] = (shown, owner)


def _speech_offsets(text):
    offsets = []
    for index, char in enumerate(text):
        if char.isspace():
            continue
        if char in SPEECH_PUNCTUATION:
            before, after = text[index - 1:index], text[index + 1:index + 2]
            if char in ".·" and before.isascii() and before.isalnum() and after.isascii() and after.isalnum():
                offsets.append(index)
            elif char in ".,:，：" and before.isdigit() and after.isdigit():
                offsets.append(index)
            continue
        offsets.append(index)
    return offsets


def _speech_comparison_text(text):
    text = text.translate(OCR_SYMBOLS)
    return "".join(text[index] for index in _speech_offsets(text))


@dataclass(frozen=True, slots=True)
class _SpeechPassage:
    raw: str
    plain: str
    offsets: list[int]
    edges: set[int]
    cues: list[tuple[int, int, float, float]]


@dataclass(frozen=True, slots=True)
class _SpeechWindow:
    start: float
    end: float
    observed_start: float
    observed_end: float
    passages: tuple[_SpeechPassage, ...]


def _speech_edges(raw, offsets):
    kept = set(offsets)
    return {bisect_left(offsets, index) for index, char in enumerate(raw)
            if char in SPEECH_BOUNDARIES and index not in kept}


def _speech_passage(records):
    raw_fragments, offsets, cues, raw_length = [], [], [], 0
    for item in records:
        text = _ocr_line_endings(item["text"]).translate(OCR_SYMBOLS)
        fragment = _speech_offsets(text)
        if fragment:
            first = len(offsets)
            offsets.extend(raw_length + index for index in fragment)
            cues.append((first, len(offsets), item["start_seconds"], item["end_seconds"]))
        raw_fragments.append(text)
        raw_length += len(text) + 1
    raw = "\n".join(raw_fragments)
    edges = _speech_edges(raw, offsets) | {0, len(offsets)}
    return _SpeechPassage(raw, "".join(raw[index] for index in offsets), offsets, edges, cues)


def _local_speech_passages(records):
    overlapping = _overlap_lookup(item for item in records if item["kind"] == "speech" and item["text"].strip())

    @lru_cache(maxsize=128)
    def search(start, end):
        runs = []
        last_end = None
        for item in overlapping(start, end):
            # 明显分开的口播或彼此覆盖的独立识别记录不能接成一句。
            if last_end is None or abs(item["start_seconds"] - last_end) > SPEECH_LINK_SECONDS:
                runs.append([])
                last_end = item["end_seconds"]
            else:
                last_end = max(last_end, item["end_seconds"])
            runs[-1].append(item)
        return tuple(_speech_passage(run) for run in runs)

    def passages_at(start, end, text):
        if start is None or end is None:
            return _SpeechWindow(0, 0, 0, 0, ())
        # 普通字幕先查前十秒、后三秒。较长字幕按约四字/秒估算已说过的部分，
        # 其中重组材料自身的显示时长已经在查询区间内。
        span = end - start
        lead = max(10, min(30, len(_speech_comparison_text(text)) / 4 - span))
        return _SpeechWindow(start - lead, end + 3, start, end, search(start - lead, end + 3))

    return passages_at


def _occurrence_time(passage, start, end):
    # 只用命中所覆盖的语音，并以字符位置估计长识别段内部的时间。
    first = last = None
    for left, right, begin, finish in passage.cues:
        if right > start and left < end:
            seconds_per_char = (finish - begin) / (right - left)
            if first is None:
                first = begin + (max(left, start) - left) * seconds_per_char
            last = begin + (min(right, end) - left) * seconds_per_char
    return first, last


def _same_speech_expression(candidate, passage, start, end):
    first, last = passage.offsets[start], passage.offsets[end - 1] + 1
    before = passage.raw[:first].rstrip()
    after = passage.raw[last:].lstrip()
    if SPEECH_NEGATION.search(before):
        return False
    if before and before[-1] in CHINESE_NUMBERS and candidate[0] in CHINESE_NUMBERS:
        return False
    if after and candidate[-1] in CHINESE_NUMBERS and (after[0] in CHINESE_NUMBERS or after[0] in "点半分秒岁次个"):
        return False
    if not (requires_literal_match(candidate) or
            any(char.isalpha() and _expression_edge(char) for char in candidate)):
        return True
    if passage.raw[first:last].replace("\n", " ") != candidate.replace("\n", " "):
        return False
    # 数值、公式和标识符内的边界也影响含义。
    if _expression_edge(candidate[0]) and before and (
            _expression_edge(before[-1]) or before.endswith(("正", "负"))
            or re.search(r"\d\s*[,:]$", before)):
        return False
    return not (_expression_edge(candidate[-1]) and after
                and (after[0] not in EXPRESSION_DELIMITERS or re.match(r"[.,:]\s*\d", after)))


def _spoken_duplicate(raw, window, *, left_cut=False, right_cut=False, bridge=False):
    if not window.passages:
        return False
    raw = raw.translate(OCR_SYMBOLS)
    offsets = _speech_offsets(raw)
    if not offsets:
        return False
    plain = "".join(raw[index] for index in offsets)
    candidate = raw[offsets[0]:offsets[-1] + 1]
    pauses = _speech_edges(raw, offsets) - {0, len(plain)}
    for passage in window.passages:
        for match in re.finditer(rf"(?={re.escape(plain)})", passage.plain):
            start, end = match.start(), match.start() + len(plain)
            begins, ends = start in passage.edges, end in passage.edges
            if (left_cut and not begins) or (right_cut and not ends):
                continue
            if not bridge and SPOKEN_WORD.fullmatch(candidate) and not (begins and ends):
                continue
            if not _same_speech_expression(candidate, passage, start, end):
                continue
            first, last = _occurrence_time(passage, start, end)
            anchored = bridge or begins or ends or any(start + pause in passage.edges for pause in pauses)
            # 无语句边界时，只有与画面同期的连续文字才能佐证匹配。
            lead = 1 + len(plain) / 2
            earliest = max(window.start, window.observed_start - lead) if anchored else window.observed_start - SPEECH_LINK_SECONDS
            latest = window.end if anchored else window.observed_end + SPEECH_LINK_SECONDS
            if first is not None and last >= earliest and first <= latest:
                return True
    return False


def _spoken_join(left, right, overlap_left_offset, overlap_right_end, passages):
    """以接缝两侧相邻文字核对拼接，避开远处的识别差异。"""
    before = _speech_comparison_text(left[:overlap_left_offset])
    after = _speech_comparison_text(right[overlap_right_end:])
    if not before or not after:
        return False
    # 在同一段语音中既要有左帧独有的文字，也要有右帧独有的文字。
    # 英文以整词核对，避免词内重合被当成字幕衔接。
    tail = re.search(r"[A-Za-z0-9_]+$|.$", before)[0]
    head = re.match(r"[A-Za-z0-9_]+|.", after)[0]
    return _spoken_duplicate(tail + right[:overlap_right_end] + head, passages, bridge=True)


def _clause_cuts(raw):
    text = raw.translate(OCR_SYMBOLS)
    cuts = [(0, False)]
    clause_start = 0
    for match in OCR_CLAUSE_END.finditer(text):
        end = match.end()
        if end == len(text):
            break
        mark = match[0][0]
        if mark in ",，" and text[match.start() - 1:match.start()].isdigit() and text[end:end + 1].isdigit():
            continue
        if mark not in ",，;；":
            cuts.append((end, False))
        elif (not DEPENDENT_CLAUSE.search(text[clause_start:match.start()].strip())
              and not DEPENDENT_CLAUSE.search(text[end:].lstrip())):
            cuts.append((end, mark in ",，"))
        clause_start = end
    return cuts + [(len(text), False)]


def _unspoken_parts(parts, passages_at):
    retained = []
    index = 0
    while index < len(parts):
        part = parts[index]
        if part.structural or not part.text.strip():
            retained.append(part)
            index += 1
            continue
        start, end = part.start_seconds, part.end_seconds
        raw, last_match = part.text, index
        for next_index in range(index, len(parts)):
            if next_index > index:
                following = parts[next_index]
                # 仅同一时间内的连续视觉行可当作换行的口播字幕。
                if (following.structural or not following.text.strip() or following.row != parts[next_index - 1].row + 1
                        or (following.start_seconds, following.end_seconds) != (start, end)
                        or re.search(r"[。!?;；][\"'”’」』]*\s*$", raw.translate(OCR_SYMBOLS))
                        or requires_literal_match(raw + following.text)):
                    break
                raw += "\n" + following.text
            if _spoken_duplicate(raw, passages_at(start, end, raw)):
                last_match = next_index + 1
        if last_match > index:
            index = last_match
            continue

        # 同一行中的公式、单位或表格数值可能属于同一表达式。逐行完整核对后保留差异行。
        cuts = [(0, False), (len(part.text), False)] if part.literal else _clause_cuts(part.text)
        cursor, kept_from = 0, 0
        while cursor + 1 < len(cuts):
            left, left_cut = cuts[cursor]
            for right_index in range(len(cuts) - 1, cursor, -1):
                right, right_cut = cuts[right_index]
                if left == 0 and right == len(part.text):
                    continue
                candidate = part.text[left:right]
                if _spoken_duplicate(candidate, passages_at(start, end, candidate),
                                     left_cut=left_cut, right_cut=right_cut):
                    if kept_from < left:
                        retained.append(part.slice(kept_from, left))
                    kept_from, cursor = right, right_index
                    break
            else:
                cursor += 1
        if kept_from < len(part.text):
            retained.append(part.slice(kept_from, len(part.text)) if kept_from else part)
        index += 1
    return retained


def clean_detailed_evidence(records):
    """先恢复全片画面文字，再按各候选自身的时间范围与连续语音核对。"""
    passages_at = _local_speech_passages(records)

    def confirm_join(left, right, left_offset, right_end, start, end):
        passages = passages_at(start, end, left + right[right_end:])
        return _spoken_join(left, right, left_offset, right_end, passages)

    frames = sorted((item for item in records if item["kind"] == "frame"), key=_start_order)
    recovered = defaultdict(list)
    for part in recover_ocr(frames, confirm_join):
        recovered[part.frame_id].append(part)

    retained = defaultdict(list)
    for group in recovered.values():
        group.sort(key=lambda part: (part.row, part.part, part.offset))
        for part in _unspoken_parts(group, passages_at):
            # 局部去重后，最早能支持剩余文字的帧可能已经变化。
            retained[part.frame_id].append(part)

    return deduplicate_fixed_lines(records, frames, retained)


def _chapter_frame_texts(items, seen_frames, clipped_lines):
    available = {item["id"] for item in items} - seen_frames if clipped_lines else set()
    for item in items:
        if item["kind"] != "frame" or item["id"] in seen_frames:
            continue
        seen_frames.add(item["id"])
        text = item["text"]
        if clips := clipped_lines.get(item["id"]):
            # 只有前后完整读数都进入本组时才省略中间的裁切残片。
            removed = {line for line, before, after in clips if before in available and after in available}
            text = "\n".join(line for index, line in enumerate(text.split("\n")) if index not in removed)
        if text.strip():
            yield item, ocr_request_text(text)


def _chapter_units(items, frames):
    """画面跟随它出现时的原始语音。停顿中独立出现的画面单列，避免归给下一位讲者。"""
    speech = [item for item in items if item["kind"] == "speech" and item["text"].strip()]
    starts = [cue["start_seconds"] for cue in speech if cue.get("start_seconds") is not None]
    attached, standalone = defaultdict(list), defaultdict(list)
    for frame, text in frames:
        start = frame.get("start_seconds")
        # 开始时间相同取后一条。没有时间戳时不推断语音与画面的对应关系。
        if start is None or not starts:
            standalone[len(speech)].append((frame, text))
            continue
        index = bisect_right(starts, start)
        previous_end = speech[index - 1].get("end_seconds") if index else None
        if index == len(starts) and (previous_end is None or start - previous_end > MATERIAL_FRAME_TAIL_SECONDS):
            # 末句后短暂显示的演算结果仍随讲解，长时间无口播的片尾画面另组。
            standalone[index].append((frame, text))
        elif index == len(starts) or (previous_end is not None and start <= previous_end):
            attached[index - 1].append((frame, text))
        elif attached[index] or starts[index] - (frame.get("end_seconds") or start) <= SPEECH_LINK_SECONDS:
            # 下一句开始时仍可见的画面，以及其后的画面，保持原先的次序。
            attached[index].append((frame, text))
        elif previous_end is not None and start - previous_end <= SPEECH_LINK_SECONDS:
            attached[index - 1].append((frame, text))
        else:
            standalone[index].append((frame, text))

    for index in range(len(speech) + 1):
        # 无语音区间也需要可引用的组号，按完整画面累计，不切开公式或表格。
        independent = standalone.get(index, [])
        first = size = 0
        for end, (_, text) in enumerate(independent, 1):
            size += len(text)
            if size >= MATERIAL_GROUP_CHARS or end == len(independent):
                yield None, independent[first:end]
                first, size = end, 0
        if index < len(speech):
            yield speech[index], attached[index]


def _speech_gap(left, right):
    if left is None or right is None or left.get("end_seconds") is None or right.get("start_seconds") is None:
        return float("inf")
    return round(right["start_seconds"] - left["end_seconds"], 3)


def _starts_material_group(units, index, length, remaining, comparison, labels):
    cue, frames = units[index]
    previous = units[index - 1][0]
    gap = _speech_gap(previous, cue)
    if abs(gap) > SPEECH_LINK_SECONDS:
        return True
    if any(text in labels for _, text in frames):
        return True

    last, first = previous["text"].rstrip(), cue["text"].lstrip()
    incomplete = last.endswith(("这个", "这些", "那个", "那些", "在于", "因为", "所以", "为了", "情况下"))
    # 字幕短停顿只作提示。连续停顿时，避免把中间一句单独切成小组。
    if gap >= MATERIAL_PAUSE_SECONDS and length >= 24 and remaining >= 12 and not incomplete:
        following = units[index + 1][0] if index + 1 < len(units) else None
        if length >= 80 or _speech_gap(cue, following) < MATERIAL_PAUSE_SECONDS:
            return True
    # 连续口播优先找话题和句末，其次考虑新画面。仅按长度分组时保留短尾句。
    if not comparison and length >= 50:
        if last.endswith(("。", "！", "？", "!", "?", "吗")) or first.startswith(TOPIC_STARTS):
            return True
        if (length >= 100 and remaining >= MATERIAL_TAIL_CHARS and frames and not incomplete
                and not first.startswith(("也", "以及", "因为", "所以", "然后", "其次", "最后", "但是", "而且", "并且"))):
            return True
    return length >= MATERIAL_GROUP_CHARS and remaining >= MATERIAL_TAIL_CHARS


def _pack_chapter_primary(records, sources, seen_frames, clipped_lines, writing_mode):
    items = sorted(records, key=_start_order)
    units = list(_chapter_units(items, _chapter_frame_texts(items, seen_frames, clipped_lines)))
    comparison = writing_mode == "多对象比较"
    labels = set()
    if comparison:
        # 同一短标签反复出现可能提示角色切换，不据此推断台词归属。
        counts = Counter(text for _, frames in units for _, text in frames if re.fullmatch("[A-Za-z]{3,15}", text))
        labels = {text for text, n in counts.items() if n > 1 or (text.isupper() and len(text) <= 10)}

    lines = []

    def write_group(group):
        speech = [cue for cue, _ in group if cue is not None]
        frames = [pair for _, images in group for pair in images]
        identifier = f"M{len(sources) + 1}"
        sources[identifier] = speech + [item for item, _ in frames]
        lines.append(" ".join([f"[{identifier}]"] + [cue["text"].strip() for cue in speech]))
        lines.extend(f"> {text}" for _, text in frames)

    sizes = [len(cue["text"].strip()) if cue else 0 for cue, _ in units]
    remaining = sum(sizes)
    start = length = 0
    for index, size in enumerate(sizes):
        if index and _starts_material_group(units, index, length, remaining, comparison, labels):
            write_group(units[start:index])
            start, length = index, 0
        length += size
        remaining -= size
    if units:
        write_group(units[start:])
    return "\n".join(lines)


def chapter_material_groups(chapter):
    """恢复各区间的主材料、原始前文及提取事实。"""
    ranges = chapter.get("time_ranges", ())
    if not ranges:
        return [chapter]
    if len(ranges) == 1:
        return [{**chapter, **ranges[0]}]

    facts = defaultdict(list)
    for fact in chapter.get("facts", []):
        facts[fact["range_index"]].append({"text": fact["text"]})
    groups = []
    by_start = lambda item: item["start_seconds"]
    for index, interval in enumerate(ranges):
        start, end = interval["start_seconds"], interval["end_seconds"]
        group = {**interval, "range_index": index}
        if "context" in chapter:
            group["context"] = preceding_context(chapter["context"], start)
        if "primary" in chapter:
            primary = chapter["primary"]
            left = bisect_left(primary, start, key=by_start)
            # 对应视频末尾的瞬时记录在最后一个区间的已分配主材料中。
            boundary = bisect_right if index == len(ranges) - 1 else bisect_left
            right = boundary(primary, end, lo=left, key=by_start)
            group["primary"] = primary[left:right]
        if "facts" in chapter:
            group["facts"] = facts[index]
        group["clipped_lines"] = chapter.get("clipped_lines", {}).get(index, {})
        groups.append(group)
    return groups


def split_chapter_context(group):
    """将区间起点仍可见的画面与其余前文分开。"""
    start = group.get("start_seconds")
    crossing, preceding = [], []
    for item in group.get("context", []):
        frame_start, frame_end = item.get("start_seconds"), item.get("end_seconds")
        if (item["kind"] == "frame" and start is not None and frame_start is not None and frame_end is not None
                and frame_start < start <= frame_end):
            crossing.append(item)
        else:
            preceding.append(item)
    return crossing, preceding


def _chapter_context_text(records, seen_frames, clipped_lines):
    items = sorted(records, key=_start_order)
    frames = {item["id"]: text for item, text in _chapter_frame_texts(items, seen_frames, clipped_lines)}
    parts, previous_kind = [], None
    for item in items:
        kind = item["kind"]
        text = item["text"].strip() if kind == "speech" else frames.pop(item["id"], "")
        if not text:
            continue
        if parts:
            parts.append(" " if previous_kind == kind == "speech" else "\n")
        parts.append(text)
        previous_kind = kind
    return "".join(parts)


def pack_chapter_material(chapter):
    """返回章节主体、按区间排列的前文和本章的依据编号映射。"""
    sent = {key: value for key, value in chapter.items() if key not in {
        "start_seconds", "end_seconds", "time_ranges", "clipped_lines", "primary", "context", "facts"}}
    sources = {}
    groups, context_texts = [], []
    for group in chapter_material_groups(chapter):
        material, seen_frames = {}, set()
        crossing, preceding = split_chapter_context(group)
        clipped_lines = group.get("clipped_lines", {})
        if "primary" in group or crossing:
            material["primary"] = _pack_chapter_primary([*crossing, *group.get("primary", [])], sources,
                                                       seen_frames, clipped_lines, chapter.get("writing_mode"))
        context_texts.append(_chapter_context_text(preceding, seen_frames, clipped_lines))
        if "facts" in group:
            material["facts"] = group["facts"]
        groups.append(material)
    if len(groups) > 1:
        sent["material_ranges"] = groups
    else:
        sent.update(groups[0])
    return sent, context_texts, sources


def pack_chapter_batch(chapters):
    context, bodies = [], []
    for chapter in chapters:
        body, context_texts, _ = pack_chapter_material(chapter)
        bodies.append(body)
        for index, text in enumerate(context_texts):
            if text:
                context.append({"chapter_id": chapter["chapter_id"], "range_index": index, "text": text})
    return {"context": context, "chapters": bodies}
