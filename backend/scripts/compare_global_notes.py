"""用已有视频识别缓存比较详尽笔记。默认只核对历史结果与缓存。"""
import argparse
import asyncio
from collections import Counter, defaultdict
from contextlib import asynccontextmanager, closing
from dataclasses import replace
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import uuid
from urllib.parse import urlsplit

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.analysis.budgets import message_characters
from app.analysis.llm import activity_context
from app.analysis.markdown import markdown_text
from app.config import Settings
from app.db import Evidence, Task, Video, database
from app.diagnostics import Diagnostics
from app.errors import AppError
from app.recognition.extraction import (extraction_signature, line_ocr_cache_path, line_ocr_evidence,
                                        ocr_cache_signature, speech_cache_path, speech_signature)
from app.settings.model_profiles import execution_settings, load_profiles
from app.settings.model_settings import ModelSettingsInput, candidate
from app.settings.model_store import settings_path, validate_stored
from app.util.json_io import atomic_json
from app.util.private_storage import read_private_json
from app.video_download.subtitles import SUBTITLE_KINDS, content_digest, subtitle_cache
from app.videos.analysis_service import AnalysisService
from app.videos.detailed import DetailedVideoGeneration
from app.videos.evidence_service import EvidenceService
from app.videos.global_notes import GlobalVideoGeneration
from app.videos.model import ModelClient
from app.videos.model_input import outline_source_aliases, quote_source_text, timed_source_line
from app.videos.transcripts import with_ocr_speech
from app.videos.versions import PROMPT_VERSION, digest, generation_identity

SAMPLES = {"ai-mom": "d5aff5ea6fec49ebaa92919f73c33d79", "early-spring": "cddd3b5088f9496baa47948654e003c4"}
DATA_FIELDS = ("id", "kind", "start_seconds", "end_seconds", "text", "image_name", "confidence")


def read_settings(settings):
    path = settings_path(settings)
    if not path.is_file():
        return settings
    # 复用设置读取与校验，避免启动时的旧预算迁移写入原文件。
    raw = validate_stored(read_private_json(path))
    return load_profiles(settings, raw) if "profiles" in raw else candidate(settings, ModelSettingsInput.model_validate(raw))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sample_data(data, task_id):
    with closing(sqlite3.connect((data / "studybuddy.sqlite3").as_uri() + "?mode=ro", uri=True)) as source:
        source.row_factory = sqlite3.Row
        source.execute("BEGIN")
        task = dict(source.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())
        video = dict(source.execute("SELECT * FROM videos WHERE id=?", (task["video_id"],)).fetchone())
        rows = source.execute("SELECT * FROM evidence WHERE video_id=?", (video["id"],)).fetchall()
    for key in ("error", "config", "result", "timings", "warnings"):
        task[key] = json.loads(task[key]) if task[key] is not None else None
    video["media_info"] = json.loads(video["media_info"]) if video["media_info"] else None
    config, result = task["config"], task["result"]
    if task["status"] != "succeeded" or not result["complete"] or result["format_version"] != 4:
        raise ValueError("预期样本包含完整的 v4 成品")
    video_id, duration = video["id"], video["duration"]
    folder = data / "videos" / video_id
    source = config["transcript_source"]
    if source["kind"] in SUBTITLE_KINDS:
        speech = read_json(subtitle_cache(folder, source))
        if content_digest(speech) != source["digest"]:
            raise ValueError("字幕缓存与历史任务不一致")
    else:
        speech = read_json(speech_cache_path(folder, speech_signature(config)))
    if with_ocr_speech(config, speech) != config:
        raise ValueError("语音缓存与历史任务不一致")
    signature, ocr_signature = extraction_signature(config), ocr_cache_signature(config)
    evidence = []
    for index, item in enumerate(speech):
        start, end = float(item["start_seconds"]), float(item["end_seconds"])
        if math.isfinite(start) and math.isfinite(end) and 0 <= start <= end and start < duration:
            evidence.append({"id": f"{video_id}-{signature}-speech-{index}", "kind": "speech",
                             "start_seconds": start, "end_seconds": min(end, duration), "text": item["text"],
                             "image_name": None, "confidence": None,
                             **({"speaker": item["speaker"]} if item.get("speaker") else {})})
    cached_ocr = read_json(line_ocr_cache_path(folder, ocr_signature))
    frames = line_ocr_evidence(cached_ocr, video_id, signature, ocr_signature)
    clipped = {
        frame["id"]: [(line, frames[before]["id"], frames[after]["id"]) for line, before, after in row["clipped_lines"]]
        for row, frame in zip(cached_ocr, frames, strict=True) if "clipped_lines" in row
    }
    evidence.extend(frames)
    evidence.sort(key=lambda item: (item["start_seconds"], item["end_seconds"], item["id"]))
    db_evidence = {row["id"]: row for row in rows}
    if ({item["id"] for item in evidence} != set(result["evidence_ids"]) or
            any(any(item[key] != db_evidence[item["id"]][key] for key in DATA_FIELDS) for item in evidence)):
        raise ValueError("缓存重建的原文与历史成品证据不一致")
    return task, video, evidence, clipped


