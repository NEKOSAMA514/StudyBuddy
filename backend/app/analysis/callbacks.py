"""章节输出的显式校验及持久化确认接口。"""
import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import ValidationError

from .markdown import parse_chapters


@dataclass(frozen=True)
class ChapterCallbacks:
    validate_batch: Callable[[dict], dict | None]
    validate_chapter: Callable[[dict], dict]
    # 模型客户端必须等待持久化确认，才能修正缺失章节或返回整批结果。
    accept: Callable[[dict], Awaitable[None]]

    def __call__(self, value: dict) -> dict | None:
        return self.validate_batch(value)

    async def confirm(self, candidates, accepted):
        """同步提交或异步确认都可能失败；仅在本章确认成功后记入 accepted。"""
        async def save(identifier, draft):
            await self.accept(draft)
            accepted[identifier] = draft

        pending = [asyncio.create_task(save(i, draft)) for i, draft in candidates.items()]
        try:
            await asyncio.gather(*pending)
        except BaseException:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            raise


def validate_chapter_answer(content, remaining, expected, callbacks: ChapterCallbacks):
    """只解析、校验一轮回答，不提交或确认任何章节。"""
    drafts = parse_chapters(content)["chapters"]
    ids = [draft["chapter_id"] for draft in drafts]
    candidates, problems = {}, []
    for request in remaining:
        identifier = request["chapter_id"]
        try:
            if ids.count(identifier) != 1:
                raise ValueError("chapter_missing_or_duplicate")
            candidates[identifier] = callbacks.validate_chapter(drafts[ids.index(identifier)])
        except (ValidationError, ValueError) as exc:
            problems.append({"chapter_id": identifier, "error": str(exc)})
    return candidates, problems, any(identifier not in expected for identifier in ids)
