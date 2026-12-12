"""收藏夹和私聊由已登录的 Telegram 账号解析，规则只保存稳定的数字 ID。"""
from contextlib import asynccontextmanager

import database as db
from services.sync_services import (
    begin_saved_messages_operation, finish_saved_messages_operation, normalize_channel_username,
)


def dialog_owner(user):
    owner = getattr(getattr(user, "me", None), "id", None)
    if not getattr(user, "is_initialized", False) or not owner or owner != db.get_mapping_owner_id(-1):
        raise ValueError("请先完成辅助账号登录")
    return owner


async def resolve_dialog(user, kind, reference):
    owner = dialog_owner(user)
    if kind == "saved":
        return owner, "收藏夹"
    value = reference.strip()
    peer = int(value) if value.isdecimal() else normalize_channel_username(value)
    if not peer or kind != "private":
        raise ValueError("请填写私聊对象的用户 ID、@用户名或 t.me 链接")
    chat = await user.get_chat(peer)
    if chat.id <= 0:
        raise ValueError("请选择个人或机器人私聊")
    if chat.id == owner:
        raise ValueError("自己的账号请直接选择收藏夹")
    return chat.id, chat.first_name or chat.username or str(chat.id)


@asynccontextmanager
async def dialog_session(user, owner):
    """复用账号切换锁，防止任务排队期间切换到另一个账号。"""
    if not owner:
        yield
        return
    acquired = await begin_saved_messages_operation("saved", -1)
    try:
        if dialog_owner(user) != owner:
            raise ValueError("辅助账号已变更，请重新选择会话")
        with db.dialog_scope(owner):
            yield
    finally:
        await finish_saved_messages_operation(acquired)