def exports(notes, download, folder, name):
    markdown = notes["chapters"][0]["markdown"].strip()
    for extension in ("md", "txt"):
        content, _ = download(notes["id"], extension)
        body = markdown if extension == "md" else markdown_text(markdown).strip()
        if not body or body not in content:
            raise ValueError("导出中缺少已读到的首章正文")
        (folder / f"{name}.{extension}").write_text(content, encoding="utf-8")


def compare_input_formats(evidence, output):
    aliases = outline_source_aliases(evidence)
    records = [{"id": aliases[item["id"]],
                **{key: item[key] for key in ("kind", "start_seconds", "end_seconds", "text", "speaker") if key in item}}
               for item in evidence]
    normalized = [{**item, "text": quote_source_text(item)} for item in records]
    expanded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    lines = [f"{item['id']} {timed_source_line(item)}\n" for item in records]
    for item, line in zip(json.loads(expanded), lines, strict=True):
        source = "语音" if item["kind"] == "speech" else "画面"
        speaker = f" | {item['speaker']}" if item.get("speaker") else ""
        label = f"{item['id']} [{item['start_seconds']}–{item['end_seconds']} | {source}{speaker}] "
        if not line.startswith(label) or line[len(label):-1] != item["text"]:
            raise ValueError("紧凑文本与同字段 JSON 的来源或原文不一致")
    compact = "".join(lines)
    changes = [{"id": before["id"], "original": before["text"], "normalized": after["text"]}
               for before, after in zip(records, normalized, strict=True) if before["text"] != after["text"]]
    atomic_json(output / "input-format.json", {"record_json": expanded, "timed_text_with_ids": compact,
                                              "normalization_changes": changes})
    return {"records": len(records), "records_with_speakers": sum(bool(item.get("speaker")) for item in records),
            "normalized_records": len(changes),
            "record_json_characters": len(expanded), "timed_text_characters": len(compact)}


def operation_summary(requests):
    grouped = defaultdict(list)
    for request in requests:
        grouped[request["operation"]].append(request)
    summary = {}
    for operation, items in grouped.items():
        totals = {name: round(sum(item[name] for item in items), 3)
                  if all(item.get(name) is not None for item in items) else None
                  for name in ("seconds", "input_characters", "message_characters")}
        totals["request_seconds_sum"] = totals.pop("seconds")
        summary[operation] = {"requests": len(items), **totals}
    return summary


def historical(task):
    activity = task["config"]["task_activity"]
    history = activity["history"]
    requests = {}
    preparation = next((event["at"] for event in history
                        if event["state"] == "preparing" and event.get("message") == "检查视频材料"), None)
    publication = next((event["at"] for event in history
                        if event["state"] == "saved" and event.get("message") == "本段笔记已校验并保存"), None)
    for event in history:
        key = (event.get("request_id"), event.get("repair"), event.get("network_attempt"))
        if not key[0]:
            continue
        if event["state"] == "waiting":
            requests[key] = {"operation": event["operation"], "started_at": event["at"],
                             "seconds": None, "input_characters": None}
        if event["state"] in {"validating", "retry_wait"} and key in requests and requests[key]["seconds"] is None:
            started = datetime.fromisoformat(requests[key]["started_at"])
            requests[key]["seconds"] = (datetime.fromisoformat(event["at"]) - started).total_seconds()
    result, timings = task["result"], task["timings"]
    entered = timings["checking"] + timings["transcribing"] + timings["ocr"]
    first = (datetime.fromisoformat(publication) - datetime.fromisoformat(preparation)).total_seconds() if publication and preparation else None
    first_request = next(iter(requests.values()), None)
    first_generation = (datetime.fromisoformat(publication) - datetime.fromisoformat(first_request["started_at"])).total_seconds() if publication and first_request else None
    usage = result.get("usage", {})
    return {"model_requests": result["model_requests"], "recorded_request_count": len(requests),
            "history_dropped": activity["dropped"], "operations": operation_summary(requests.values()),
            "task_timings": timings, "input_characters": None,
            "wall_seconds": timings["total"], "generation_wall_seconds": round(timings["total"] - entered, 3),
            "first_readable_task_seconds_approx": round(first, 3) if first is not None else None,
            "first_readable_generation_seconds_approx": round(first - entered + timings["checking"], 3)
            if first is not None else None, "first_request_to_publication_seconds": round(first_generation, 3)
            if first_generation is not None else None,
            "usage": usage if any(usage.values()) else None, "chapters": len(result["chapters"])}


