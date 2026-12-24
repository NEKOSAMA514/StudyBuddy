"""Describe the actual reader presentation for an independent visual editor.

These are deterministic UI facts, not new material evidence or approval rules.
Keep them in sync with frontend/src/notes/InlineVisual.tsx, ScenePlayer.tsx,
Trajectory.tsx, and RelationshipGraph.tsx. Never infer unrendered reachability.
"""


def _step_rendering(figure):
    nodes, tracks = figure["nodes"], figure["tracks"]
    baseline = figure["initial"]
    states = [baseline.copy() for _ in tracks]
    count = max(len(t["operations"]) for t in tracks)
    frames = []
    first_divergence = 0
    for step in range(count + 1):
        panels = []
        for track, state in zip(tracks, states):
            op = track["operations"][step - 1] if 0 < step <= len(track["operations"]) else None
            if op:
                state[op["source"]] = op["ref"] if op["mode"] == "point" else state[op["ref"]]
            detached = [nodes[n] for n in range(len(nodes)) if
                        (baseline[n] is not None or n in baseline) and state[n] is None and n not in state]
            panels.append({"track": track["label"],
                           "arrows": {name: nodes[target] for name, target in zip(nodes, state) if target is not None},
                           "self_loops": [name for n, name in enumerate(nodes) if state[n] == n],
                           "no_connections": detached,
                           "active_source": nodes[op["source"]] if op else None})
        different = [name for n, name in enumerate(nodes) if len({state[n] for state in states}) > 1]
        if different and first_divergence == 0:
            first_divergence = step
        frames.append({"step": step, "panels": panels, "different_pointers": different})
    return {"layout": "各轨迹节点位置固定、共用同一步按钮；空间足够并排，不足则纵向堆叠。默认首个指向分歧步，若无分歧则初态。当前赋值的箭头与端点高亮；自指绘成环，原先有连接但现在无入/出边的节点采用虚线边框并标注无连接。双轨列出当前指向不同的节点。",
            "initial_view_step": first_divergence, "frames": frames}


def _compare_rendering(figure):
    a, b = figure["cases"]
    reciprocal = False
    if a["target"] != b["target"] and all(x["subject"] != x["target"] for x in (a, b)):
        reciprocal = a["subject"] == b["target"] and b["subject"] == a["target"]
        prefix_a, prefix_b = b["target"] + "的", a["target"] + "的"
        reciprocal |= (a["subject"].startswith(prefix_a) and b["subject"].startswith(prefix_b)
                       and len(a["subject"]) > len(prefix_a) and len(b["subject"]) > len(prefix_b)
                       and a["subject"][len(prefix_a):] == b["subject"][len(prefix_b):])
    return {"layout": "并列关系面板，窄屏可堆叠，每组有标题、实际箭头和关系文字；自指画闭环。",
            "opposite_arrow_alignment": reciprocal,
            "self_loop_cases": [c["label"] for c in (a, b) if c["subject"] == c["target"]]}


def reader_rendering(figure):
    kind = figure["kind"]
    if kind == "position":
        shapes = {"horizontal":"水平线段", "vertical":"竖直线段", "cluster":"椭圆区域轮廓", "unspecified":"小圆形标记"}
        placements = {"above":"共同标点上方", "below":"共同标点下方", "left":"共同标点左侧", "right":"共同标点右侧",
                      "nearer":"观察者箭头较近侧", "farther":"观察者箭头较远侧", "near":"共同中心的近区", "away":"偏离共同中心的区域"}
        numbered = figure.get("presentation", {}).get("mode") == "compare"
        layout = ("两幅集中范围按紧邻正文两条件的原始顺序标第一种/第二种，完整条件和结果始终留在相邻正文；图上不印结果长句。"
                  if numbered else "每个小图显示对象名。")
        return {"layout": "同一参照的紧凑并列小图，参照和观察者名各只显示一次。" + layout + "方位由线段或位置符号位于参照相应侧表达；远近图用观察者方向箭头比较相对顺序；近/偏离图在同一中心的近区和偏离区显示集中轮廓，不画单点。横线/竖线是原文明示的形态方向。对象位置和形态只靠实际几何标记表达，不重复写方位句。没有比例、距离、共同投影或实体运动路径，也不比较集中轮廓的大小。",
                "reference": figure["reference"], "observer": figure.get("observer"),
                "painted_primitives": [{"printed_item_label": ("第一种", "第二种")[i] if numbered else item["label"],
                                        "placement": placements[item["position"]], "shape": shapes[item["shape"]]}
                                       for i,item in enumerate(figure["items"])]}
    if kind == "steps":
        return _step_rendering(figure)
    if kind == "compare":
        return _compare_rendering(figure)
    if kind == "scene":
        return {"layout": "共用阶段播放器，固定实体位置，当前状态文字；相邻帧两侧均明确且不同时才标为变化，未提及不推断；方向明确时还可显示方向箭头。默认第二帧。",
                "changed_entities": [[name for n, name in enumerate(figure["entities"])
                                      if a["states"][n] is not None and b["states"][n] is not None and a["states"][n] != b["states"][n]]
                                     for a, b in zip(figure["frames"], figure["frames"][1:])]}
    if kind == "bars":
        values = [p["value"] for p in figure["series"]]
        return {"layout": "各项横向条形共享尺度、零基线，旁边明确显示原值与单位；负值向零线左侧。",
                "scale": [min(0, *values), max(0, *values)]}
    if kind == "trajectory":
        return {"layout": "同一轴标注阶段及事件，连续同名阶段合并分组；过程节点共线只表达先后，趋势实际线段按定性方向改变高低而不是幅度；末尾目标用虚线和未实现标记，窄屏纵排。"}
    if kind == "flow":
        return {"layout": "仅为编号阶段文字及相邻箭头，无分支、无额外状态或数据编码。"}
    if kind == "matrix":
        return {"layout": "矩形格子显示原始行列及形状；collapse_columns 每一行对应右侧一个结果，collapse_rows 每一列对应下方一个结果，preserve 保留布局。超过5的轴取首2与末1并标省略号，明示实际尺寸，不填入虚构数据。"}
    if kind == "position":
        return {"layout": "每项独立面板共享同一参照：按明确方位、集中区域或相对观察者远近放置标记；横竖形状按原文绘制。各项标签及方位文字可见。仅表示相对位置，不表示距离或共同投影。"}
    if kind in {"graph", "interpretation"}:
        return {"layout": "节点和有标签的实际方向箭头组成关系图，共享节点位置；阅读器可能需要横向滚动，关系及证据详情可展开。"}
    return {}
