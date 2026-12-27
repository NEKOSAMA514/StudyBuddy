"""异步生成和停止信号的竞速；停止原因仍由调用方决定。"""
import asyncio
from collections.abc import Callable
from typing import Never


async def run_until_stopped(generation, stop: asyncio.Event, raise_stopped: Callable[[], Never]):
    active = asyncio.create_task(generation)
    stopping = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait((active, stopping), return_when=asyncio.FIRST_COMPLETED)
        # 两者同时就绪时优先停止，不发布刚完成的结果。
        if stop.is_set():
            raise_stopped()
        return await active
    finally:
        active.cancel()
        stopping.cancel()
        await asyncio.gather(active, stopping, return_exceptions=True)