class MeteredModel(ModelClient):
    def __init__(self, settings):
        super().__init__(settings)
        self.requests = []

    @asynccontextmanager
    async def response(self, client, payload):
        context = activity_context.get()
        messages = payload["messages"]
        record = {"operation": context["operation"], "chapter_ids": context["chapter_ids"],
                  "network_attempt": context.get("network_attempt"), "repair": context.get("repair"),
                  "input_characters": message_characters(messages),
                  "message_characters": sum(len(message["content"]) for message in messages), "usage": None}
        self.requests.append(record)
        tick = time.monotonic()
        try:
            async with super().response(client, payload) as response:
                record["http_status"] = response.status_code
                yield response
        finally:
            record["seconds"] = round(time.monotonic() - tick, 3)
            usage = self.active_requests.get(asyncio.current_task(), {}).get("usage") or {}
            record["usage"] = {key: usage[key] for key in self.usage if usage.get(key) is not None} or None


async def generate(version, sessions, video, task, evidence, clipped, settings, output):
    task_id = uuid.uuid4().hex
    config = {**task["config"], **(generation_identity("detailed") if version == "v5" else {})}
    with sessions.begin() as session:
        session.add(Task(id=task_id, video_id=video["id"], config=config, status="running"))
    reader = AnalysisService(lambda: settings, sessions, None)
    download = EvidenceService(lambda: settings, sessions, reader).download_notes
    implementation = GlobalVideoGeneration if version == "v5" else DetailedVideoGeneration
    run_dir = output / version
    run_dir.mkdir()
    timings, metrics = {}, {"task_id": task_id, "prompt_version": config["prompt_version"],
                            "first_readable_exportable_seconds": None}
    stage = "starting"
    started = time.monotonic()
    stage_started, stage_times = started, defaultdict(float)
    async with MeteredModel(settings) as model:
        model.material_dir = run_dir / "materials"
        model.diagnostics = Diagnostics(run_dir / "logs", lambda: settings.llm_key)

        def update(value):
            nonlocal stage, stage_started
            tick = time.monotonic()
            stage_times[stage.split(":", 1)[0]] += tick - stage_started
            stage, stage_started = value, tick

        def publish(notes):
            if notes["format_version"] != int(version[1:]):
                raise ValueError("笔记格式与本轮要求不一致")
            result = {**notes, "title": notes["title"] if notes["complete"] else video["filename"],
                      "model": settings.llm_model, "prompt_version": config["prompt_version"],
                      "recognition": task["result"]["recognition"], "evidence_ids": notes.get("evidence_ids", [e["id"] for e in evidence]),
                      "basis": task["result"]["basis"], "coverage_note": task["result"]["coverage_note"],
                      "usage": dict(model.usage), "model_requests": model.calls}
            with sessions.begin() as session:
                row = session.get(Task, task_id)
                result["notes_revision"] = (row.result or {}).get("notes_revision", 0) + 1
                row.result, row.stage, row.timings = result, stage, dict(timings)
                if notes["complete"]:
                    row.status, row.stage = "succeeded", "completed"
            if metrics["first_readable_exportable_seconds"] is None:
                available = reader.analysis(task_id)
                exports(available, download, run_dir, "first")
                metrics["first_readable_exportable_seconds"] = round(time.monotonic() - started, 3)
                metrics["first_published_chapters"] = len(available["chapters"])
                atomic_json(run_dir / "first.json", available)

        try:
            generation = implementation(task_id, model, settings, run_dir, evidence, video["duration"],
                asyncio.Event(), lambda: None, update, timings, publish=publish,
                video_title=config["video_title"], clipped_lines=clipped)
            publish(await generation.run())
            result = reader.analysis(task_id)
            exports(result, download, run_dir, "complete")
            atomic_json(run_dir / "complete.json", result)
            metrics.update(status="succeeded", chapters=len(result["chapters"]))
        except Exception as exc:
            metrics.update(status="failed", error=getattr(exc, "code", type(exc).__name__), stage=stage)
            model.diagnostics.record(metrics["error"], "笔记对照运行失败。", exc)
        finally:
            update(stage)
            usage = {token: sum(int(item["usage"][token]) for item in model.requests
                                if item["usage"] and token in item["usage"])
                     for token in model.usage if any(item["usage"] and token in item["usage"] for item in model.requests)}
            metrics.update(wall_seconds=round(time.monotonic() - started, 3), generator_timings=timings,
                           stage_seconds={key: round(seconds, 3) for key, seconds in stage_times.items()},
                           model_requests=model.calls, requests=model.requests, operations=operation_summary(model.requests),
                           input_characters=sum(item["input_characters"] for item in model.requests),
                           message_characters=sum(item["message_characters"] for item in model.requests), usage=usage or None,
                           usage_reports=model.usage_reports, usage_missing_requests=model.calls - model.usage_reports)
            atomic_json(run_dir / "metrics.json", metrics)
            model.diagnostics.close()
    return metrics


