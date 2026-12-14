"""下载器进程的有限等待与进程树清理。"""
from collections import deque
import os
import logging
import re
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from ..errors import AppError
from .failure_details import cli_failure, NETWORK_REASONS
from .failures import stream_failure

logger = logging.getLogger("studybuddy")


def downloader_args(proxy="", url=""):
    args = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--proxy", proxy, "--no-warnings", "--no-playlist",
            "--playlist-items", "1", "--no-cache-dir", "--encoding", "utf-8", "--socket-timeout", "30",
            "--retries", "3", "--fragment-retries", "3", "--extractor-retries", "3"]
    host = (urlsplit(url).hostname or "").lower()
    if host == "bilibili.com" or host.endswith(".bilibili.com") or host in {"b23.tv", "www.b23.tv"}:
        # 部分随机 Chrome 版本会让 B 站返回成功但无视频流；解析和下载使用同一已验证标识。
        args += ["--user-agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                 "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"]
    return args


def format_selector():
    return "bestvideo*+bestaudio/best/bestvideo"


def network_error_hint(url, error, proxy):
    if error.code not in {"video_download_failed", "video_download_timeout"}:
        return error
    message = error.message
    details = getattr(error, "details", {})
    if details:
        if details.get("reason") != "proxy_failed":
            return error
        return AppError(error.code, message + "\n请检查「设置 → 网络代理」。", error.status, **details)
    status = re.search(r"\bHTTP(?:\s*Error)?\s*:?\s*(\d{3})\b", message, re.I)
    if (status and status[1] in {"404", "410"}) or re.search(
            r"deleted|removed|(?:video|resource|media) not found|does not exist|unavailable video|invalid (?:url|link)|视频已删除|资源不存在", message, re.I):
        return error
    network = error.code == "video_download_timeout" or re.search(
        r"timed?\s*out|timeout|connection (?:refused|reset|aborted|closed)|(?:unable|failed) to connect|"
        r"network is unreachable|no route to host|name resolution|name or service not known|getaddrinfo|host not found|"
        r"(?:failed|unable) to resolve|SSL|TLS|certificate verify|proxyerror", message, re.I)
    host = (urlsplit(url).hostname or "").lower()
    domestic = any(host == domain or host.endswith("." + domain) for domain in (
        "bilibili.com", "bilibili.tv", "b23.tv", "xiaohongshu.com", "xhslink.com", "douyin.com", "iesdouyin.com"))
    if proxy and domestic and (network or (status and status[1] in {"403", "412", "429"})):
        hint = "请检查代理软件的分流规则，确认该站点使用合适的网络出口。"
    elif network:
        hint = "请检查「设置 → 网络代理」后重试。"
    else:
        return error
    return AppError(error.code, message + "\n" + hint, error.status, **getattr(error, "details", {}))


# 按操作系统结束下载进程树，避免取消后遗留媒体子进程。
def terminate(process):
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           capture_output=True, timeout=2, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if process.poll() is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass


# 独立监控超时与停止信号，持续消费进程输出并在退出时回收进程树。
def run_process(args, timeout, on_line=None, stop=None, input_text=None, *, stage=None):
    def phase():
        return stage() if callable(stage) else stage

    def fail(code, message, reason, status=400, upstream_status=None):
        if stage is None:
            return AppError(code, message, status)
        return AppError(code, message, status, stage=phase(), reason=reason, upstream_status=upstream_status)

    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    environment = {key: value for key, value in os.environ.items()
                   if key.lower() not in {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "ftp_proxy"}}
    environment.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    if input_text is not None:
        options["stdin"] = subprocess.PIPE
    try:
        process = subprocess.Popen(args, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE if stage is not None else subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace", env=environment, **options)
    except OSError as exc:
        if stage is None:
            raise
        reason = "tool_missing" if isinstance(exc, FileNotFoundError) else "process_start_failed"
        raise fail("video_download_failed", "无法启动媒体处理程序，请检查安装。", reason, 500) from None
    errors_tail = deque(maxlen=80)
    output_lock = threading.Lock()
    callback_failed = threading.Event()

    def drain_stderr():
        with process.stderr:
            while chunk := process.stderr.readline(4096):
                errors_tail.append(chunk)
                # --print can route progress/postprocessor events to stderr. Only the
                # fixed merger marker is accepted; no stderr text is sent to callers.
                if callable(stage) and on_line is not None and chunk.rstrip("\r\n") == "SF_STAGE:Merger":
                    with output_lock:
                        try:
                            on_line("SF_STAGE:Merger")
                        except Exception:
                            callback_failed.set()

    stderr_thread = None
    if stage is not None:
        stderr_thread = threading.Thread(target=drain_stderr, daemon=True, name="video-download-stderr")
        stderr_thread.start()
    finished = threading.Event()
    timed_out = threading.Event()
    deadline = time.monotonic() + timeout

    def watch():
        while not finished.wait(0.1):
            if stop is not None and stop.is_set():
                terminate(process)
                return
            if time.monotonic() >= deadline:
                timed_out.set()
                terminate(process)
                return

    watcher = threading.Thread(target=watch, daemon=True, name="video-download-watch")
    watcher.start()
    lines = [] if on_line is None else deque(maxlen=80)
    try:
        if input_text is not None:
            try:
                process.stdin.write(input_text)
                process.stdin.close()
            except (BrokenPipeError, OSError):
                # 继续读取子进程错误或由现有取消/超时分支解释原因。
                pass
        for line in process.stdout:
            if on_line is None:
                lines.append(line)
            else:
                with output_lock:
                    if not on_line(line.rstrip("\r\n")):
                        lines.append(line[-2000:])
        process.wait()
        if stop is not None and stop.is_set():
            raise fail("download_interrupted", "下载已中断，请重新下载。", "cancelled")
        if timed_out.is_set():
            raise fail("video_download_timeout", "链接解析或视频下载超时，请稍后重试。", "process_timeout", 503 if stage is not None else 400)
        output = "".join(lines)
        if stderr_thread is not None:
            stderr_thread.join(timeout=1)
        if callback_failed.is_set():
            raise fail("video_download_failed", "未能记录下载进度，请查看错误报告。", "internal_error", 500)
        if process.returncode:
            if stderr_thread is not None:
                reason, upstream_status = ("process_failed", None)
                if phase() not in {"merge", "ffprobe"}:
                    reason, upstream_status = cli_failure("".join(errors_tail) + "\n" + output[-12000:])
                if reason in NETWORK_REASONS:
                    error = stream_failure({"reason": reason, "status": upstream_status}, phase())
                    code = "video_download_failed" if phase() == "download" else error.code
                    raise AppError(code, error.message, error.status, **error.details)
                raise fail("video_download_failed", "媒体处理失败，请查看错误报告。", reason, 500)
            errors = [line.strip() for line in output.splitlines() if line.startswith("ERROR:")]
            message = (errors[-1] if errors else output.strip())[-2000:] or "下载器执行失败，请查看错误报告。"
            raise AppError("video_download_failed", message)
        return output
    finally:
        original_error = sys.exc_info()[0] is not None
        finished.set()
        try:
            try:
                terminate(process)
                process.wait(timeout=3)
            finally:
                process.stdout.close()
                if stderr_thread is not None:
                    stderr_thread.join(timeout=1)
                if input_text is not None and not process.stdin.closed:
                    process.stdin.close()
        except (OSError, subprocess.TimeoutExpired):
            if not original_error:
                raise
            logger.warning("download process cleanup failed", exc_info=True)
        finally:
            watcher.join(timeout=3)
