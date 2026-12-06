"""在现有辅助账号连接上读取、发送和编辑原生富消息，不升级 SDK 全协议层。"""
from pyrogram import raw

from .mtproto_types import make_rich_type
from .mtproto_media import upload_rich_files
from .user_copy import UnconfirmedRichCopyError


class UnconfirmedRichSendError(UnconfirmedRichCopyError):
    """提交已返回但缺少目标 ID；交给投递保护保留待核对状态。"""


async def get_rich_message(client, chat_id, message_id):
    peer = await client.resolve_peer(chat_id)
    result = await client.invoke(make_rich_type("messages.getRichMessage", peer=peer, id=message_id))
    message = next((item for item in result.messages if item.id == message_id), None)
    rich = getattr(message, "rich_message", None)
    if rich is None:
        if isinstance(getattr(message, "media", None), raw.types.MessageMediaUnsupported):
            raise ValueError(
                f"当前协议层无法读取消息 {message_id} 的富消息结构；"
                "含内嵌文件等新版块的消息可改用实时同步或 Desktop JSON 导入"
            )
        raise ValueError(f"消息 {message_id} 没有可读取的富消息结构")
    return rich


def _input_rich_message(rich):
    """保留原始结构与媒体引用；本地 JSON 媒体使用上传后的 InputRichFile。"""
    return make_rich_type(
        "inputRichMessage", blocks=rich.blocks, rtl=bool(rich.rtl),
        photos=[raw.types.InputPhoto(id=photo.id, access_hash=photo.access_hash, file_reference=photo.file_reference)
                for photo in rich.photos] or None,
        documents=[raw.types.InputDocument(id=document.id, access_hash=document.access_hash, file_reference=document.file_reference)
                   for document in rich.documents] or None,
    )


def _sent_message_id(result, random_id):
    for update in getattr(result, "updates", ()):
        if isinstance(update, raw.types.UpdateMessageID) and update.random_id == random_id:
            return update.id
    for update in getattr(result, "updates", ()):
        if isinstance(update, (raw.types.UpdateNewMessage, raw.types.UpdateNewChannelMessage)):
            return update.message.id
    raise UnconfirmedRichSendError("富消息已提交，但回包没有目标消息 ID；请先核对目标消息")


async def send_rich_message(client, chat_id, rich, reply_to_id=None, *, random_id=None):
    peer = await client.resolve_peer(chat_id)
    random_id = client.rnd_id() if random_id is None else random_id
    payload = rich if getattr(rich, "QUALNAME", "").startswith("inputRichMessage") else _input_rich_message(rich)
    result = await client.invoke(make_rich_type(
        "messages.sendMessage", peer=peer, message="", random_id=random_id,
        rich_message=payload,
        reply_to=raw.types.InputReplyToMessage(reply_to_msg_id=reply_to_id) if reply_to_id else None,
    ))
    return _sent_message_id(result, random_id)


async def edit_rich_message(client, chat_id, message_id, rich):
    peer = await client.resolve_peer(chat_id)
    payload = rich if getattr(rich, "QUALNAME", "").startswith("inputRichMessage") else _input_rich_message(rich)
    await client.invoke(make_rich_type("messages.editMessage", peer=peer, id=message_id, rich_message=payload))


def rich_html(html, files=None, rtl=False, skip_entity_detection=False):
    return make_rich_type(
        "inputRichMessageHTML", html=html, files=files or None,
        rtl=rtl, noautolink=skip_entity_detection,
    )
