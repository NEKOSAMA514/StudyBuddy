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


async def accept_chapter_answer(content, remaining, expected, callbacks: ChapterCallbacks, *, accepted, problems) -> bool:
    """逐章记录校验结果并等待保存确认；返回是否丢弃了批外编号。"""
    drafts = parse_chapters(content)["chapters"]
    ids = [draft["chapter_id"] for draft in drafts]
    acknowledgements = []
    for request in remaining:
        identifier = request["chapter_id"]
        try:
            if ids.count(identifier) != 1:
                raise ValueError("chapter_missing_or_duplicate")
            draft = callbacks.validate_chapter(drafts[ids.index(identifier)])
            accepted[identifier] = draft
            acknowledgements.append(callbacks.accept(draft))
        except (ValidationError, ValueError) as exc:
            problems.append({"chapter_id": identifier, "error": str(exc)})
    if acknowledgements:
        await asyncio.gather(*acknowledgements)
    return any(identifier not in expected for identifier in ids)
