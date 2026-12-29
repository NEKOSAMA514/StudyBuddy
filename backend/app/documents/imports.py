"""已确认的文档导入：单文件后台提取、批次恢复和一次性笔记提交。"""
import json
import logging
import math
import re
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import httpx
from sqlalchemy import select

from ..db import Document, DocumentTask
from ..errors import AppError, TaskInterrupted, invalid_input
from ..settings.model_profiles import for_profile, find, task_model_config, execution_settings
from ..util.json_io import atomic_json
from .extraction import DOCUMENT_EXTENSIONS, EXTRACTION_VERSION, MAX_TEXT, MAX_UNITS, document_io_error, format_error, validate_archive
from .pdf import PdfDocument, page_images, image_entries
from .image_text import ImageText
from .mineru import MinerUClient, MODES, CLOUD_FORMATS, page_markdown, supplement, read_json, remote_state, confirmed_failure
from ..recognition.model_catalog import model_ready, runtime_ready

ACTIVE = {"queued", "running"}
RECOVERABLE = ACTIVE | {"interrupted"}
PARSERS = ("local", *MODES)
IMPORT_STATUSES = (*RECOVERABLE, "failed", "done")
OCR_FIELDS = ("ocr_engine", "ocr_languages", "ocr_min_confidence", "asr_threads")
BATCH_LIMITS = {"mineru_agent": (20, 10 * 1024 * 1024), "mineru_vlm": (200, 200 * 1024 * 1024)}


def _extraction_receipt(source_id, state):
    return {
        "source_id": source_id,
        **{key: state.get(key) for key in ("status", "parser", "progress", "error", "document_id", "task_id")},
    }


