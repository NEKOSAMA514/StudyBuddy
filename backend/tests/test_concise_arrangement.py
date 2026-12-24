import asyncio
from copy import deepcopy

import pytest

from app.errors import AppError, TaskPaused
from app.videos.concise import ConciseVideoGeneration, validate_result
from app.videos.model import ModelClient
from .test_note_styles import concise_calls, settings


@pytest.mark.parametrize("case", ["success", "selection", "timeout", "budget", "missing", "duplicate", "invented",
                                  "body_failure", "bad_source", "stop"])
def test_multi_segment_delivery_and_recovery(tmp_path, concise_calls, case):
    async def run():
        source = [{"id": f"raw-{i}", "kind": "speech", "text": str(i) * 2200,
                   "start_seconds": 200 * i, "end_seconds": 200 * i + 20} for i in range(4)]
        stop, drafts, events = asyncio.Event(), [], []
        def respond(payload, value):
            if "sections" in payload:
                if case == "timeout":
                    raise TimeoutError()
                ids = value["groups"][0]["sections"]
                if case == "selection":
                    value["omitted"] = [s for s in ids if s.endswith(".2")]
                    ids[:] = [s for s in ids if not s.endswith(".2")]
                elif case == "missing":
                    ids.pop()
                elif case == "duplicate":
                    ids.append(ids[0])
                elif case == "invented":
                    ids[0] = "S99.99"
                elif case == "stop":
                    stop.set()
            elif case == "selection":
                value["markdown"] = "引言。\n\n" + value["markdown"] + "\n\n## 相同演示 [回看](#source-E1)\n\n同类细节。"
            elif case == "budget":
                value["markdown"] = (value["markdown"] + "\n\n") * 100
            elif case == "body_failure" and drafts:
                value["markdown"] = "## 无正文"
            return value
        concise_calls.hook = respond
        if case == "bad_source":
            source[-1]["end_seconds"] = 900
        async with ModelClient(settings(llm_input_text_limit=5500)) as model:
            model.activity = lambda state, **detail: events.append(detail)
            gen = ConciseVideoGeneration("case", model, model.settings, tmp_path, source, 800, stop,
                lambda: None, lambda _: None, lambda r: drafts.append(deepcopy(r)), "源视频")
            if case in {"body_failure", "bad_source", "stop"}:
                with pytest.raises(TaskPaused if case == "stop" else AppError):
                    await gen.run()
                assert all(not r["complete"] for r in drafts)
                if case != "stop":
                    assert not any("sections" in p for _, p in concise_calls)
                    return
                stop.clear()
                concise_calls.hook = None
                before = len(concise_calls)
                assert (await gen.run())["complete"]
                assert ["sections" in p for _, p in concise_calls[before:]] == [True]
                return
            r = await gen.run()
            assert r["complete"] and r["total_segments"] > 1 and drafts[-1]["complete"] is False
            validate_result(r, {e["id"]: e for e in source}, 800)
            if case in {"success", "selection"}:
                assert r["source_chapters"] == drafts[-1]["chapters"] and r["title"] == "全片精读"
                groups = r["arrangement"]["groups"]
                if case == "selection":
                    assert all("同类细节。" in c["markdown"] for c in r["source_chapters"])
                    assert not any("同类细节。" in c["markdown"] for c in r["chapters"])
                    assert len(r["arrangement"]["omitted"]) == r["total_segments"]
                    # 旧协议下引言触发整段参编，旧成品及旧标题仍按当时的协议读取。
                    from app.videos.concise_arrangement import assemble, section_catalog
                    old = deepcopy(r)
                    old.pop("arrangement_version")
                    ev = {e["id"]: e for e in source}
                    old_catalog = section_catalog(old["source_chapters"], ev, legacy=True)
                    old["title"] = "数据结构速通精读摘要阅读顺序"
                    old["arrangement"] = {"title": old["title"], "groups": [{"title": "原分组", "sections": list(old_catalog)}]}
                    _, old["chapters"] = assemble(old["arrangement"], old_catalog, legacy=True)
                    assert validate_result(old, ev, 800) == old["chapters"]
                assert groups[0]["sections"][0].startswith(f"S{r['total_segments']}.")
                assert len(concise_calls) == r["total_segments"] + 1
                assert await gen.run() == r and len(concise_calls) == r["total_segments"] + 1
            else:
                assert r["chapters"] == drafts[-1]["chapters"] and "arrangement" not in r
                assert any(e.get("message") == "笔记已生成，全局整理未完成，已按视频顺序保留各段内容。" for e in events)
                if case == "budget":
                    assert len(concise_calls) == r["total_segments"]
    asyncio.run(run())


