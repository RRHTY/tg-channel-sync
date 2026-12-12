"""收藏夹账号归属与旧断点接管；只允许已验证账号继承自己的记录。"""
from __future__ import annotations
import aiosqlite
from contextlib import contextmanager
from contextvars import ContextVar
from storage import state
from storage.connection import (
    _run_in_db,
)


_dialog_owner = ContextVar("dialog_owner", default=0)


@contextmanager
def dialog_scope(owner_id):
    # 私聊消息 ID 只在当前账号内有效，不能与并行的 Bot 投递共用去重记录。
    token = _dialog_owner.set(owner_id)
    try:
        yield
    finally:
        _dialog_owner.reset(token)


def get_mapping_owner_id(target_channel_id: int) -> int:
    return state._saved_message_account_id if target_channel_id == -1 else _dialog_owner.get()


def clear_saved_message_account() -> None:

    state._saved_message_account_id = 0


def _delivery_owner_id(target_channel_id: int, owner_user_id: int | None) -> int:
    if target_channel_id != -1 and not _dialog_owner.get():
        return 0
    return get_mapping_owner_id(target_channel_id) if owner_user_id is None else int(owner_user_id)


def _require_saved_owner(owner_id: int) -> int:
    if owner_id <= 0:
        raise ValueError("收藏夹目标需要先完成辅助账号登录并验证账号")
    return owner_id


async def bind_saved_message_account(account_id: int) -> None:

    owner_id = _require_saved_owner(int(account_id))

    async def action(conn: aiosqlite.Connection):
        await conn.execute("BEGIN IMMEDIATE")
        frozen = await (await conn.execute(
            "SELECT setting_value FROM global_settings WHERE setting_key = 'saved_messages_legacy_owner_id'"
        )).fetchone()
        migrated = await (await conn.execute(
            "SELECT 1 FROM global_settings WHERE setting_key = 'saved_messages_legacy_migrated'"
        )).fetchone()
        if frozen and frozen[0] == str(owner_id) and not migrated:
            # Keep the original rows as an archive; only the verified original account receives a copy.
            await conn.execute(
                "INSERT OR IGNORE INTO saved_message_mappings "
                "(owner_user_id, source_channel_id, source_msg_id, target_msg_id) "
                "SELECT ?, source_channel_id, source_msg_id, target_msg_id FROM message_mappings WHERE target_channel_id = -1",
                (owner_id,),
            )
            await conn.execute(
                "INSERT OR IGNORE INTO saved_poll_positions (owner_user_id, source_id, source_ref, last_polled_message_id) "
                "SELECT ?, source_id, source_ref, last_polled_message_id FROM channel_mappings "
                "WHERE target_id = -1 AND source_mode = 'public_user'",
                (owner_id,),
            )
            await conn.execute(
                "INSERT INTO global_settings (setting_key, setting_value) VALUES ('saved_messages_legacy_migrated', '1')"
            )

    await _run_in_db(action, commit=True)
    state._saved_message_account_id = owner_id
