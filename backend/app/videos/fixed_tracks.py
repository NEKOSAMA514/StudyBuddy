"""用原始帧时间和共现文字区分固定画面的局部与全片持续。"""
from bisect import bisect_left, bisect_right
from itertools import chain, pairwise
from statistics import median


def _compact_label(key):
    compact = "".join(char for char in key if char.isalnum())
    return len(compact) <= 5 or (len(compact) <= 12 and key.isascii() and len(key.split()) == 1)


def _dwell(line, step):
    start, end = line.sightings[0]
    longest = end - start
    for following_start, following_end in line.sightings[1:]:
        if following_start > end + step:
            start, end = following_start, following_end
        else:
            end = max(end, following_end)
        longest = max(longest, end - start)
    return longest


def _frame_start(frame):
    return frame[0]


def _nearest_sightings(left, right):
    i = j = 0
    closest = (float("inf"), 0, 0)
    while i < len(left) and j < len(right):
        a, b = left[i]
        c, d = right[j]
        earlier_end, later_start = min(b, d), max(a, c)
        gap = later_start - earlier_end
        if gap <= 0:
            return 0, earlier_end, later_start
        closest = min(closest, (gap, earlier_end, later_start))
        if b < d:
            i += 1
        else:
            j += 1
    return closest


def _other_label_in_gap(key, contexts, visible, left, right):
    first = bisect_left(contexts, left, key=_frame_start)
    last = bisect_left(contexts, right, lo=first, key=_frame_start)
    between = contexts[first:last]
    still_visible = {at for at, _, rows in between if key in rows}
    for at, _, rows in between:
        if at not in still_visible and len(rows) == 1 and _compact_label(next(iter(rows))):
            index = bisect_right(visible, at, key=_frame_start) - 1
            if index < 0 or visible[index][1] < at:
                return True
    return False


def split_runs(lines, cadence, contexts=()):
    """以同一行的相邻读数为单位，给有连续支持的读数适当容忍漏读。"""
    if not lines:
        return []
    lines = sorted(lines, key=lambda line: (line.start, line.slot))
    step = min(2, max(1, 1.25 * cadence))
    bridge = min(8, 5 * step)
    label = _compact_label(lines[0].key)
    dwell = [_dwell(line, step) for line in lines]
    gaps = [_nearest_sightings(left.sightings, right.sightings) for left, right in zip(lines, lines[1:])]
    visible = _visible_intervals(sighting for line in lines for sighting in line.sightings) if label else ()
    runs = [[lines[0]]]
    for i, (left, right, (gap, earlier_end, later_start)) in enumerate(zip(lines, lines[1:], gaps)):
        shared = left.context & right.context
        changed = left.context and right.context and not shared
        near = gap <= step
        # 目标消失时独立出现的另一短标签可以表明角色或图示已经切换。
        if label and 0 < gap <= bridge and _other_label_in_gap(left.key, contexts, visible, earlier_end, later_start):
            runs.append([right])
            continue
        if label and ((left.slot != right.slot and (not shared or gap > 0))
                      or (changed and gap > step / 2)):
            near = False
            supported = False
        else:
            before = dwell[i] >= gap or (i > 0 and gaps[i - 1][0] <= step)
            after = dwell[i + 1] >= gap or (i + 1 < len(gaps) and gaps[i + 1][0] <= step)
            # 两侧都有实读支撑时才跨过较长的空隙，孤立的等距读数不累积成持续画面。
            supported = (gap <= bridge and before and after
                         and (bool(shared) or (not label and (not changed or gap <= 2 * step))))
        if left.owner != right.owner and (near or supported):
            runs[-1].append(right)
        else:
            runs.append([right])
    return runs


def _visible_intervals(sightings):
    merged = []
    for left, right in sorted(sightings):
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    return merged


def _dense_samples(read_times, sampled_times):
    if len(sampled_times) < 2:
        return
    pairs = list(pairwise(sampled_times))
    # 仅用无中间漏帧、间隔符合实际采样节奏的相邻实读补足瞬时采样的持续性证据。
    limit = min(2, 1.5 * median(right - left for left, right in pairs))
    for left, right in pairs:
        if right - left <= limit and left in read_times and right in read_times:
            yield left, right


def _changing_context(key, contexts, visible, read_times, start, width, compact):
    backgrounds = [{} for _ in visible]
    index = 0
    for at, end, rows in contexts:
        while index < len(visible) and visible[index][1] < at:
            index += 1
        other = rows - {key}
        if not other:
            continue
        for i in range(index, len(visible)):
            left, right = visible[i]
            if left > end:
                break
            overlap = max(left, at) < min(right, end)
            point = at == end and (left < at < right or left <= at <= right and at in read_times)
            if right > left and (overlap or point):
                backgrounds[i].setdefault(max(left, at), set()).update(other)
    # 只有同一次持续可见期间的背景变化才算共现变化。
    changed_regions = set()
    for observations in backgrounds:
        if len({frozenset(rows) for rows in observations.values()}) >= 2:
            if not compact:
                return True
            changed_regions.update(min(4, int((at - start) / width)) for at in observations)
    return len(changed_regions) >= 2


def is_global(lines, timeline, contexts):
    """相同文字须长期可见、分布于各时段，并伴随画面内容变化。"""
    start, end = timeline
    duration = end - start
    if not lines or duration <= 0:
        return False
    sightings = {sighting for line in lines for sighting in line.sightings}
    read_times = {left for left, _ in sightings if start <= left <= end}
    key = lines[0].key
    label = _compact_label(key)
    sampled_times = list(dict.fromkeys(at for at, _, _ in contexts if start <= at <= end))
    visible = _visible_intervals(sightings)
    if all(left == right for left, right in visible):
        samples = _dense_samples(read_times, sampled_times)
        visible = _visible_intervals(chain(sightings, samples))
    width = duration / 5
    if any(right[0] - left[1] >= width for left, right in pairwise(visible)):
        return False
    bounds = [start + index * width for index in range(5)] + [end]
    regions = list(zip(bounds, bounds[1:]))
    coverage = [sum(max(0, min(right, hi) - max(left, lo)) for left, right in visible)
                for lo, hi in regions]
    if any(seconds == 0 and not any(lo <= at < hi for at in read_times)
           for seconds, (lo, hi) in zip(coverage, regions)):
        return False
    occupied = sum(right - left for left, right in visible) / duration
    region_floor = (0.5 if label else 0.15) * width
    occupied_regions = sum(seconds >= region_floor for seconds in coverage)
    if occupied < (0.75 if label else 1 / 3) or occupied_regions < (5 if label else 4):
        # 所有时段的采样都以该行占多数时，可以补强间歇识别形成的较低时长占比。
        if occupied < (0.5 if label else 0.25):
            return False
        for lo, hi in regions:
            sampled = [at for at in sampled_times if lo <= at < hi]
            if len(sampled) < 3 or sum(at in read_times for at in sampled) < 0.75 * len(sampled):
                return False
    return _changing_context(key, contexts, visible, read_times, start, width, label)