def test_introduction_does_not_collapse_sections_and_omissions_are_explicit():
    from app.videos.concise_arrangement import assemble, section_catalog
    evidence, originals = {}, []
    for seg, count in enumerate([18, 12], 1):
        parts = ["段首引言。"] if seg == 1 else []
        anchors = []
        for idx in range(count):
            sec = len(evidence)
            key = f"e{sec}"
            evidence[key] = {"id": key, "start_seconds": sec, "end_seconds": sec + 0.1, "kind": "speech"}
            parts.append(f"## 主题{sec} [00:{sec:02}](#video-time-{sec})\n\n要点{sec}。")
            anchors.append(key)
        originals.append({"chapter_id": f"S{seg}", "title": f"段{seg}", "evidence_ids": anchors,
                          "time_anchor_ids": anchors, "markdown": "\n\n".join(parts)})
    catalog = section_catalog(originals, evidence)
    assert [sum(k.startswith(f"S{i}.") for k in catalog) for i in (1, 2)] == [18, 12]
    assert [v[3][0]["id"] for v in catalog.values()] == list(evidence)
    assert catalog["S1.1"][0]["title"] == "主题0" and "段首引言" in catalog["S1.1"][0]["point"]
    selected = ["S2.12", "S1.1", "S1.18"]
    plan = {"title": "主题", "groups": [{"title": "关键结论", "sections": selected}],
            "omitted": [k for k in catalog if k not in selected]}
    _, (group,) = assemble(plan, catalog)
    assert group["markdown"].count("段首引言。") == 1
    assert "## 主题0 [00:00](#video-time-0)\n\n段首引言。\n\n要点0。" in group["markdown"]
    assert group["markdown"].count("#video-time-") == 3
    assert [r["start_seconds"] for r in group["time_ranges"]] == [0, 17, 29]
    for invalid in [selected + plan["omitted"], plan["omitted"][1:], plan["omitted"] + ["S9.9"]]:
        with pytest.raises(ValueError):
            assemble({**plan, "omitted": invalid}, catalog)
    with pytest.raises(ValueError, match="content_title"):
        assemble({**plan, "title": "数据结构速通精读摘要阅读顺序"}, catalog)
    detailed = deepcopy(originals)
    detailed[1]["markdown"] = detailed[1]["markdown"].replace("要点18。", "解释" * 300 + "，另有重要例外。")
    with pytest.raises(ValueError, match="incomplete_preview"):
        assemble(plan, section_catalog(detailed, evidence))
    legacy = section_catalog(originals, evidence, legacy=True)
    assert len(legacy) == 13 and legacy["S1.1"][1] == originals[0]["markdown"]
    old_plan = {"title": "数据结构速通精读摘要阅读顺序", "groups": [{"title": "分组", "sections": list(legacy)}]}
    assemble(old_plan, legacy, legacy=True)


