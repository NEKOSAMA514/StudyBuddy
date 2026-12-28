"""按笔记版本管理后台导图生成与本地导图树。"""
import asyncio
import json
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from .analysis.checkpoints import mind_map_path
from .analysis.mind_map import MindMap, check_coverage, note_payload
from .diagnostics import public_details
from .errors import AppError
from .note_versions import retained_note
from .settings.model_profiles import find, for_profile
from .util.json_io import atomic_json


NoteKind = Literal["video", "document"]


class GenerateMindMap(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    llm_profile_id: str = Field(min_length=1, max_length=64)
    replace_existing: StrictBool = False


class MapDiagnostics:
    """Model-side retry, validation and cleanup exceptions may contain the entire input."""
    def __init__(self, target):
        self.target = target

    def redact(self, *_):
        return "导图服务未能返回有效结果。"

    def record(self, code, message, exc=None, **context):
        # Keep the client's classification without logging the upstream response or traceback.
        if isinstance(exc, AppError):
            context.update(exc.details)
        details = public_details({**context, "stage": "mind_map"})
        status = details.get("upstream_status")
        cause = {
            "rate_limited": "模型请求过于频繁，请稍后重试。",
            "upstream_5xx": "模型服务暂时不可用，请稍后重试。",
            "provider_unavailable": "模型服务暂时不可用，请稍后重试。",
            "upstream_timeout": "模型服务响应超时，请稍后重试。",
            "upstream_conflict": "模型请求发生冲突，请稍后重试。",
            "authentication_failed": "模型认证失败，请检查 API 密钥。",
            "permission_denied": "当前账号没有该模型的访问权限。",
            "insufficient_quota": "模型额度不足，请检查账号额度。",
            "payment_required": "模型服务要求付费，请检查账号余额。",
            "request_rejected": "模型服务拒绝了请求，请检查模型和请求参数。",
            "tls_certificate": "模型服务的证书验证失败。",
            "proxy_failed": "连接模型服务的代理失败。",
        }.get(details.get("reason"))
        if cause and "attempt" not in context:
            message = cause
        if status:
            message = f"HTTP {status} · {message}"
        return self.target.record(code, message, **details,
            **{k: context[k] for k in ("attempt", "retry_delay_seconds", "kind", "task_id") if k in context})


class MindMaps:
    def __init__(self, get_settings, sessions, diagnostics, model_factory):
        self.get_settings = get_settings
        self.sessions = sessions
        self.diagnostics = diagnostics
        self.model_factory = model_factory
        self.data_dir = get_settings().data_dir.resolve()
        self.active = {}
        self.failures = {}

    def version(self, session, kind, task_id):
        task = retained_note(session, kind, task_id, "仅可为仍保留的完整笔记生成或查看思维导图。")
        root = (self.data_dir / ("videos" if kind == "video" else "documents")).resolve()
        folder = (root / (task.video_id if kind == "video" else task.document_id)).resolve()
        if folder.parent != root:
            raise ValueError("invalid_mind_map_folder")
        return mind_map_path(folder, task.id), task.result

    def read_version(self, kind, task_id):
        with self.sessions() as session:
            return self.version(session, kind, task_id)

    def state(self, key, path):
        try:
            info = path.stat()
            revision = f"{info.st_mtime_ns:x}-{info.st_size:x}"
        except FileNotFoundError:
            revision = None
        error = self.failures.get(key)
        status = "generating" if key in self.active else "failed" if error else "idle"
        if status == "idle" and not revision and path.with_name(f"{key[1]}.json").is_file():
            status = "outdated"
        return {"status": status, "map_revision": revision, "error": error}

    async def start(self, kind, task_id, value):
        path, note = await run_in_threadpool(self.read_version, kind, task_id)
        key = (kind, task_id)
        state = self.state(key, path)
        if state["status"] == "generating" or (state["map_revision"] and not value.replace_existing):
            return state
        current = self.get_settings()
        settings = for_profile(current, find(current, value.llm_profile_id))
        if not settings.llm_key:
            raise AppError("model_not_configured", "请先在模型设置中为所选 API 配置填写密钥。")
        self.failures.pop(key, None)
        self.active[key] = asyncio.create_task(self.generate(key, settings, note))
        return {**state, "status": "generating", "error": None}

    def save(self, kind, task_id, tree):
        with self.sessions.begin() as session:
            # 与资料删除和版本淘汰串行，生成期间被移除的版本不能重新写出文件。
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            path, _ = self.version(session, kind, task_id)
            path.parent.mkdir(exist_ok=True)
            temporary = path.with_suffix(".tmp")
            try:
                temporary.unlink(missing_ok=True)
                atomic_json(path, tree)
            finally:
                temporary.unlink(missing_ok=True)

    async def generate(self, key, settings, note):
        try:
            model = self.model_factory(settings)
            model.diagnostics = MapDiagnostics(self.diagnostics)
            payload = await run_in_threadpool(note_payload, model, note)
            async with model:
                tree = await model.generate("mind_map", payload, lambda value: check_coverage(value, len(note["chapters"])))
            # 服务关闭时允许正在进行的原子替换收尾。
            saving = asyncio.create_task(run_in_threadpool(self.save, *key, tree))
            try:
                await asyncio.shield(saving)
            except asyncio.CancelledError:
                await saving
                raise
        except Exception as exc:
            code = exc.code if isinstance(exc, AppError) else "mind_map_generation_failed"
            message = {
                "model_output_truncated": f"思维导图输出上限为 {settings.llm_output_tokens['mind_map']} Token，回答被截断。",
                "model_input_budget": "导图材料超出当前输入预算，请检查生成设置。",
                "invalid_model_output": "思维导图未通过格式或章节覆盖校验，可手动重试。",
                "model_not_configured": "所选 API 配置不可用，请检查模型设置。",
                "model_network_error": "连接模型服务失败，请检查网络。",
                "model_timeout": "思维导图请求超时，请稍后重试。",
                "model_unavailable": "模型服务暂时不可用，请稍后重试。",
                "model_response_invalid": "模型服务未返回有效的导图响应。",
                "model_output_filtered": "导图输出被模型平台拦截。",
                "model_stream_error": "导图生成时模型响应中断。",
            }.get(code, "思维导图生成失败，请检查所选 API 配置后重试。")
            self.failures[key] = MapDiagnostics(self.diagnostics).record(code, message, exc, kind=key[0], task_id=key[1])
        finally:
            self.active.pop(key, None)

    async def close(self):
        tasks = list(self.active.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def mind_map_router(maps):
    router = APIRouter(prefix="/api/v1/note-mind-maps")

    @router.get("/{kind}/{task_id}")
    async def status(kind: NoteKind, task_id: str, response: Response):
        path, _ = await run_in_threadpool(maps.read_version, kind, task_id)
        response.headers["Cache-Control"] = "no-store"
        return maps.state((kind, task_id), path)

    @router.post("/{kind}/{task_id}", status_code=202)
    async def generate(kind: NoteKind, task_id: str, value: GenerateMindMap, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return await maps.start(kind, task_id, value)

    @router.get("/{kind}/{task_id}/tree", response_model=MindMap)
    def tree(kind: NoteKind, task_id: str, response: Response):
        path, _ = maps.read_version(kind, task_id)
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise AppError("not_found", "这个笔记版本还没有思维导图。", 404) from None
        response.headers["Cache-Control"] = "no-store"
        return value

    return router
