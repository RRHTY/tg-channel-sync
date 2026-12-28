"""按指定论坛消息串正序翻页，避免为一个小话题遍历整个群的历史记录。"""
from pyrogram import raw, utils

from services.sync_services import execute_with_network_retry
from services.topics import matches_topic
from sync_worker.runtime import sync_state
from sync_worker.runtime.control import checkpoint


async def topic_pages(app, source_id: int, topic_id: int, start: int, end: int):
    peer = await app.resolve_peer(source_id)
    cursor = max(start, topic_id + 1)
    while cursor <= end:
        await checkpoint()

        async def fetch():
            # 负偏移使返回页包含 cursor，服务器仍按新到旧返回，发送前再排序。
            return await app.invoke(raw.functions.messages.GetReplies(
                peer=peer, msg_id=topic_id, offset_id=cursor, offset_date=0,
                add_offset=-100, limit=100, min_id=0, max_id=0, hash=0,
            ))

        page = await execute_with_network_retry(fetch, action_label=f"读取话题 #{topic_id}，起始 ID {cursor}",
                                                sync_state=sync_state, log_tag="SYNC_NETWORK_RETRY")
        ids = [m.id for m in page.messages if m.id >= cursor]
        if not ids:
            break
        # 整页传入话题元数据。关闭 SDK 的逐条引用查询，回复只用本地映射还原。
        parsed = await utils.parse_messages(app, page, replies=0)
        messages = [m for m in parsed if cursor <= m.id <= end and not m.empty and m.chat
                    and m.chat.id == source_id and matches_topic(m, topic_id)]
        messages.sort(key=lambda m: m.id)
        sync_state["total"] += len(messages)
        yield messages
        cursor = max(ids) + 1