def test_old_body_and_manifest_cache_not_reused(tmp_path, concise_calls, monkeypatch):
    from app.videos import concise
    async def run():
        source = [{"id": "one", "text": "原文", "kind": "speech", "start_seconds": 0, "end_seconds": 1}]
        async with ModelClient(settings()) as model:
            def make():
                return ConciseVideoGeneration("same", model, model.settings, tmp_path, source, 1,
                    asyncio.Event(), lambda: None, lambda _: None, lambda _: None, "测试")
            with monkeypatch.context() as old:
                old.setattr(concise, "CONCISE_PROMPT_VERSION", "video-notes-v14-styles-characters-6f5c0442aa55")
                previous = await make().run()
            fresh = await make().run()
            assert fresh["generation_key"] != previous["generation_key"]
            assert len(concise_calls) == 2 and len(list(tmp_path.glob("*concise-body*.json"))) == 2
    asyncio.run(run())


def test_arranged_reader_export_marks_and_search(app, client, video_file, concise_calls):
    from app.db import Task
    from app.videos.pipeline import Pipeline
    from .conftest import upload
    from .fakes import FakeRecognizer

    class Recognizer(FakeRecognizer):
        def ocr_video(self, samples, on_sample, **kwargs):
            return [{"text": ch * 2300, "confidence": 99, "start_seconds": t, "end_seconds": t}
                    for ch, t in zip("甲乙丙丁", [0.1, 0.4, 0.9, 1.6])]
    seen = []
    def response(payload, value):
        if "finished_markdown" in payload:
            assert len(seen) > 1
            return {"visuals": []}
        if "sections" in payload:
            assert len(seen) > 1
            groups = [{"title": "不同主题的比较", "sections": [s["id"] for s in reversed(payload["sections"])]}]
            return {"title": "归并主题", "groups": groups}
        k = len(seen) + 1
        seen.append(k)
        return {**value, "markdown": f"## 小节{k} [回看](#source-E1)\n\n特定要点{k}：条件与公式 " + r"\(v=d/t\)"}
    concise_calls.hook = response
    assert client.put("/api/v1/settings/note-style", json={"summary_prompt": "", "input_text_limit": 5000}).is_success
    assert client.put("/api/v1/settings/model", json={"token": "mock", "stream": False}).is_success
    v = upload(client, video_file)
    tid = client.post(f"/api/v1/videos/{v['id']}/analyses", json={"note_style": "concise"}).json()["task_id"]
    Pipeline(app.state.pipeline.get_settings, app.state.sessions, app.state.diagnostics, Recognizer, ModelClient).run(tid)
    status = client.get(f"/api/v1/tasks/{tid}").json()
    assert status["status"] == "succeeded", status
    base = f"/api/v1/analyses/{tid}"
    result = client.get(base).json()
    chapter, = result["chapters"]
    target = chapter["chapter_id"]
    assert len(concise_calls.bodies) == len(seen) > 1
    assert len(concise_calls.arrangements) == 1
    assert len(concise_calls.visuals) == 1
    assert len(concise_calls.visuals[0][1]["finished_markdown"]) == len(seen)
    assert result["model_requests"] == len(concise_calls) == len(seen) + 2
    assert len(chapter["time_ranges"]) > 1
    md = client.get(base + "/notes?format=md").text
    assert md.count("归并主题") == 1 and "#source-" not in md and "#video-time-" not in md
    assert md.count("$v=d/t$") == chapter["markdown"].count("$v=d/t$") == len(seen)
    assert "来源定位：" not in md and result["source_anchor_version"] == 1
    assert md.splitlines().count("## 不同主题的比较") == 1
    assert [md.index(f"### 小节{k} ") for k in reversed(seen)] == sorted(md.index(f"### 小节{k} ") for k in seen)
    assert "来源定位：" not in client.get(base + "/notes?format=txt").text
    r = client.put(f"/api/v1/note-marks/video/{tid}", json={"chapter_id": target, "heading_index": 1, "marked": True})
    assert r.is_success
    mark, = client.get("/api/v1/note-marks").json()["items"]
    assert mark["chapter_id"] == target and mark["title"].startswith(f"小节{seen[-1]} ")
    hit, = client.get("/api/v1/notes/search", params={"q": f"特定要点{seen[-1]}"}).json()["items"]
    assert hit["chapter_id"] == target
    # 保留未变的原始记录，把保存的回看秒数伪造后，读取和下载必须拒绝。
    with app.state.sessions.begin() as session:
        task = session.get(Task, tid)
        damaged = deepcopy(task.result)
        original = damaged["source_chapters"][0]
        original["markdown"] = original["markdown"].replace("#video-time-", "#video-time-9", 1)
        task.result = damaged
    assert client.get(base).json()["error"]["code"] == "invalid_timestamp"
    assert client.get(base + "/notes?format=md").json()["error"]["code"] == "invalid_timestamp"


