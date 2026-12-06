"""账号富消息发送准备与结果适配；发送重试由各入口持有固定 random_id。"""
from types import SimpleNamespace

from . import mtproto
from .html_blocks import render_rich_html


async def prepare_user_rich_message(user, chat_id, rich):
    if user is None or not getattr(user, "is_initialized", False):
        raise ValueError("辅助账号未登录，无法创建或编辑富消息")
    html, attachments = render_rich_html(rich)
    files = await mtproto.upload_rich_files(user, chat_id, attachments) if attachments else None
    return mtproto.rich_html(html, files, rtl=bool(rich.get("is_rtl")),
                             skip_entity_detection=bool(rich.get("skip_entity_detection")))


async def send_user_rich_message(user, chat_id, payload, reply_id, *, random_id):
    message_id = await mtproto.send_rich_message(user, chat_id, payload, reply_id, random_id=random_id)
    return SimpleNamespace(message_id=message_id)
