"""按原文与大纲请求预算分段；正文另取章前一分钟的原始证据。"""
from bisect import bisect_left, bisect_right
from itertools import groupby
from ..analysis.budgets import DEFAULT_INPUT_TEXT_LIMIT
from .model_input import CONTEXT_SECONDS, SPEECH_LINK_SECONDS, evidence_request_text, nearby_speech_ids, preceding_context

FLOW_VERSION = "video-flow-v26-cleaned-ocr-provenance"
CONCISE_FLOW_VERSION = "video-flow-v20-30-minute-segments"


def generation_flow(note_style):
    return CONCISE_FLOW_VERSION if note_style == "concise" else FLOW_VERSION


def outline_overhead(model, video_title="", context=None):
    payload = {"evidence": [], "context": context or {}}
    if video_title:
        payload["video_title"] = video_title
    return model.input_characters("outline", payload) + model.repair_input_reserve


class SegmentPlan:
    def __init__(self, evidence, duration):
        self.duration = duration
        self.starts, self.ends, self.offsets, self.characters = [], [], [0], [0]
        times = {item["id"]: item["start_seconds"] for item in evidence}
        linked_ends = {}
        for frame, speech in nearby_speech_ids(evidence, ()).items():
            left, right = sorted((times[frame], times[speech]))
            linked_ends[left] = max(linked_ends.get(left, left), right)

        linked_end = float("-inf")
        for seconds, records in groupby(evidence, key=lambda item: item["start_seconds"]):
            group = list(records)
            characters = sum(len(evidence_request_text(item)) for item in group)
            end = max(item["end_seconds"] for item in group)
            # 一次顺序扫描合并有交集的口播与画面；视频末尾的取样点随上一组。
            if self.starts and (seconds <= linked_end or seconds == duration):
                self.ends[-1] = max(self.ends[-1], end)
                self.offsets[-1] += len(group)
                self.characters[-1] += characters
            else:
                self.starts.append(seconds)
                self.ends.append(max(end, self.ends[-1]) if self.ends else end)
                self.offsets.append(self.offsets[-1] + len(group))
                self.characters.append(self.characters[-1] + characters)
            linked_end = max(linked_end, linked_ends.get(seconds, seconds))

    def ranges(self, start, room, later_room=None):
        """返回时间范围与证据下标，下一段按实际容量切分，后续段数按可用信息估计。"""
        starts, offsets, characters = self.starts, self.offsets, self.characters
        first_group = bisect_left(starts, start)
        if characters[-1] - characters[first_group] <= room:
            return False, [(start, self.duration, offsets[first_group], offsets[-1])]

        if later_room is None:
            later_room = room
        last_group = len(starts)

        def fitting_end(first_group, capacity):
            # 超长单组沿用段内提取流程。
            limit = characters[first_group] + capacity
            if characters[first_group + 1] > limit:
                return first_group + 1
            return bisect_right(characters, limit, lo=first_group + 1) - 1

        # 从末尾向前尽量装满续段，得到保留指定段数时可用的最早切点。
        latest_end = fitting_end(first_group, room)
        earliest_ends = [last_group]
        while earliest_ends[-1] > latest_end:
            end = earliest_ends[-1]
            left = bisect_left(characters, characters[end] - later_room, lo=first_group, hi=end)
            earliest_ends.append(min(left, end - 1))

        ranges = []
        for remaining in range(len(earliest_ends) - 1, -1, -1):
            left = max(first_group + 1, earliest_ends[remaining])
            right = min(latest_end, last_group - remaining)
            next_group = left
            if left < right:
                average = (characters[-1] - characters[first_group]) / (remaining + 1)
                target = characters[first_group] + average
                middle = bisect_left(characters, target, lo=left, hi=right + 1)
                nearest = min((max(left, middle - 1), min(right, middle)), key=lambda i: abs(characters[i] - target))
                # 在接近平均容量的切点中优先选停顿。
                tolerance = max(average / 10, abs(characters[nearest] - target))
                first_cut = bisect_left(characters, target - tolerance, lo=left, hi=nearest)
                last_cut = bisect_right(characters, target + tolerance, lo=nearest + 1, hi=right + 1)
                next_group = min(range(first_cut, last_cut), key=lambda i: (
                    -max(0, starts[i] - self.ends[i - 1] - SPEECH_LINK_SECONDS), abs(characters[i] - target)))
            end = starts[next_group] if remaining else self.duration
            ranges.append((start, end, offsets[first_group], offsets[next_group]))
            first_group, start = next_group, end
            if remaining:
                latest_end = fitting_end(first_group, later_room)
        return len(ranges) > 1, ranges


def split_segments(evidence, duration, limit=None, overhead=0):
    limit = DEFAULT_INPUT_TEXT_LIMIT if limit is None else limit
    segmented, ranges = SegmentPlan(evidence, duration).ranges(0.0, limit - overhead)
    return segmented, [{"index": index, "start_seconds": start, "end_seconds": end, "primary": evidence[left:right]}
                       for index, (start, end, left, right) in enumerate(ranges, 1)]