def test_reopen_saved_arranged_note_without_regeneration(app, client):
    """冻结已落盘的 v2 形状：两份原稿，八个展示组；不调用当下的生成器或编排器。"""
    from app.db import Evidence, Task, Video
    from app.videos.concise import source_signature

    originals, groups, display, sources = [], [], [], []
    for n in (1, 2):
        sec, key = float(n), f"ev{n}"
        source = {"id": key, "text": "来源", "kind": "speech", "start_seconds": sec, "end_seconds": sec + 0.5}
        sources.append(source)
        span = {"start_seconds": sec, "end_seconds": sec + 0.5, "timestamp_basis": "speech"}
        parts = []
        for i in range(1, 5):
            title = f"主题{n}-{i}"
            body = f"## {title} [00:0{n}](#video-time-{n})\n\n保留条件。"
            parts.append(body)
            ids = [f"S{n}.{i}"]
            groups.append({"title": title, "sections": ids})
            display.append({**span, "chapter_id": f"G-S{n}-{i}", "title": title, "markdown": body,
                            "section_keys": ids, "evidence_ids": [key], "time_ranges": [span]})
        originals.append({**span, "chapter_id": f"S{n}", "title": f"片段{n}", "markdown": "\n\n".join(parts),
                          "evidence_ids": [key], "time_anchor_ids": [key] * 4,
                          "evidence_spans": [{"evidence_id": key, "start_offset": 0, "end_offset": len(source["text"])}]})
    saved = {"format_version": 4, "source_anchor_version": 1, "arrangement_version": 2, "note_style": "concise",
             "source_chapters": originals, "chapters": display, "title": "已存笔记", "complete": True,
             "arrangement": {"title": "已存笔记", "groups": groups, "omitted": []},
             "completed_segments": 2, "total_segments": 2, "covered_until_seconds": 3.0,
             "source_cursor": {"evidence_id": "ev2", "offset": 2}, "source_digest": source_signature(sources),
             "evidence_ids": ["ev1", "ev2"], "tags": [], "overview_paragraphs": [], "source_issues": [],
             "model": "offline-fixture", "prompt_version": "saved", "coverage_note": "", "basis": []}
    with app.state.sessions.begin() as session:
        session.add(Video(id="saved", fingerprint="saved", filename="saved.mp4", size_bytes=1, duration=3, video_codec="h264"))
        session.flush()
        session.add_all(Evidence(video_id="saved", **item) for item in sources)
        session.add(Task(id="note", video_id="saved", status="succeeded", config={}, result=saved))

    for _ in range(2):
        response = client.get("/api/v1/analyses/note")
        assert response.status_code == 200, response.text
        assert response.json()["chapters"] == display
    with app.state.sessions.begin() as session:
        task = session.get(Task, "note")
        assert task.result == saved
        task.result = {k: v for k, v in saved.items() if k != "source_chapters"}
    # 缺失原稿时不要将展示章当成来源、放行损坏内容或提示编号不连续。
    error = client.get("/api/v1/analyses/note").json()["error"]
    assert error["code"] == "invalid_checkpoint" and "原稿缺失" in error["message"]
