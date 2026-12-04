"""准备视频笔记材料并组装模型请求，原始识别记录保留供引用。"""
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import accumulate, count, groupby
from ..recognition.ocr_text import FORMULA_SYMBOLS, OCR_SYMBOLS, requires_literal_match
from .ocr_recovery import (NEGATIONS, OCR_REPEAT_SECONDS, SLIDE_REPEAT_SECONDS, _normalized,
                           _ocr_line_endings, _short_ocr_label, quote_source_text, recover_ocr)


CONTEXT_SECONDS = 60
SPEECH_LINK_SECONDS = 1
SPEECH_BLOCK_SECONDS = 60
MIN_OCR_TEXT_MATCH = 5
EXPRESSION_DELIMITERS = ".,:。!?;；、…“”‘’\"'"


def ocr_request_text(text):
    return _ocr_line_endings(text).replace("\n", " ")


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


def _speech_blocks(speech):
    blocks = []
    for item in speech:
        start, end = item.get("start_seconds"), item.get("end_seconds")
        block = blocks[-1] if blocks else None
        if (block and start is not None and end is not None and
                block["start_seconds"] is not None and block["end_seconds"] is not None and
                max(end, block["end_seconds"]) - block["start_seconds"] <= SPEECH_BLOCK_SECONDS):
            block["fragments"].append(item)
            block["end_seconds"] = max(end, block["end_seconds"])
        else:
            blocks.append({"start_seconds": start, "end_seconds": end, "fragments": [item]})
    return blocks


def _speech_comparison_text(text):
    # 英文标识或表达式内部的点保留，句末和中文词间的点用于排版。
    return re.sub(r"(?<![A-Za-z0-9])[.·]|[.·](?![A-Za-z0-9])", "", _normalized(text).replace("…", ""))


def _join_ocr_parts(parts):
    return "\n".join("".join(text for _, text in line) for _, line in groupby(parts, key=lambda part: part[0]))


def _local_speech_passages(records):
    overlapping = _overlap_lookup(item for item in records if item["kind"] == "speech" and item["text"].strip())

    @lru_cache(maxsize=128)
    def passages_at(start, end):
        if start is None or end is None:
            return ()
        runs = []
        last_end = None
        for item in overlapping(start - SPEECH_LINK_SECONDS, end + SPEECH_LINK_SECONDS):
            if last_end is None or item["start_seconds"] > last_end + SPEECH_LINK_SECONDS:
                runs.append([])
            runs[-1].append(_ocr_line_endings(item["text"]).translate(OCR_SYMBOLS))
            last_end = max(last_end or 0, item["end_seconds"])
        passages = []
        for fragments in runs:
            parts = [_speech_comparison_text(text) for text in fragments]
            seams = frozenset(accumulate(map(len, parts[:-1])))
            passages.append(("".join(fragments), "".join(parts), seams))
        return passages

    return passages_at


def _spoken_duplicate(raw, plain, passages, *, joined=False):
    if not plain or not passages:
        return False
    literal = requires_literal_match(raw)
    if literal or re.search(r"[A-Za-z]", raw):
        # 英文术语保留原词边界；去除空格后的子串可能是另一个标识符。
        candidate = re.sub(r"。+$|(?<=[\u3400-\u9fff])[!?]+$", "", raw.strip())
        minimum = 12 if literal else MIN_OCR_TEXT_MATCH
        return len(plain) >= minimum and any(_literal_in_speech(candidate, spoken) for spoken, _, _ in passages)

    short = len(plain) < MIN_OCR_TEXT_MATCH
    if short and not re.fullmatch(r"[\u3400-\u9fff]{2,}", plain):
        return False
    # 短字幕的内部停顿与原始语音记录边界对齐，才能单独证明跨记录的重复。
    pauses = ()
    if short and len(plain) >= 3:
        pauses = tuple(len(_speech_comparison_text(raw[:m.start()])) for m in re.finditer(r"[,;。!?]", raw))
    for _, speech, seams in passages:
        if plain not in speech:
            continue
        for match in re.finditer(rf"(?<![{NEGATIONS}]){re.escape(plain)}", speech):
            if speech[:match.start()].endswith(("不能", "不会", "没有", "禁止", "不得", "不要", "无法", "不可", "不再")):
                continue
            if not short or joined or any(0 < p < len(plain) and match.start() + p in seams for p in pauses):
                return True
    return False


def _unspoken_parts(parts, passages):
    if not passages:
        return parts
    retained = []
    index = 0
    while index < len(parts):
        raw, last_match = "", index
        for end in range(index, len(parts)):
            part = parts[end]
            if not part.text.strip() or (not part.joined and _short_ocr_label("".join(part.text.split()))):
                break
            raw += part.text
            if part.row != parts[index].row and requires_literal_match(raw):
                break
            plain = _speech_comparison_text(raw)
            if not any(plain in speech for _, speech, _ in passages):
                break
            if _spoken_duplicate(raw, plain, passages, joined=part.joined and end == index):
                last_match = end + 1
        if last_match == index:
            retained.append(parts[index])
        index = max(index + 1, last_match)
    return retained


