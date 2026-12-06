"""复用入站 Bot file_id 发送相册，保留分组、各项说明和回复，无需下载。"""
from aiogram.types import ReplyParameters

from sync_worker.core.media import extract_upload_metadata
from sync_worker.core.text import normalize_bot_html
from sync_worker.senders.groups import AIO_MEDIA_CLS


def build_cached_album_media(group, captions):
    media = []
    for item, caption in zip(group, captions):
        kind = next(kind for kind in AIO_MEDIA_CLS if getattr(item, kind, None))
        source = item.photo[-1] if kind == "photo" else getattr(item, kind)
        values = {"media": source.file_id, "caption": normalize_bot_html(caption), "parse_mode": "HTML"}
        values.update(extract_upload_metadata(item, kind))
        if kind in {"photo", "video"}:
            values["has_spoiler"] = bool(item.has_media_spoiler)
            values["show_caption_above_media"] = bool(item.show_caption_above_media)
        media.append(AIO_MEDIA_CLS[kind](**values))
    return media


def album_reply_parameters(reply_to_id, quote_data):
    if not reply_to_id:
        return None
    values = {"message_id": reply_to_id}
    if quote_data:
        values.update(quote=quote_data["text"], quote_position=quote_data.get("position"),
                      quote_entities=quote_data.get("entities"))
    return ReplyParameters(**values)
