"""按指定会话分页，不能用账号全局的连续消息 ID 批量读取私聊。"""
from services.sync_services import execute_with_network_retry
from sync_worker.core.media import get_msg_meta
from sync_worker.rich_messages.history import is_unreadable_media
from sync_worker.runtime import sync_state


def dialog_message_allowed(message, peer, settings):
    if message.empty or not message.chat or message.chat.id != peer or message.service:
        return False
    _, key = get_msg_meta(message, "api")
    return settings.get(key, "1") != "0" or is_unreadable_media(message)


async def iter_dialog_history(app, peer, start, end, settings, outcome):
    # 负偏移从下界向新消息取一页，首尾页可能重叠。仅保留一页和未结束的相册。
    cursor = start
    album = []
    sync_state["total"] = 0
    while cursor <= end and not sync_state["stop_requested"]:
        async def page():
            items = {}
            async for msg in app.get_chat_history(peer, offset_id=cursor, offset=-100, limit=100, reverse=True):
                if msg.id in items:
                    break
                items[msg.id] = msg
                if msg.id >= end:
                    break
            return [items[key] for key in sorted(items) if cursor <= key <= end]

        messages = await execute_with_network_retry(
            page, action_label="读取会话历史", sync_state=sync_state, log_tag="SYNC_NETWORK_RETRY",
        )
        if not messages:
            break
        cursor = messages[-1].id + 1
        sync_state["total"] += len(messages)
        for msg in messages:
            if sync_state["stop_requested"]:
                return
            if not dialog_message_allowed(msg, peer, settings):
                outcome.record("skipped")
                sync_state["current"] += 1
                continue
            if album and album[0].media_group_id != msg.media_group_id:
                yield album
                album = []
            if msg.media_group_id:
                album.append(msg)
            else:
                yield [msg]
    if album and not sync_state["stop_requested"]:
        yield album
