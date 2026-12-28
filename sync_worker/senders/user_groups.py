"""修正 Pyrofork 文档相册上传：保留文件类型，不让 Telegram 自动识别成视频。"""
from pyrogram import raw
from pyrogram.methods.messages.send_media_group import SendMediaGroup
from pyrogram.types import InputMediaDocument

from ..runtime.state import DeliveryClient
from services.topics import thread_kwargs


class _DocumentAlbumClient:
    def __init__(self, client):
        self._client = client

    def __getattr__(self, name):
        return getattr(self._client, name)

    async def invoke(self, query, *args, **kwargs):
        if isinstance(query, raw.functions.messages.UploadMedia):
            media = query.media
            # SDK 的文档分支仅附带文件名；音频、视频分支另有对应类型属性。
            if isinstance(media, raw.types.InputMediaUploadedDocument) and all(
                isinstance(attribute, raw.types.DocumentAttributeFilename) for attribute in media.attributes
            ):
                media.force_file = True
        return await self._client.invoke(query, *args, **kwargs)


async def send_user_media_group(client, **kwargs):
    kwargs.update(thread_kwargs())
    if not any(isinstance(item, InputMediaDocument) for item in kwargs["media"]):
        return await client.send_media_group(**kwargs)
    if isinstance(client, DeliveryClient):
        # 去重包裹完整的上传与解析过程，不能把中间的原始 RPC 回包当成发送结果缓存。
        return await client._guard.send(lambda: send_user_media_group(client._client, **kwargs), client=client._client)
    # 单次调用使用独立视图，不 monkeypatch 共享 Client，也不添加发送重试。
    return await SendMediaGroup.send_media_group(_DocumentAlbumClient(client), **kwargs)