def compare_sample(data, output, task_id, versions):
    task, video, evidence, clipped = sample_data(data, task_id)
    output.mkdir()
    engine, sessions = database(output / "studybuddy.sqlite3")
    try:
        with sessions.begin() as session:
            session.add(Video(**video))
            session.flush()
            session.add_all(Evidence(video_id=video["id"], **{key: item[key] for key in DATA_FIELDS}) for item in evidence)
            session.add(Task(**task))
        reader = AnalysisService(None, sessions, None)
        notes = reader.analysis(task_id)
        exports(notes, EvidenceService(None, sessions, reader).download_notes, output, "historical-v4")
        atomic_json(output / "historical-v4.json", notes)
        config = task["config"]
        report = {"filename": video["filename"], "video_id": video["id"], "duration_seconds": video["duration"],
                  "historical_task_id": task_id, "transcript_kind": config["transcript_source"]["kind"],
                  "recognition_counts": dict(Counter(item["kind"] for item in evidence)),
                  "raw_evidence_characters": sum(len(item["text"]) for item in evidence),
                  "evidence_digest": digest(evidence), "clipped_records": len(clipped),
                  "execution_settings": {key: config[key] for key in ("model", "provider", "llm_stream", "llm_json_mode",
                      "llm_input_text_limit", "llm_output_tokens", "llm_section_concurrency", "llm_request_interval_seconds")},
                  "input_formats": compare_input_formats(evidence, output),
                  "historical_v4": historical(task)}
        atomic_json(output / "comparison.json", report)
        if versions:
            if "v4" in versions and config["prompt_version"] != PROMPT_VERSION:
                raise ValueError("当前 v4 提示词与历史样本不一致")
            if "v5" in versions and (GlobalVideoGeneration.run is DetailedVideoGeneration.run
                                     or generation_identity("detailed")["generation_version"] != 5):
                raise ValueError("当前代码尚未接通 v5 生成入口")
            endpoint = urlsplit(config["llm_base_url"])
            if config["provider"] != "modelscope" or endpoint.scheme != "https" or endpoint.hostname != "api-inference.modelscope.cn":
                raise AppError("unexpected_model_endpoint", "此次对照限定两份历史任务的 ModelScope 官方连接。")
            current = read_settings(replace(Settings(), data_dir=data))
            settings = execution_settings(current, config)
            if not settings.llm_key:
                raise AppError("model_not_configured", "历史任务所用 API 连接没有可用凭据。")
            settings = replace(settings, data_dir=output, log_dir=output)
            for version in versions:
                print(f"{output.name}: {version} started", flush=True)
                metrics = asyncio.run(generate(version, sessions, video, task, evidence, clipped, settings, output))
                report[version] = {key: value for key, value in metrics.items() if key != "requests"}
                atomic_json(output / "comparison.json", report)
                print(f"{output.name}: {version} {metrics['status']}, {metrics['model_requests']} calls, "
                      f"{metrics['wall_seconds']}s", flush=True)
        return report
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=BACKEND.parent / "data")
    parser.add_argument("--sample", choices=SAMPLES, action="append")
    parser.add_argument("--live", nargs="+", choices=("v4", "v5"), default=(), help="通过原配置向模型服务发送缓存材料")
    args = parser.parse_args()
    root = BACKEND.parent / "test-results"
    root.mkdir(exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="global-notes-", dir=root))
    print(f"Output: {output}", flush=True)
    reports = {}
    for name in args.sample or SAMPLES:
        sample_output = output / name
        try:
            reports[name] = compare_sample(args.data.resolve(), sample_output, SAMPLES[name], args.live)
        except Exception as exc:
            saved = sample_output / "comparison.json"
            reports[name] = {**(read_json(saved) if saved.is_file() else {}),
                             "status": "failed", "error": getattr(exc, "code", type(exc).__name__)}
            print(f"{name}: {reports[name]['error']}", flush=True)
    atomic_json(output / "comparison.json", reports)
    return int(any(report.get("status") == "failed" or any(report[version]["status"] == "failed" for version in args.live)
                   for report in reports.values()))


if __name__ == "__main__":
    sys.exit(main())
