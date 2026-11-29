"""仅从已有识别缓存只读估算，不执行识别或请求模型。"""
import json
import math
from pathlib import Path
from ..errors import AppError
from ..recognition.extraction import (extraction_signature, frame_times, line_ocr_cache_path, line_ocr_evidence,
                                     ocr_cache_path, ocr_cache_signature, speech_cache_path, speech_signature, uses_line_ocr)
from ..video_download.subtitles import SUBTITLE_KINDS, subtitle_cache, content_digest
from .model import ModelClient
from .segments import SegmentPlan
from .concise import plan
from .global_notes import GlobalVideoGeneration
from .global_planning import configure_global_model
from .model_input import timed_source_characters
from .transcripts import with_ocr_speech


def analysis_preview(video, folder, config, settings):
    pending = {"character_count": None, "estimated_segments": None,
               "reason": "识别材料尚不完整，识别完成后可查看字符数与预计段数。"}
    try:
        source = config.get("transcript_source", {})
        if source.get("kind") in SUBTITLE_KINDS:
            speech = json.loads(subtitle_cache(folder, source).read_text("utf-8"))
            if content_digest(speech) != source["digest"]:
                return pending
        elif video.audio_codec:
            speech = json.loads(speech_cache_path(folder, speech_signature(config)).read_text("utf-8"))
        else:
            speech = []
        config = with_ocr_speech(config, speech)
        signature = extraction_signature(config)
        evidence = []
        for index, item in enumerate(speech):
            start, end = float(item["start_seconds"]), float(item["end_seconds"])
            if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start or start >= video.duration:
                continue
            if item["text"].strip():
                evidence.append({"id": f"{video.id}-{signature}-speech-{index}", "kind": "speech",
                    "start_seconds": start, "end_seconds": min(end, video.duration), "text": item["text"],
                    "image_name": None, "confidence": None,
                    **({"speaker": item["speaker"]} if settings.note_style == "detailed" and item.get("speaker") else {})})
        recognition_signature = ocr_cache_signature(config)
        if uses_line_ocr(config):
            rows = json.loads(line_ocr_cache_path(folder, recognition_signature).read_text("utf-8"))
            evidence.extend(line_ocr_evidence(rows, video.id, signature, recognition_signature))
        else:
            for index, _ in enumerate(frame_times(config, video.duration)):
                item = json.loads(ocr_cache_path(folder, recognition_signature, index).read_text("utf-8"))
                if item["text"].strip():
                    evidence.append({**item, "id": f"{video.id}-{signature}-frame-{index}"})
    except (OSError, ValueError, KeyError, TypeError):
        return pending
    evidence.sort(key=lambda e: (e["start_seconds"], e["end_seconds"], e["id"]))
    count = sum(len(item["text"]) for item in evidence)
    if not evidence:
        return {"character_count": 0, "estimated_segments": 0, "reason": "未识别到有效文字，本次处理将重新检查材料。"}
    model = ModelClient(settings)
    title = Path(video.filename).stem
    try:
        if settings.note_style == "concise":
            segments = plan(evidence, model, settings.llm_input_text_limit, title)
        else:
            # 局部整理的后续段还会计入模型生成的前段摘要。
            configure_global_model(model)
            room = GlobalVideoGeneration.local_outline_room(model, settings.llm_input_text_limit, title)
            if room <= 0:
                raise AppError("model_input_budget", "提示词与补充要求未留下材料空间，请提高生成输入上限。")
            _, segments = SegmentPlan(evidence, video.duration, measure=timed_source_characters).ranges(0.0, room)
        return {"character_count": count, "estimated_segments": len(segments), "reason": None}
    except AppError as error:
        if error.code != "model_input_budget":
            raise
        return {"character_count": count, "estimated_segments": None, "reason": error.message}