def _finite_number(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("non-finite import state number")
    return number


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[\w-][\w.-]*", value) is not None


def _record_problem(state, *, receipt_only):
    """旧回执允许缺少执行字段，恢复或重试才需要完整的执行快照。"""
    if not isinstance(state, dict) or state.get("status") not in IMPORT_STATUSES:
        return "status"
    for key in ("document_id", "task_id"):
        value = state.get(key)
        if value is not None and not (key == "task_id" and value == "") and not _identifier(value):
            return key
    if state.get("parser") is not None and state["parser"] not in PARSERS:
        return "parser"
    for key in ("progress", "error"):
        if state.get(key) is not None and not isinstance(state[key], dict):
            return key
    if state["status"] == "done":
        return None  # 不再执行的旧终态只需回执。
    needs_snapshot = state["status"] in RECOVERABLE or not receipt_only
    parser, run_id = state.get("parser"), state.get("run_id")
    if parser is None or run_id is None:
        return "parser_run" if needs_snapshot else None
    # 稀疏回执可以没有运行身份；若同时留有当前编号和切换历史，两者不能互相矛盾。
    if not _identifier(run_id):
        return "parser_run"
    runs = state.get("parser_runs", {})  # 旧版没有解析器切换历史。
    if (not isinstance(runs, dict) or any(k not in PARSERS or not _identifier(v) for k, v in runs.items())
            or runs.get(parser, run_id) != run_id):
        return "parser_runs"
    if not needs_snapshot:
        return None
    if "document_id" not in state or not isinstance(state.get("progress"), dict):
        return "material"
    if not state["document_id"]:
        extensions = CLOUD_FORMATS if state["parser"] in MODES else DOCUMENT_EXTENSIONS
        if (not isinstance(state.get("extension"), str) or state["extension"] not in extensions
                or not isinstance(state.get("original"), str)
                or not re.fullmatch(r"(?:pending:)?[0-9a-f]{64}", state["original"])):
            return "material"
    ocr = state.get("ocr")
    if (not isinstance(ocr, dict) or ocr.get("ocr_engine") != "rapidocr" or any(k not in OCR_FIELDS for k in ocr)
            or not isinstance(ocr.get("ocr_languages", ""), str) or type(ocr.get("asr_threads", 1)) is not int
            or type(ocr.get("ocr_min_confidence", 0)) not in (int, float)):
        return "ocr"
    model = state.get("model")
    if "model" not in state or (model is None and state.get("task_id")):
        return "submission"
    if model is not None and (not _identifier(state.get("task_id")) or not isinstance(model, dict)
            or not all(isinstance(model.get(k), str) and model[k] for k in ("model", "provider"))
            or type(model.get("llm_input_text_limit")) is not int or model["llm_input_text_limit"] <= 0
            or not isinstance(model.get("llm_output_tokens", {}), dict)
            or (model.get("llm_profile_id") and not isinstance(model.get("llm_base_url"), str))):
        return "submission"
    return None


class _CorruptImport(AppError):
    def __init__(self, source_id, document_id):
        super().__init__("invalid_document_task_state",
                         f"来源 {source_id} 的文档导入记录损坏，无法恢复或重试。资料库中的文件仍可手动删除。",
                         409, stage="document_import", reason="corrupt_import_state")
        self.document_id = document_id


class DocumentImports:
    def __init__(self, documents, analyses, get_settings, sessions, diagnostics, operation_lock):
        self.documents, self.analyses = documents, analyses
        self.get_settings, self.sessions = get_settings, sessions
        self.diagnostics, self.operation_lock = diagnostics, operation_lock
        self.root = get_settings().data_dir / "_document_imports"
        self.root.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self._corrupt_reports = {}
        self._in_flight = {}  # 按来源保留已投递的导入，状态文件损坏时仍能判断占用。
        self.stopping = threading.Event()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="document-import")

    def folder(self, identifier):
        self.documents.folder(identifier)  # 与资料接口同样的路径检查。
        return self.root / identifier

    def _paths(self, *, oldest_first=False):
        # glob 会吞掉目录枚举错误；只允许某个来源没有 state.json。
        paths = []
        for folder in self.root.iterdir():
            path = folder / "state.json"
            try:
                stamp = path.stat().st_mtime_ns
            except (FileNotFoundError, NotADirectoryError):
                continue
            paths.append((stamp, path))
        if oldest_first:
            paths.sort(key=lambda item: item[0])
        return [path for _, path in paths]

    def _read_state(self, path, *, receipt_only):
        source_id = path.parent.name
        try:
            raw = path.read_text(encoding="utf-8")
            state = json.loads(raw, parse_float=_finite_number, parse_constant=_finite_number)
            # Python 接受单独的 UTF-16 代理项，但回执和原子保存都必须能编码为 UTF-8。
            if "\\ud" in raw or "\\uD" in raw:
                json.dumps(state, ensure_ascii=False).encode("utf-8")
        except FileNotFoundError:
            self.root.stat()  # 根目录丢失不是「从未提交」。
            return None
        except (ValueError, RecursionError):
            state, problem = None, "json"
        else:
            problem = _record_problem(state, receipt_only=receipt_only)
            if problem is None:
                return state
        target = state.get("document_id") if isinstance(state, dict) else None
        error = _CorruptImport(source_id, target if _identifier(target) else None)
        # 仅缓存诊断引用，不缓存状态或写许可；每次仍从原文件判断。不要记文件正文。
        revision = (path.stat().st_mtime_ns, problem)
        saved = self._corrupt_reports.get(source_id)
        if saved is None or saved[0] != revision:
            reference = self.diagnostics.record(error.code, error.message, error, source_id=source_id, field=problem)
            self._corrupt_reports[source_id] = revision, reference
        error.reference = self._corrupt_reports[source_id][1]
        raise error from None

    def state(self, identifier, *, receipt_only=False):
        with self.lock:
            return self._read_state(self.folder(identifier) / "state.json", receipt_only=receipt_only)

    def write(self, identifier, state):
        with self.lock:
            folder = self.folder(identifier)
            folder.mkdir(exist_ok=True)
            atomic_json(folder / "state.json", state)

    def _deletion_state(self, identifier):
        # 删除只关心归属和占用，不要求这份资料还能重新执行提取。
        sources, warning = [], None
        with self.lock:
            busy = identifier in self._in_flight or any(
                job["document_id"] == identifier for job in self._in_flight.values()
            )
            for path in self._paths():
                source = path.parent.name
                try:
                    state = self._read_state(path, receipt_only=True)
                except _CorruptImport as exc:
                    if source == identifier:
                        sources.append(path.parent)
                    elif exc.document_id == identifier or (
                            exc.document_id is None and not (self.documents.root / source).is_dir()):
                        # 另一来源的坏记录不能证明其缓存可删，保留并复用该记录的诊断。
                        warning = {**exc.reference, "message": "文档记录已删除，部分导入缓存归属不明，已保留。"}
                    continue
                if state is not None and identifier in (source, state.get("document_id")):
                    sources.append(path.parent)
                    busy = busy or state["status"] in ACTIVE
        return busy, sources, warning

    def active(self, identifier):
        return self._deletion_state(identifier)[0]

    def idle_sources(self, identifier):
        busy, sources, warning = self._deletion_state(identifier)
        if busy:
            raise AppError("document_busy", "此文档正在后台提取，请等待完成后删除。", 409)
        return sources, warning

    def public(self, identifier):
        state = self.state(identifier, receipt_only=True)
        return self._public_state(identifier, state)

    def _public_state(self, identifier, state):
        if state is None:
            return None
        # 已删除的资料不能借历史导入记录重新打开。
        with self.sessions() as session:
            if session.get(Document, state.get("document_id") or identifier) is None:
                raise AppError("document_missing", "导入记录仍在，但找不到对应的资料，可能已被删除。", 404)
        return _extraction_receipt(identifier, state)

    def summaries(self):
        # 一次读取每份导入状态，不能在资料列表中按每行反复扫描全部文件。
        result = {}
        with self.lock:
            for path, state in self._readable_states(oldest_first=True):
                target = state.get("document_id") or path.parent.name
                result[target] = _extraction_receipt(path.parent.name, state)
        return result

    def _readable_states(self, *, oldest_first=False):
        for path in self._paths(oldest_first=oldest_first):
            try:
                state = self._read_state(path, receipt_only=True)
            except _CorruptImport:
                continue
            if state is not None:
                yield path, state

    def report(self, identifier, branch, stage, message):
        with self.lock:
            state = self.state(identifier)
            state["progress"][branch] = {"stage": stage, "message": message}
            self.write(identifier, state)

    # 首次确认保存执行快照和预分配任务编号，重试沿用原配置及云端进度。
    def start(self, identifier, value):
        with self.operation_lock, self.lock:
            if self.stopping.is_set():
                raise AppError("document_busy", "服务正在关闭，请稍后重试。", 409)
            previous = self.state(identifier)
            if previous and previous["status"] in ACTIVE | {"done"}:
                return self._public_state(identifier, previous)
            current = self.get_settings()
            with self.sessions() as session:
                row = self.documents.get(session, (previous.get("document_id") or identifier) if previous else identifier)
                extension, original = row.format, row.fingerprint
                if not previous and not original.startswith("pending:"):
                    raise AppError("document_already_prepared", "文档已经提取，请沿用已有材料生成笔记。", 409)
            mode = value.parser or (previous["parser"] if previous else "local")
            if value.parser is None and previous is None and extension == "pdf":
                mode = "mineru_vlm" if current.mineru_token else "mineru_agent"
            if previous and previous.get("document_id") and previous["parser"] != mode:
                raise AppError("document_already_prepared", "材料已经提取，请重新导入原文件以更换解析方式。", 409)
            if extension not in CLOUD_FORMATS and mode != "local":
                raise invalid_input("parser_unsupported")
            if mode == "mineru_vlm" and not current.mineru_token:
                raise AppError("mineru_token_missing", "请先在 API 设置中填写 MinerU Token。")
            engine = previous["ocr"]["ocr_engine"] if previous else value.ocr_option or current.ocr_engine
            if extension in {"pdf", "docx", "pptx"} and (extension == "pdf" or mode == "local"):
                if not runtime_ready(engine):
                    raise AppError("runtime_missing", "所选 OCR 模型的运行组件不可用，请在设置中检查。")
                if not model_ready(current, engine):
                    raise AppError("model_not_downloaded", "所选 OCR 模型文件未准备好，请在设置中检查。")
            model = previous["model"] if previous else None
            generate_notes = value.generate_notes
            if generate_notes is None:
                generate_notes = previous is None or model is not None
            if generate_notes:
                if model is None:
                    settings = for_profile(current, find(current, value.llm_profile_id)) if value.llm_profile_id else current
                    if not settings.llm_key:
                        raise AppError("model_not_configured", "请先在设置中填写所选 API 配置的密钥。")
                    model = task_model_config(replace(settings, note_style=value.note_style or settings.note_style))
                task_id = (previous and previous.get("task_id")) or uuid.uuid4().hex
            else:
                model, task_id = None, None
            # 整份改用本地提取若也失败，切回原解析器时仍须沿用原批次及未知提交标志。
            runs = dict(previous.get("parser_runs", {})) if previous else {}
            if previous:
                runs[previous["parser"]] = previous["run_id"]
            if previous and previous["parser"] == mode:
                state = previous
                state.update(status="queued", error=None, model=model, task_id=task_id)
            else:
                ocr = {key: getattr(current, key) for key in OCR_FIELDS}
                ocr["ocr_engine"] = value.ocr_option or current.ocr_engine
                state = {"status": "queued", "parser": mode, "extension": extension, "original": original,
                         "model": model,
                         "ocr": previous["ocr"] if previous else ocr, "run_id": runs.get(mode) or uuid.uuid4().hex,
                         "task_id": task_id,
                         "document_id": None, "error": None, "progress": {}}
            state["parser_runs"] = {**runs, mode: state["run_id"]}
            if mode in MODES and mode in runs:
                # 只清除明确失败的云端请求；成功或状态未明的请求继续查询。
                for path in (self.folder(identifier) / state["run_id"]).glob("*/remote.json"):
                    if confirmed_failure(remote_state(path)):
                        path.unlink()
            self._enqueue(identifier, state)
            return self._public_state(identifier, state)

    def _enqueue(self, identifier, state):
        """调用方持有导入锁，登记任务后执行线程才会开始读取状态。"""
        def execute():
            try:
                self.run(identifier)
            finally:
                with self.lock:
                    # 失败后用户可能已经为同一来源提交了重试。
                    if self._in_flight.get(identifier) is state:
                        del self._in_flight[identifier]

        self.write(identifier, state)
        self.executor.submit(execute)
        self._in_flight[identifier] = state

    # 服务启动后重新排入未完成导入，正式材料和已提交任务由执行时查重复用。
    def recover(self):
        with self.lock:
            for path, state in self._readable_states():
                if state["status"] in RECOVERABLE:
                    state["status"] = "queued"
                    self._enqueue(path.parent.name, state)

    def check(self):
        if self.stopping.is_set():
            raise TaskInterrupted()

    def wait(self, seconds):
        if self.stopping.wait(seconds):
            raise TaskInterrupted()

    # 按持久化状态接续提取、保存材料和提交笔记，交接窗口中断也不重复建任务。
    def run(self, identifier):
        stage = "document_import"
        try:
            self.check()
            state = self.state(identifier)
            state["status"] = "running"
            self.write(identifier, state)
            # 数据库提交成功、导入状态尚未落盘时重启，不需要再次解析配置或创建任务。
            task_id = state.get("task_id")
            if task_id:
                with self.sessions() as session:
                    submitted = session.get(DocumentTask, task_id)
                    already_submitted = submitted is not None and submitted.document_id == state["document_id"]
                if already_submitted:
                    state.update(status="done", error=None)
                    self.write(identifier, state)
                    return
            settings = replace(self.get_settings(), **state["ocr"])
            mode = state["parser"]
            identity = json.dumps({"parser": mode, "is_ocr": mode == "mineru_vlm", "ocr": state["ocr"],
                                   "version": EXTRACTION_VERSION}, sort_keys=True) if mode in MODES else None
            content = None
            if not state["document_id"]:
                # 相同原件、解析参数和 OCR 已有完整材料时，不再请求云端。
                fingerprint = self.documents.fingerprint(state["extension"], state["original"].removeprefix("pending:"), settings.ocr_engine, identity)
                with self.sessions() as session:
                    existing = session.scalar(select(Document.id).where(Document.fingerprint == fingerprint))
                    pending_exists = session.get(Document, identifier) is not None
                if mode in MODES and not existing:
                    stage = "document_cloud"
                    content = self.cloud(identifier, state, settings)
                self.check()
                stage = "document_save" if content is not None or existing else "document_extract"
                self.report(identifier, "merge", "保存材料", "正在保存完整提取内容")
                if not pending_exists and existing:
                    prepared = {"id": existing}
                else:
                    prepared = self.documents.prepare(identifier, state["ocr"]["ocr_engine"], _settings=settings,
                        _content=content if not existing else {"units": [], "warnings": [], "character_count": 0}, _identity=identity, check_stop=self.check)
                stage = "document_save"
                with self.lock:
                    if identifier in self._in_flight:
                        self._in_flight[identifier]["document_id"] = prepared["id"]
                    state = self.state(identifier)
                    state["document_id"] = prepared["id"]
                    self.write(identifier, state)
                self.report(identifier, "merge", "材料已保存", "完整提取内容已保存到本机")
            self.check()
            if state["model"] is not None:
                stage = "document_submit"
                settings = execution_settings(settings, state["model"])
                self.report(identifier, "notes", "检查并生成笔记", "材料已就绪，正在执行现有预检")
                result = self.analyses.create(state["document_id"], None, task_id=task_id, settings=settings)
                task_id = result["task_id"]
                self.report(identifier, "notes", "已提交笔记任务", "按确认配置继续生成笔记")
            with self.lock:
                state = self.state(identifier)
                state.update(status="done", task_id=task_id, error=None)
                self.write(identifier, state)
        except _CorruptImport:
            return  # 入队后文件才损坏：读取处已记录，不能再写 failed。
        except TaskInterrupted:
            with self.lock:
                state = self.state(identifier)
                state["status"] = "interrupted"
                self.write(identifier, state)
        except Exception as exc:
            failure = exc if isinstance(exc, AppError) else document_io_error(exc)
            if not failure and stage == "document_cloud":
                if isinstance(exc, httpx.HTTPError):
                    status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                    reason = "upstream_http" if status else "upstream_timeout" if isinstance(exc, httpx.TimeoutException) else "transport_failed"
                    failure = AppError("mineru_failed", "MinerU 云端解析请求失败。", reason=reason, upstream_status=status)
                elif state["extension"] == "pdf" and format_error(exc, "pdf"):
                    # 云端提交前也会在本机读取 PDF 页；不要将结果包异常算作原件损坏。
                    failure = AppError("invalid_document", "PDF 无法解析。", reason="invalid_format")
            code = failure.code if failure else "internal_error"
            message = failure.message if failure else "文档提取或笔记提交失败。"
            details = {"stage": stage, **(failure.details if failure else {"reason": "unexpected"})}
            reference = self.diagnostics.record(code, message, exc, document_id=identifier, **details)
            with self.lock:
                state = self.state(identifier)
                state.update(status="failed", error=reference)
                self.write(identifier, state)

    # 合并云端正文与对应页的图片 OCR，完成结果落盘后供重启直接复用。
    def cloud(self, identifier, state, settings):
        folder = self.folder(identifier) / state["run_id"]
        folder.mkdir(exist_ok=True)
        cached = read_json(folder / "content.json")
        if cached:
            self.report(identifier, "merge", "复用结果", "复用已合并的完整材料")
            return cached
        if state["extension"] in {"ppt", "pptx"}:
            return self.cloud_presentation(identifier, state, settings, folder)
        source = self.documents.folder(identifier) / "original.pdf"
        # OCR 与网络等待并行；识别器始终留在自身执行线程。
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="document-image-ocr") as executor:
            ocr = executor.submit(self.images, source, folder, settings, identifier)
            results = self.cloud_batches(source, folder, state["parser"], settings.mineru_token, identifier)
            records, warnings = ocr.result()
        self.check()
        units = []
        for batch, text, blocks in results:
            first, last = batch["first"], batch["last"]
            if blocks is None:
                text = supplement(text, [r for r in records if first <= r["page"] <= last])
                units.append({"label": f"第 {first}–{last} 页" if first != last else f"第 {first} 页",
                              "locator": {"page_start": first, "page_end": last}, "text": text})
            else:
                for page in range(first, last + 1):
                    body = page_markdown([b for b in blocks if b["page_idx"] == page - first])
                    units.append({"label": f"第 {page} 页", "locator": {"page": page},
                                  "text": supplement(body, [r for r in records if r["page"] == page])})
        return self.save_cloud_content(identifier, folder, units, warnings)

    def save_cloud_content(self, identifier, folder, units, warnings):
        character_count = sum(len(unit["text"]) for unit in units)
        if character_count > MAX_TEXT:
            raise AppError("document_limit", "文档内容超过500万字符，请拆分后上传。")
        content = {"version": EXTRACTION_VERSION, "units": [{**unit, "id": f"D{i}", "format": "markdown"} for i, unit in enumerate(units, 1)],
                   "warnings": warnings, "character_count": character_count}
        self.report(identifier, "merge", "合并材料", "已整理完整云端解析材料")
        atomic_json(folder / "content.json", content)
        return content

    # Office 原件由 MinerU 原生解析；不作为 PDF 打开，也不重复运行本地图片 OCR。
    def cloud_presentation(self, identifier, state, settings, folder):
        extension, mode = state["extension"], state["parser"]
        source = self.documents.folder(identifier) / ("original." + extension)
        page_limit, size_limit = BATCH_LIMITS[mode]
        if source.stat().st_size > size_limit:
            raise AppError("document_limit", f"演示文稿超过当前 MinerU 接口的 {size_limit // 1024 ** 2} MB 上限，请更换解析方式或拆分后上传。")
        try:
            if extension == "ppt":
                from .legacy_ppt import presentation_units
                pages = sum(1 for _ in presentation_units(source, self.check, MAX_UNITS))
            else:
                from pptx import Presentation
                validate_archive(source, extension)
                pages = len(Presentation(source).slides)
        except (AppError, TaskInterrupted):
            raise
        except Exception as exc:
            if not format_error(exc, extension):
                raise
            raise AppError("invalid_document", "无法读取演示文稿页数，请检查文件是否损坏或已加密。",
                           reason="invalid_format") from exc
        if not 0 < pages <= page_limit:
            raise AppError("document_limit", f"当前 MinerU 接口每份演示文稿最多 {page_limit} 页，请更换解析方式或拆分文件。")
        self.check()
        report = lambda stage, message: self.report(identifier, "cloud", stage, message)
        text, blocks = MinerUClient(settings.mineru_token, self.check, self.wait, report).parse(source, folder / "source", mode, pages)
        if blocks is None:
            units = [{"label": f"幻灯片 1–{pages}", "locator": {"slide_start": 1, "slide_end": pages}, "text": text}]
        else:
            units = [{"label": f"幻灯片 {page + 1}", "locator": {"slide": page + 1},
                      "text": page_markdown([block for block in blocks if block["page_idx"] == page])}
                     for page in range(pages)]
        return self.save_cloud_content(identifier, folder, units, [])

    # 同时按页数和上传大小拆分 PDF，每批保留远端状态以避免重复上传。
    def cloud_batches(self, source, folder, mode, token, identifier):
        results = []
        limit, size = BATCH_LIMITS[mode]
        with PdfDocument(source, check=self.check, max_pages=MAX_UNITS) as document:
            first = 0
            while first < document.page_count:
                self.check()
                last = min(first + limit, document.page_count)
                batch_folder = folder / f"{first + 1}"
                batch_folder.mkdir(exist_ok=True)
                batch = read_json(batch_folder / "batch.json")
                if not batch:
                    while True:
                        raw = document.write_pages(first, last)
                        if len(raw) <= size:
                            break
                        if last == first + 1:
                            raise AppError("document_limit", "PDF 单页超过解析接口大小限制，请选择本地提取或压缩原文件。")
                        last = first + max(1, (last - first) // 2)
                    temporary = batch_folder / "batch.pdf.part"
                    temporary.write_bytes(raw)
                    temporary.replace(batch_folder / "batch.pdf")
                    batch = {"first": first + 1, "last": last}
                    atomic_json(batch_folder / "batch.json", batch)
                else:
                    last = batch["last"]
                report = lambda stage, message: self.report(identifier, "cloud", stage, f"第 {first + 1}–{last} 页 · {message}")
                client = MinerUClient(token, self.check, self.wait, report)
                text, blocks = client.parse(batch_folder / "batch.pdf", batch_folder, mode, last - first)
                results.append((batch, text, blocks))
                first = last
        self.report(identifier, "cloud", "云端解析完成", "所有批次的官方结果已保存")
        return results

    # 逐页保存 OCR 进度和警告，中断恢复时只处理尚未完成的页面。
    def images(self, source, folder, settings, identifier):
        saved = read_json(folder / "ocr.json", {"pages": 0, "records": [], "cache": {}, "warnings": []})
        images = ImageText(settings, self.diagnostics, self.check)
        images.cache, images.warnings = saved["cache"], saved["warnings"]
        with PdfDocument(source, check=self.check, max_pages=MAX_UNITS) as document:
            cache_keys = {}
            if 0 < saved["pages"] < document.page_count:
                # 编码变化不使旧识别失效；映射只存在内存中，不增加缓存条目或改写旧摘要。
                completed = {(r["page"], r["image"]): r["digest"] for r in saved["records"]}
                for index in sorted({r["page"] - 1 for r in saved["records"]}):
                    page = document.read_page(index, text=False)
                    for number, raw, digest in image_entries(page):
                        key = completed.get((index + 1, number))
                        if raw is not None and key in images.cache:
                            cache_keys.setdefault(digest, key)
            for index in range(saved["pages"], document.page_count):
                self.check()
                page = document.read_page(index, text=False)
                self.report(identifier, "ocr", "本地图片 OCR", f"第 {index + 1}/{document.page_count} 页")
                images.warnings.extend(page["warnings"])
                _, records = page_images(page, images, cache_keys)
                saved["records"].extend(records)
                saved.update(pages=index + 1, cache=images.cache, warnings=images.warnings)
                atomic_json(folder / "ocr.json", saved)
                self.check()
        self.report(identifier, "ocr", "图片识别完成", "已保存图片文字及识别警告")
        return saved["records"], saved["warnings"]

    def close(self):
        self.stopping.set()
        logging.getLogger("studybuddy").info("document_import_shutdown_waiting; waiting for OCR safe point and saved state")
        self.executor.shutdown(wait=True)

    def discard(self, identifier, *, sources=None):
        """只清理锁内已确认归属的空闲来源；直接调用时也不能跳过检查。"""
        with self.lock:
            if sources is None:
                sources, _ = self.idle_sources(identifier)
            for folder in sources:
                target = folder.resolve()
                if target.parent != self.root.resolve() or folder.is_symlink() or folder.is_junction():
                    raise AppError("invalid_document", "提取缓存目录不安全，未清理该路径。")
                shutil.rmtree(target)
                self._corrupt_reports.pop(folder.name, None)
