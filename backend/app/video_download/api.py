from typing import Literal
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field


class VideoLink(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    url: str = Field(min_length=1, max_length=4096)
    bilibili_mode: Literal["auto", "anonymous"] = Field(
        default="auto", description="auto 使用当前已确认登录的 B 站会话；anonymous 不使用会话。")


class DownloadInput(VideoLink):
    quality: int = Field(default=360, ge=1)


# 连接链接解析、下载状态与目录打开接口，后台工作由下载管理器持有。
def download_router(downloads):
    router = APIRouter(prefix="/api/v1/video-downloads", tags=["video-downloads"])

    @router.post("/parse")
    def parse(value: VideoLink):
        return downloads.parse(value.url, bilibili_mode=value.bilibili_mode)

    @router.post("", status_code=202)
    def start(value: DownloadInput):
        return downloads.start(value.url, value.quality, bilibili_mode=value.bilibili_mode)

    @router.get("/{identifier}")
    def status(identifier: str):
        return downloads.get(identifier)

    @router.post("/{identifier}/reveal")
    def reveal(identifier: str):
        return downloads.reveal(identifier)

    return router
