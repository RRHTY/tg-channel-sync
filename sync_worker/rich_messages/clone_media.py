"""历史富消息附件下载：使用 SDK 文件解析，发送结束后只清理本次临时目录。"""
from contextlib import asynccontextmanager
import asyncio
from copy import deepcopy
from pathlib import Path
import re
import tempfile

from aiogram.types import FSInputFile
from pyrogram import types

from services.sync_services import execute_with_network_retry
from sync_worker.runtime import TEMP_DIR, sync_state
from .content import MEDIA_TYPES, walk_objects
from .raw_text import field


def _parse_source(app, source, media):
    photo = media["type"] == "photo"
    identifier = media["media"].id
    original = next((item for item in field(source, "photos" if photo else "documents", []) if item.id == identifier), None)
    if original is None:
        raise ValueError(f"富消息下载缺少原始媒体对象: {identifier}")
    parsed = types.Photo._parse(app, original) if photo else types.Document._parse(app, original, media.get("file_name", ""))
    if parsed is None:
        raise ValueError(f"SDK 无法解析富消息内嵌媒体: {identifier}")
    return parsed


async def _download(app, file_id, path):
    active = None
    async def transfer():
        nonlocal active
        active = asyncio.create_task(app.download_media(file_id, file_name=str(path)))
        return await active
    try:
        result = await execute_with_network_retry(
            transfer, action_label=f"富消息附件下载 {path.name}",
            sync_state=sync_state, log_tag="SYNC_NETWORK_RETRY",
        )
    finally:
        # 停止任务时先让 SDK 关闭文件句柄，Windows 才能清理本次下载目录。
        if active is not None:
            if not active.done():
                active.cancel()
            await asyncio.gather(active, return_exceptions=True)
    if not isinstance(result, str) or not Path(result).is_file():
        raise ValueError(f"富消息附件下载未生成文件: {path.name}")
    return result


@asynccontextmanager
async def downloaded_rich_media(app, rich, source, message_id, *, sender):
    """过滤完成后才进入；同一个附件复用下载，保留所有块、说明和遮罩。"""
    result = deepcopy(rich)
    with tempfile.TemporaryDirectory(prefix=f"rich-{message_id}-", dir=TEMP_DIR) as folder:
        cache = {}
        for media in walk_objects(result):
            kind = media.get("type")
            if kind not in MEDIA_TYPES or "media" not in media:
                continue
            ref = media["media"]
            key = (kind == "photo", ref.id)
            if key not in cache:
                parsed = _parse_source(app, source, media)
                fallback = {"photo": "photo.jpg", "video": "video.mp4", "animation": "animation.mp4",
                            "audio": "audio.mp3", "voice_note": "voice.ogg", "document": "document.bin"}[kind]
                filename = re.sub(r'[<>:"/\\|?*]+', "_", media.get("file_name") or fallback)
                path = Path(folder) / f"{ref.id}_{filename}"
                downloaded = await _download(app, parsed.file_id, path)
                thumbnail = None
                if kind != "photo" and kind != "voice_note" and parsed.thumbs:
                    thumbnail = await _download(app, parsed.thumbs[-1].file_id, Path(folder) / f"{ref.id}_thumb.jpg")
                cache[key] = (downloaded, thumbnail, getattr(parsed, "mime_type", None))
            downloaded, thumbnail, mime_type = cache[key]
            if sender == "user":
                media["media"] = downloaded
                if mime_type:
                    media["mime_type"] = mime_type
                if thumbnail:
                    media["thumbnail"] = thumbnail
            else:
                media["media"] = FSInputFile(downloaded, filename=media.pop("file_name", None))
                if thumbnail:
                    media["thumbnail"] = FSInputFile(thumbnail)
            if kind == "document":
                media["disable_content_type_detection"] = True
        yield result