def clean_detailed_evidence(records):
    """先恢复全片画面文字，再按各候选自身的时间范围与连续语音核对。"""
    passages_at = _local_speech_passages(records)

    def confirm_join(text, start, end):
        return _spoken_duplicate(text, _speech_comparison_text(text), passages_at(start, end), joined=True)

    frames = sorted((item for item in records if item["kind"] == "frame"), key=_start_order)
    frame_order = {item["id"]: index for index, item in enumerate(frames)}
    recovered = defaultdict(list)
    for part in recover_ocr(frames, confirm_join):
        recovered[part.frame_id].append(part)

    cleaned = []
    for item in records:
        if item["kind"] != "frame":
            cleaned.append(item)
            continue
        # 只组合代表帧中相邻且来自同组原图的行句，避免借用其他时刻的语音判断重复。
        parts = []
        for _, group in groupby(recovered[item["id"]], key=lambda part: part.source_ids):
            group = list(group)
            parts.extend(_unspoken_parts(group, passages_at(group[0].start_seconds, group[0].end_seconds)))
        text = _join_ocr_parts((part.row, part.text) for part in parts).strip("\n")
        if not text.strip():
            continue
        material = {**item, "text": text}
        source_ids = {source for part in parts if part.text.strip() for source in part.source_ids}
        if len(source_ids) > 1:
            material["source_ids"] = sorted(source_ids, key=frame_order.__getitem__)
            material["source_end_seconds"] = max(part.end_seconds for part in parts if part.text.strip())
        cleaned.append(material)
    return cleaned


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


def _pack_chapter_primary(records, sources, seen_frames, clipped_lines, speech_numbers, frame_aliases):
    items = sorted(records, key=_start_order)
    speech = [item for item in items if item["kind"] == "speech" and item["text"].strip()]
    blocks = _speech_blocks(speech)
    headings = {}
    for block in blocks:
        identifier = f"New_S{next(speech_numbers)}"
        fragments = block["fragments"]
        headings[fragments[0]["id"]] = f"[{identifier}]"
        sources[identifier] = fragments

    timed_speech = [cue for cue in speech if cue.get("start_seconds") is not None and cue.get("end_seconds") is not None]
    speech_starts = [cue["start_seconds"] for cue in timed_speech]
    frames_at = defaultdict(list)
    for item, text in _chapter_frame_texts(items, seen_frames, clipped_lines):
        identifier = frame_aliases.setdefault(item["id"], f"F{len(frame_aliases) + 1}")
        sources[identifier] = [item]
        # 画面出现在最近一句中时放到句前，停顿中的画面保留自己的时间顺序。
        start = item.get("start_seconds")
        index = bisect_right(speech_starts, start) - 1 if start is not None else -1
        anchor = item["id"]
        if index >= 0 and start <= timed_speech[index]["end_seconds"]:
            anchor = timed_speech[index]["id"]
        frames_at[anchor].append(f"> [{identifier}] {text}")

    lines, spoken = [], []
    for item in items:
        heading = headings.get(item["id"])
        frames = frames_at.pop(item["id"], ())
        if heading or frames:
            if spoken:
                lines.append(" ".join(spoken))
                spoken.clear()
            if heading:
                lines.append(heading)
            lines.extend(frames)
        if item["kind"] == "speech" and (text := item["text"].strip()):
            spoken.append(text)
    if spoken:
        lines.append(" ".join(spoken))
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
    """组装正文发送副本，按章返回短编号与原始依据的映射。"""
    sent = {key: value for key, value in chapter.items() if key not in {
        "start_seconds", "end_seconds", "time_ranges", "clipped_lines", "primary", "context", "facts"}}
    sources, speech_numbers, frame_aliases = {}, count(1), {}
    groups = []
    for group in chapter_material_groups(chapter):
        material, seen_frames = {}, set()
        crossing, preceding = split_chapter_context(group)
        clipped_lines = group.get("clipped_lines", {})
        if "primary" in group or crossing:
            material["primary"] = _pack_chapter_primary([*crossing, *group.get("primary", [])], sources,
                                                       seen_frames, clipped_lines, speech_numbers, frame_aliases)
        if "context" in group:
            material["context"] = _chapter_context_text(preceding, seen_frames, clipped_lines)
        if "facts" in group:
            material["facts"] = group["facts"]
        groups.append(material)
    if len(groups) > 1:
        sent["material_ranges"] = groups
    else:
        sent.update(groups[0])
    return sent, sources
