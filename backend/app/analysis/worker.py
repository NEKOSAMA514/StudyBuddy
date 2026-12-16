"""本地任务队列、重启恢复与待清理检查点调度。"""
import logging
import queue
import sqlite3
import threading
import time
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
from ..db import now
from ..errors import AppError
from .activity import fail_preflight, in_session

logger = logging.getLogger("studybuddy")


class ClaimFailure(Exception):
    """区分读取和提交失败；后者的事务结果可能未知。"""


def _temporary_read(exc):
    if isinstance(exc, PoolTimeout):
        return True
    if isinstance(exc, OperationalError):
        if exc.connection_invalidated:
            return True
        exc = exc.orig
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, "sqlite_errorcode", 0) & 0xff
    return code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} or str(exc) in {
        "database is locked", "database table is locked", "database is busy"}


def claim_task(sessions, table, task_id, attempt, shutdown, diagnostics, check_generation, *, stage=None):
    """版本检查和领取共用一个写事务。只在读状态之前或期间重试，绝不重放提交或生成。"""
    delays = (0.1, 0.3)
    for index in range(len(delays) + 1):
        if shutdown is not None and shutdown.is_set():
            return None
        reading = True
        try:
            with sessions.begin() as session:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                task = session.get(table, task_id)
                reading = False
                if not task or task.status != "queued" or attempt is not None and task.attempts != attempt:
                    return None
                if shutdown is not None and shutdown.is_set():
                    return None
                try:
                    check_generation(task.config)
                except AppError as exc:
                    fail_preflight(session, task, diagnostics, exc)
                    return None
                task.status, task.error, task.updated_at = "running", None, now()
                if stage:
                    task.stage = stage
            return task
        except Exception as exc:
            if not reading:
                raise ClaimFailure("claim_failed") from exc
            if shutdown is not None and shutdown.is_set():
                return None
            if index == len(delays) or not _temporary_read(exc):
                raise ClaimFailure("claim_read_failed") from exc
            if shutdown is None:
                time.sleep(delays[index])
            elif shutdown.wait(delays[index]):
                return None


class Worker:
    """本地单进程串行工作线程。数据库是状态真源，队列不是持久化消息系统。"""
    def __init__(self, sessions, diagnostics, handlers):
        self.sessions, self.diagnostics = sessions, diagnostics
        self._handlers = dict(handlers)
        self.pending = queue.Queue()
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self._dispatch_lock = threading.Lock()
        self.active = None
        self._failures = {}
        self.thread = threading.Thread(target=self.loop, daemon=True, name="analysis-worker")

    def register(self, kind, table, pipeline):
        """在工作线程启动前注册处理器，也支持注入测试用流程。"""
        if self.thread.is_alive():
            raise RuntimeError("cannot change handlers while the worker is running")
        self._handlers[kind] = table, pipeline

    def cancel(self, kind, task_id):
        self._handlers[kind][1].cancel_model(task_id)

    # 重启时修正未完成状态，并按最近入队时间恢复视频与文档的统一队列。
    def start(self):
        queued = []
        with self.sessions.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            for kind, (table, pipeline) in self._handlers.items():
                for task in session.scalars(select(table).where(table.status == "stopping")):
                    task.status, task.error, task.updated_at = "paused", None, now()
                    in_session(session, task, self.diagnostics)
                for task in session.scalars(select(table).where(table.status == "running")):
                    task.status = "interrupted"
                    task.error = {"code": "interrupted", "message": pipeline.recovery_message}
                    task.error = {**task.error, **pipeline.diagnostics.record("interrupted", "服务重启，任务已中断。", task_id=task.id, stage=task.stage)}
                    task.updated_at = now()
                    in_session(session, task, self.diagnostics)
                queued.extend((t.updated_at, kind, t.id, t.attempts) for t in session.scalars(select(table).where(table.status == "queued")))
        for _, kind, task_id, attempt in sorted(queued):
            self.submit(kind, task_id, attempt)
        self.thread.start()

    def submit(self, kind, task_id, attempt):
        item = kind, task_id, attempt
        with self._dispatch_lock:
            if self.stopping.is_set() or self.active == item:
                return
            # 只把更新的尝试排到队尾；晚到的旧提交不能挤掉新尝试。
            with self.pending.mutex:
                for old in self.pending.queue:
                    if old[:2] == item[:2]:
                        if old[2] >= attempt:
                            return
                        self.pending.queue.remove(old)
                        self.pending.unfinished_tasks -= 1
                        break
            self.pending.put(item)

    def _save_failure(self, item, reference):
        kind, task_id, attempt = item
        table, _ = self._handlers[kind]
        with self.sessions.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            task = session.scalar(select(table).where(table.id == task_id, table.attempts == attempt))
            if not task or task.status not in {"queued", "running", "stopping"}:
                return
            if reference["reason"] == "claim_read_failed" and task.status != "queued":
                return
            if task.status == "stopping":
                task.status, task.error = "paused", None
            else:
                task.status, task.error = "failed", reference
            task.updated_at = now()
            in_session(session, task, self.diagnostics)

    def _flush_failures(self):
        # 数据库暂时不可写时仅保留终态和原编号，恢复后补写，不再领取或执行。
        for item, reference in list(self._failures.items()):
            try:
                self._save_failure(item, reference)
            except Exception:
                logger.warning("task=%s failure_save_pending error_id=%s", item[1], reference["error_id"])
                break
            del self._failures[item]

    # 串行执行仍处于排队状态的任务，并定期补清成功任务的检查点。
    def loop(self):
        next_cleanup = next_flush = 0
        while not self.stopping.is_set():
            if self._failures and time.monotonic() >= next_flush:
                self._flush_failures()
                next_flush = time.monotonic() + 1
            if time.monotonic() >= next_cleanup:
                for _, pipeline in self._handlers.values():
                    pipeline.retry_checkpoint_cleanup()
                next_cleanup = time.monotonic() + 60
            try:
                item = self.pending.get(timeout=0.5)
            except queue.Empty:
                continue
            kind, task_id, attempt = item
            try:
                with self._dispatch_lock:
                    if self.stopping.is_set() or item in self._failures:
                        continue
                    self.active = item
                _, pipeline = self._handlers[kind]
                pipeline.run(task_id, attempt=attempt, shutdown=self.stopping)
            except Exception as exc:
                claim = isinstance(exc, ClaimFailure)
                # SQL 异常可能包含待写入的配置、草稿和绑定参数，只记故障类型。
                self._failures[item] = self.diagnostics.record(
                    "worker_failed", "后台任务未能完成。", task_id=task_id, kind=kind, attempt=attempt,
                    stage="task_claim" if claim else "task_execution",
                    reason=str(exc) if claim else "execution_failed",
                    error_type=type(exc.__cause__ if claim else exc).__name__)
                self._flush_failures()
                next_flush = time.monotonic() + 1
            finally:
                with self._dispatch_lock:
                    self.active = None
                self.pending.task_done()

    # 阻止新任务启动，取消当前模型请求并等待工作线程完成收尾。
    def stop(self):
        with self._dispatch_lock:
            self.stopping.set()
            active = self.active
        try:
            if active:
                self.cancel(*active[:2])
        finally:
            if self.thread.ident is not None:
                while self.thread.is_alive():
                    self.thread.join(timeout=5)
                    if self.thread.is_alive():
                        logger.info("worker_shutdown_waiting task=%s; waiting for operation cleanup", active)
