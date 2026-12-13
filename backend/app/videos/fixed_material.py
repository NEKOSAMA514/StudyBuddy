"""在字幕恢复与口播核对完成后，按真实出现位置归并固定画面行。"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import groupby, pairwise
from statistics import median

from ..recognition.ocr_text import OCR_SYMBOLS, requires_literal_match
from .fixed_fragments import fragment_targets
from .fixed_tracks import is_global, split_runs
from .ocr_recovery import LAYOUT, _comparison, _ocr_line_endings


def _line_key(text):
    normalized = text.translate(OCR_SYMBOLS)
    literal = bool(LAYOUT.search(normalized)) or requires_literal_match(normalized)
    return _comparison(text, literal)[0] if text.strip() else ""


@dataclass(frozen=True, slots=True)
class _Line:
    index: int
    owner: str
    slot: int
    text: str
    key: str
    sources: tuple
    sightings: tuple
    context: frozenset

    @property
    def start(self):
        return self.sightings[0][0]

    @property
    def end(self):
        return max(end for _, end in self.sightings)


def _occurrences(frames, retained):
    order = {record["id"]: index for index, record in enumerate(frames)}
    times = {record["id"]: (record["start_seconds"], record["end_seconds"]) for record in frames}
    raw_rows = {record["id"]: tuple(map(_line_key, _ocr_line_endings(record["text"]).strip("\n").split("\n")))
                for record in frames}
    contexts = [(start, end, frozenset(filter(None, raw_rows[owner]))) for owner, (start, end) in times.items()
                if start is not None and end is not None]
    lines, by_key = [], defaultdict(list)
    for owner in order:
        parts = sorted(retained.get(owner, ()), key=lambda part: (part.row, part.part, part.offset))
        owner_lines = []
        for slot, row in groupby(parts, key=lambda part: part.row):
            row = list(row)
            text = "".join(part.text for part in row)
            key = _line_key(text)
            readings = {(s.frame_id, s.row) for part in row if part.text.strip() for s in part.sources}
            sources = tuple(sorted({source for source, _ in readings}, key=order.__getitem__))
            # 拼接字幕的每个残片都支持原文追溯，只有实际显示该行的读数才证明它持续存在。
            observed = {source for source, row_index in readings if key and key in raw_rows[source][row_index]}
            sightings = tuple(times[source] for source in sources if source in observed)
            context = frozenset(raw_rows[owner][:slot] + raw_rows[owner][slot + 1:]) - {"", key}
            line = _Line(len(lines), owner, slot, text, key, sources, sightings, context)
            lines.append(line)
            owner_lines.append(line)
        counts = Counter(line.key for line in owner_lines)
        for line in owner_lines:
            # 同屏两个位置可有完全相同的文字，例如矩阵中的两行。
            if (line.key and counts[line.key] == 1 and line.sightings
                    and all(start is not None and end is not None for start, end in line.sightings)
                    and all(raw_rows[source].count(line.key) <= 1 for source in line.sources)):
                by_key[line.key].append(line)
    return lines, by_key, contexts


def _groups(by_key, contexts, timeline):
    starts = sorted({start for start, _, _ in contexts})
    cadence = median(b - a for a, b in pairwise(starts)) if len(starts) > 1 else 1
    runs = {key: split_runs(lines, cadence, contexts) for key, lines in by_key.items()}
    global_keys = {key for key, lines in by_key.items()
                   if (len(lines) > 1 or len(lines[0].sightings) > 1)
                   and is_global(lines, timeline, contexts)}
    crops = fragment_targets(by_key, runs, global_keys, cadence)
    leaders = {}
    for key, local_runs in runs.items():
        for run in ([by_key[key]] if key in global_keys else local_runs):
            # 残片按各自得到证实的完整轨迹归组，同文残片不能桥接两段不同的完整文字。
            members = [line for line in run if line.index not in crops]
            if members:
                first = min(line.index for line in members)
                leaders.update((line.index, first) for line in members)
    leaders.update({index: leaders[target] for index, target in crops.items()})
    return leaders


def deduplicate_fixed_lines(records, frames, retained):
    """按行合并来源，再在各自首次出现的原始帧内重建多行材料。"""
    lines, by_key, contexts = _occurrences(frames, retained)
    timed = [(r["start_seconds"], r["end_seconds"]) for r in records
             if r["start_seconds"] is not None and r["end_seconds"] is not None]
    leaders = _groups(by_key, contexts, (min(s for s, _ in timed), max(e for _, e in timed))) if by_key else {}
    group_sources = defaultdict(set)
    for line in lines:
        group_sources[leaders.get(line.index, line.index)].update(line.sources)
    rows = defaultdict(list)
    for leader, sources in group_sources.items():
        # 残片可以补充来源，完整文字仍位于首次支持完整版本的代表材料上。
        first = lines[leader]
        rows[first.owner].append((first.slot, first.text, sources))

    order = {frame["id"]: i for i, frame in enumerate(frames)}
    cleaned = []
    for record in records:
        if record["kind"] != "frame":
            cleaned.append(record)
            continue
        kept = sorted(rows[record["id"]], key=lambda row: row[0])
        text = "\n".join(line for _, line, _ in kept).strip("\n")
        if text.strip():
            material = {**record, "text": text}
            sources = {source for _, _, ids in kept for source in ids}
            if len(sources) > 1:
                owner = record["id"]
                material["source_ids"] = [owner, *sorted(sources - {owner}, key=order.__getitem__)]
                material["source_end_seconds"] = max(frames[order[source]]["end_seconds"] for source in sources)
            cleaned.append(material)
    return cleaned
