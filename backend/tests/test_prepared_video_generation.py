"""Generation can consume prepared video evidence without an original file or recognition settings."""
import asyncio
from copy import deepcopy
from dataclasses import replace

import pytest

from app.db import Task, Video
from app.videos.pipeline import PreparedVideoMaterial, VideoTaskRun
from app.videos.versions import generation_identity
from .fakes import FakeModel


@pytest.mark.parametrize("style,expected", [("detailed", 3), ("concise", 1)])
def test_generate_from_prepared_material(app, tmp_path, monkeypatch, style, expected):
    pipeline = app.state.pipeline
    settings = replace(pipeline.get_settings(), note_style=style)
    config = {**generation_identity(style), "video_title": "窗口", "request_count": 2}
    run = VideoTaskRun("task", 2, config)
    with pipeline.sessions.begin() as session:
        session.add(Video(id="v", fingerprint="v", filename="不存在.mp4", size_bytes=0, duration=5, video_codec="h264"))
        session.flush()
        session.add(Task(id=run.task_id, video_id="v", status="running", attempts=run.attempt, config=config))
    source = {"id": "kept-speech", "kind": "speech", "start_seconds": 1.0, "end_seconds": 3.0,
              "text": "拥塞窗口逐步增长。", "image_name": None, "confidence": None}
    material = PreparedVideoMaterial(folder=tmp_path, filename="不存在.mp4", duration=5, evidence=[source],
        clipped_lines={}, recognition={"transcript_source": {"kind": "asr"}}, basis=["speech"])
    original = deepcopy(material)

    def unexpected(*args, **kwargs):
        pytest.fail("生成入口不得读取媒体或创建识别器")

    class CountedModel(FakeModel):
        async def generate(self, operation, payload, validate):
            self.before_request()
            return await super().generate(operation, payload, validate)

    monkeypatch.setattr(pipeline, "model_factory", CountedModel)
    monkeypatch.setattr(pipeline, "recognizer_factory", unexpected)
    monkeypatch.setattr("app.videos.pipeline.source_path", unexpected)
    result = asyncio.run(pipeline.generate(run, settings, material))

    assert material == original
    assert result["complete"] and result["evidence_ids"] == [source["id"]]
    assert result["basis"] == ["speech"] and result["recognition"] == material.recognition
    assert result["model_requests"] == 2 + expected and "notes_revision" not in result
    with pipeline.sessions() as session:
        task = session.get(Task, run.task_id)
        # Only the enclosing task runner may mark success and publish the final revision.
        assert task.status == "running" and task.attempts == 2
        assert task.config["request_count"] == 2 + expected
        assert not task.result["complete"] and task.result["notes_revision"] >= 1
        assert task.result["title"] == (material.filename if style == "detailed" else result["title"])
        assert task.result["evidence_ids"] == result["evidence_ids"]
