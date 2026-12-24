"""仅用于浏览器测试的工厂：真实上传/数据库/抽帧，预设 ASR/OCR/LLM。

生产工厂不会加载此模块，也没有通过环境变量开启假结果的入口。
"""
from app.config import Settings
from app.main import create_app
from app.analysis.mind_map import MindMapModel
from app.videos.pipeline import Pipeline
from app.videos.transcripts import with_ocr_speech
from app.recognition.extraction import line_ocr_cache_path, ocr_cache_signature, speech_cache_path, speech_signature
from app.db import Video, Task, Document
from app.documents.model import DocumentModelClient
from app.recognition.local_models import MODELS, model_path
from app.settings.model_profiles import ProfileInput, active_id, edit
from .fakes import FakeRecognizer, FakeModel
from dataclasses import replace
import time
import asyncio
import json
import threading
import uuid
from pathlib import Path


def factory():
    settings = Settings()
    if not (settings.data_dir / ".e2e-isolated").is_file() or not settings.model_dir.is_relative_to(settings.data_dir):
        raise RuntimeError("Use scripts/run-tests.ps1 -Suite Browser with isolated test data.")
    # Catalog placeholders only: fake recognition never loads these as model weights.
    directory = model_path(settings, "paraformer")
    directory.mkdir(parents=True, exist_ok=True)
    for filename in MODELS["paraformer"]["files"]:
        (directory / filename).write_text("BROWSER TEST PLACEHOLDER - NOT A MODEL", encoding="utf-8")
    holds = {}
    map_settings = {}

    class BrowserRecognizer(FakeRecognizer):
        def ocr(self, image):
            # 导图用例只需准备完整笔记，其他场景仍为停止按钮留出操作时间。
            if not map_settings:
                time.sleep(0.5)
            return super().ocr(image)

    class BrowserModel(FakeModel):
        async def generate(self, operation, payload, validate):
            if operation == "chapters" and payload.get("video_title") == "e2e-chemistry-list":
                self.calls += 1
                body = (Path(__file__).parent / "fixtures/chemistry-lists.md").read_text(encoding="utf-8")
                value = {"chapters": [{"chapter_id": chapter["chapter_id"], "summary": "列表内反应式。", "markdown": body, "issues": []}
                                      for chapter in payload["chapters"]]}
                validate(value)
                return value
            held = holds.get(payload.get("video_title"))
            if held and (operation == "outline" and payload["context"] or
                         operation == "chapters" and payload["video_title"].startswith("e2e-outline-")):
                while not held.is_set():
                    await asyncio.sleep(0.02)
            return await super().generate(operation, payload, validate)
    def pipeline(get_settings, sessions, diagnostics):
        return Pipeline(get_settings, sessions, diagnostics, BrowserRecognizer, BrowserModel)
    class BrowserDocumentModel(DocumentModelClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def generate(self, operation, payload, validate):
            self.check_stop()
            self.before_request()
            self.calls += 1
            await asyncio.sleep(0.03)
            if operation == "visuals":
                fixture = json.loads((Path(__file__).parent / "fixtures/inline-visual-note.json").read_text("utf-8"))
                value = {"visuals": [v for v in fixture["visuals"] if any(v["evidence"] in s for s in payload["sources"])]}
            elif operation == "visuals_verify":
                # Test-only editor for the actual inline-visual document fixture.
                # Pass through the production review validator with real request
                # references, not a preapproved picture or a legacy verdict.
                editorial = []
                for figure in payload["figures"]:
                    fid, kind = figure["id"], figure["kind"]
                    assert payload["required_fact_ids"][fid] == []
                    prose_ref = next((key for key, text in payload.get("prose_refs", {}).items()
                                      if figure["anchor"] in text), None)
                    prose = {"prose_refs": [prose_ref]} if prose_ref else {"prose_quotes": [figure["anchor"]]}
                    if kind == "compare":
                        targets = [case["subject"] for case in figure["cases"]]
                        actions, drawing_actions = ["read", "align"], ["read"]
                        answer = "电脑和手机上的 localhost 各自指向本机，不会互连。"
                        text_task, diagram_task = "把正文的本机规则分别应用到两种设备，比较去向。", "并列自指环直接对照两台设备各自的目标。"
                        encoding = "connection"
                    elif kind == "steps":
                        targets = figure["nodes"]
                        actions, drawing_actions = ["read", "simulate", "align"], ["read", "select_view"]
                        answer = "先保留后继再插入可保留到 r 的路径，颠倒顺序使 s 自指。"
                        text_task, diagram_task = "逐条模拟两种赋值顺序并比较各阶段的指向。", "同步切换步骤，直接比较两轨真实箭头与自指环。"
                        encoding = "state"
                    else:
                        raise AssertionError("unexpected browser inline-visual fixture kind")
                    refs = payload["rendering"][fid]["mark_refs"]
                    marks = [next(key for key, text in refs.items() if text == label) for label in targets]
                    editorial.append({"id": fid, "plain_answer": answer, "comparison": {
                        **prose, "prose_actions": actions, "prose_task": text_task,
                        "diagram_actions": drawing_actions, "diagram_task": diagram_task, "diagram_refs": marks,
                        "encoding": encoding, "complete": True, "extra_effort": False, "misleading": False}})
                value = {"editorial": editorial, "reviews": []}
            elif operation == "concise":
                start, end = payload["primary"][0]["id"], payload["primary"][-1]["id"]
                source = start if start == end else f"{start}-{end}"
                value = {"content_type": payload.get("content_type", "课程或教材"), "title": "简洁文档重点",
                         "markdown": f"**主要结论**：概念需要满足材料给出的条件。\n\n## 关键条件 [来源](#source-{source})\n\n- 保留适用范围。\n- 依据原文理解。"}
                if payload.get("document_title", "").startswith("e2e-inline-visual"):
                    value = json.loads((Path(__file__).parent / "fixtures/inline-visual-note.json").read_text("utf-8"))
                    value.pop("visuals")
            elif operation == "outline":
                title = payload.get("document_title", "")
                if title.startswith("e2e-document-held"):
                    while not holds.setdefault(title, threading.Event()).is_set():
                        await asyncio.sleep(0.02)
                anchors = payload["anchors"]
                starts = [anchors[0], anchors[len(anchors) // 2]] if len(anchors) > 1 else [anchors[0]]
                value = {"content_type": payload.get("content_type", "课程或教材"), "document_summary": "模拟文档讨论主要概念与适用条件。", "chapters": [
                    {"title": f"文档主题{i + 1}", "core_question": "核心条件是什么？", "topics": ["概念与条件"], "start_anchor_id": anchor}
                    for i, anchor in enumerate(starts)]}
            elif operation == "chapters":
                value = {"chapters": [{"chapter_id": c["chapter_id"], "summary": "说明概念的适用条件。", "issues": [],
                    "markdown": "**主要结论**：概念需要满足原文给出的条件。\n\n解释概念之间的联系，保留原文边界。"}
                    for c in payload["chapters"]]}
            elif operation == "extract":
                value = {"facts": [{"text": "相关概念与必要条件。"}], "issues": []}
            else:
                value = {"title": "文档主题总结", "tags": ["概念"], "overview_paragraphs": ["模拟生成的文档总结：资料介绍概念及其条件。"]}
            return validate(value)

    class BrowserMindMapModel(MindMapModel):
        async def stage_request(self, operation, messages):
            if self.settings.llm_model.startswith("e2e-mind-map-held-"):
                release = holds.setdefault(self.settings.llm_model, threading.Event())
                while not release.is_set():
                    await asyncio.sleep(0.02)
            if self.settings.llm_model == "e2e-mind-map-invalid":
                return "{}"
            sections = [section["id"] for section in json.loads(messages[1]["content"])["sections"]]

            def concept(title, *points):
                return {"title": title, "sections": sections,
                        "children": [{"title": p} if isinstance(p, str) else p for p in points]}

            return json.dumps({"topic": "学习笔记要点：概念、公式与适用边界", "branches": [
                {"title": "关键概念", "children": [
                    concept("概念辨析", "理解概念的主要用途", "区分条件和结论"),
                    concept("反应示例", r"\(2H_{2}+O_{2}→2H_{2}O\)", "保留上下标与反应条件")]},
                {"title": "线性结构", "children": [
                    concept("栈", "后进先出"),
                    concept("队列", "先进先出", {"title": "循环队列", "children": [
                        {"title": "预留一个空位"}, {"title": r"队满：\((rear+1) mod M=front\)"}]}),
                    concept("串匹配", r"KMP 时间复杂度 \(O(m+n)\)")]},
                {"title": "适用范围", "children": [
                    concept("边界条件", "对照来源判断适用条件", "较长的中文说明用于检查导出后末尾文字被裁剪的问题"),
                    concept("二次方程", r"\(ax^{2}+bx+c=0\)（a ≠ 0）", r"判别式 \(Δ=b^{2}−4ac\)")]},
                {"title": "复习步骤", "children": [
                    concept("题目分析", "先确认已知条件，再比较适用公式", "用 Le Chatelier 原理分析平衡移动"),
                    concept("离子电荷", r"检查下标和离子电荷的写法：\(CaCO_{3}\) 和 \(SO_{4}^{2−}\)")]},
            ]}, ensure_ascii=False)

    app = create_app(settings, pipeline_factory=pipeline, document_model_factory=BrowserDocumentModel,
                     mind_map_model_factory=BrowserMindMapModel)

    @app.post("/__test__/mind-maps/profiles")
    def configure_mind_maps(model: str):
        # 本场景只读取模型配置。测试凭据作为快照放在内存中，不测试系统密钥写入。
        current = app.state.current_settings
        saved = current.read()
        map_settings[model] = saved
        staged = replace(saved, llm_key="fake-browser-map-default", llm_stream=False)
        staged = edit(staged, ProfileInput(name="导图测试配置", model=model, token="fake-browser-map"))
        selected = staged.llm_profiles[-1]["id"]
        staged = edit(staged, ProfileInput(name="导图失败配置", model="e2e-mind-map-invalid", token="fake-browser-map"))
        current.replace(staged)
        return {"active": active_id(staged), "selected": selected, "invalid": staged.llm_profiles[-1]["id"]}

    @app.delete("/__test__/mind-maps/profiles")
    def reset_mind_map_profiles(model: str):
        app.state.current_settings.replace(map_settings.pop(model))
        return {"reset": True}

    @app.post("/__test__/mind-maps/release")
    def release_mind_map(model: str):
        holds.setdefault(model, threading.Event()).set()
        return {"released": True}

    # 浏览器测试使用确定的本地替身，任何 PDF 都不会访问真实 MinerU。
    from app.documents import mineru
    from app.errors import AppError
    def fake_mineru(self, pdf, folder, mode, pages):
        from pypdf import PdfReader
        self.check()
        self.report("云端解析", "浏览器测试模拟解析")
        with PdfReader(pdf) as document:
            blocks = [{"type":"text", "text":page.extract_text(), "page_idx":index} for index, page in enumerate(document.pages)]
        return "\n\n".join(block["text"] for block in blocks), blocks if mode == "mineru_vlm" else None
    mineru.MinerUClient.parse = fake_mineru
    import_failures = set()
    create_document = app.state.document_analyses.create
    def create_with_import_failure(identifier, value, **kwargs):
        with app.state.sessions() as session:
            filename = session.get(Document, identifier).filename
        if kwargs and filename in import_failures:
            raise AppError("document_generation_limit", "模拟生成限制，提取内容仍可查看")
        return create_document(identifier, value, **kwargs)
    app.state.document_analyses.create = create_with_import_failure

    @app.post("/__test__/document-import-failure")
    def import_failure(value: dict):
        import_failures.add(value["filename"])
        return {"configured": True}

    @app.post("/__test__/documents/{document_id}/release")
    def release_document(document_id: str):
        with app.state.sessions() as session:
            document = session.get(Document, document_id)
            holds.setdefault(document.filename, threading.Event()).set()
        return {"released": True}

    @app.get("/__test__/document-samples/{extension}")
    def document_sample(extension: str):
        from fastapi.responses import Response
        from .document_samples import sample
        return Response(sample(extension), media_type="application/octet-stream")

    @app.get("/__test__/identity")
    def identity():
        return {"fake_services_used": True}

    @app.post("/__test__/segmented/{video_id}")
    def segmented(video_id: str, preview: bool = False):
        # 在真实Pipeline中停住第二段；只准备本轮隔离识别缓存，不调用真实识别/模型。
        title = ("e2e-outline-" if preview else "e2e-segments-") + video_id
        holds[title] = threading.Event()
        from app.videos.analysis_service import AnalysisService
        config = {**AnalysisService(None, None, None).task_config(settings), "execution_started": True,
                  "model": settings.llm_model, "provider": settings.llm_provider, "video_title": title}
        folder = settings.data_dir / "videos" / video_id
        (folder / "audio.wav").write_bytes(b"isolated fake audio")
        config["llm_input_text_limit"] = 12000
        speech = [{"start_seconds": seconds, "end_seconds": seconds + 10, "text": "当前片段的讲解。" * 900}
                  for seconds in ((0,) if preview else (0, 1800))]
        speech_cache_path(folder, speech_signature(config)).write_text(json.dumps(speech), encoding="utf-8")
        signature = ocr_cache_signature(with_ocr_speech(config, speech))
        line_ocr_cache_path(folder, signature).write_text("[]", encoding="utf-8")
        task_id = uuid.uuid4().hex
        with app.state.sessions.begin() as session:
            video = session.get(Video, video_id)
            video.duration, video.audio_codec = (120 if preview else 2400), "aac"
            session.add(Task(id=task_id, video_id=video_id, config=config))
        app.state.worker.submit("video", task_id, 1)
        return {"task_id": task_id}

    @app.post("/__test__/segmented/{video_id}/release")
    def release(video_id: str, preview: bool = False):
        holds[("e2e-outline-" if preview else "e2e-segments-") + video_id].set()
        return {"released": True}

    # create_app already mounted the frontend at '/'; match test-only routes first.
    for _ in range(9):
        app.router.routes.insert(0, app.router.routes.pop())
    return app
