"""普通实时消息编辑；发送身份由持久映射解析，正文适配对应 SDK。"""
from pyrogram.enums import ParseMode

from sync_worker.core.text import normalize_pyro_html


async def edit_realtime_message(client, chat_id, message_id, text_html, has_media, *, as_user):
    kwargs = {"chat_id": chat_id, "message_id": message_id,
              "parse_mode": ParseMode.HTML if as_user else "HTML"}
    text = normalize_pyro_html(text_html) if as_user else text_html
    if has_media:
        return await client.edit_message_caption(caption=text, **kwargs)
    return await client.edit_message_text(text=text, **kwargs)
