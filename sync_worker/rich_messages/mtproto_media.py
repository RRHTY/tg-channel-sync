"""将富文本附件转换为 MTProto 的可复用媒体引用，不产生独立聊天消息。"""
import mimetypes
from pathlib import Path

from pyrogram import raw, utils

from .mtproto_types import make_rich_type


def _document_attributes(attachment, path):
    kind = attachment["type"]
    attributes = [raw.types.DocumentAttributeFilename(file_name=attachment.get("file_name") or path.name)]
    if kind in {"video", "animation"}:
        attributes.append(raw.types.DocumentAttributeVideo(
            duration=float(attachment.get("duration") or 0),
            w=int(attachment.get("width") or 0), h=int(attachment.get("height") or 0),
            supports_streaming=kind == "video",
        ))
        if kind == "animation":
            attributes.append(raw.types.DocumentAttributeAnimated())
    elif kind in {"audio", "voice_note"}:
        attributes.append(raw.types.DocumentAttributeAudio(
            duration=int(attachment.get("duration") or 0), voice=kind == "voice_note",
            title=attachment.get("title"), performer=attachment.get("performer"),
        ))
    return attributes


async def _prepare_reference(client, peer, attachment):
    media = attachment["media"]
    kind = attachment["type"]
    thumbnail = attachment.get("thumbnail")
    if thumbnail:
        # Telegram 仅在本地文件重传时接受新缩略图，不能给已有媒体引用换封面。
        if kind == "photo" or not isinstance(media, (str, Path)) or not Path(media).is_file():
            raise ValueError("富消息自定义封面需要与本地音视频或文档一起上传")
        if not isinstance(thumbnail, (str, Path)) or not Path(thumbnail).is_file():
            raise ValueError("富消息封面必须是存在的本地图片文件")
    if isinstance(media, (raw.types.InputPhoto, raw.types.InputDocument)):
        return media
    value = str(media)
    if value.startswith(("https://", "http://")):
        upload = raw.types.InputMediaPhotoExternal(url=value) if kind == "photo" else raw.types.InputMediaDocumentExternal(url=value)
    elif Path(value).is_file():
        uploaded_file = await client.save_file(value)
        if kind == "photo":
            upload = raw.types.InputMediaUploadedPhoto(file=uploaded_file)
        else:
            upload = raw.types.InputMediaUploadedDocument(
                file=uploaded_file,
                mime_type=attachment.get("mime_type") or mimetypes.guess_type(value)[0] or "application/octet-stream",
                attributes=_document_attributes(attachment, Path(value)),
                force_file=kind == "document",
                thumb=await client.save_file(str(thumbnail)) if thumbnail else None,
            )
    else:
        return utils.get_input_media_from_file_id(value).id
    result = await client.invoke(raw.functions.messages.UploadMedia(peer=peer, media=upload))
    if isinstance(result, raw.types.MessageMediaPhoto):
        photo = result.photo
        return raw.types.InputPhoto(id=photo.id, access_hash=photo.access_hash, file_reference=photo.file_reference)
    document = result.document
    return raw.types.InputDocument(id=document.id, access_hash=document.access_hash, file_reference=document.file_reference)


async def upload_rich_files(client, chat_id, attachments):
    """attachments 与 HTML 中 tg://photo?id= 等引用共用同一个 id。"""
    if not attachments:
        return []
    peer = await client.resolve_peer(chat_id)
    files = []
    for attachment in attachments:
        reference = await _prepare_reference(client, peer, attachment)
        if isinstance(reference, raw.types.InputPhoto):
            files.append(make_rich_type("inputRichFilePhoto", id=attachment["id"], photo=reference))
        else:
            files.append(make_rich_type("inputRichFileDocument", id=attachment["id"], document=reference))
    return files
