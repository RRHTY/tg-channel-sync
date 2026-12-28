"""按历史页预取成功和待核对状态。仅当前任务使用，真实发送仍需事务内预留。"""
from contextvars import ContextVar
from storage import state
from services.topics import current_topics
from storage.accounts import get_mapping_owner_id
from storage.connection import _fetchall

_page = ContextVar("history_page", default=None)
_active = None  # 只有一个历史任务；实时投递写入时也要使对应的预取项失效。


def invalidate(source, target, owner, mid):
    if _active and _active[0] == (source, target, owner, current_topics().destination):
        _active[1].pop(mid, None)


def reset_page():
    global _active
    _active = None
    _page.set(None)


def lookup(source, target, owner, mid):
    page = _page.get()
    if page and page[0] == (source, target, owner, current_topics().destination):
        return page[1].get(mid)


async def preload(source, target, ids):
    global _active
    reset_page()
    if len(ids) < 2 or state._db_conn is None:
        return
    owner = get_mapping_owner_id(target)
    states = await delivery_states(source, target, owner, ids)
    _active = ((source, target, owner, current_topics().destination), states)
    _page.set(_active)


def delivery_query(source, target, owner, ids):
    """预取与写事务内的二次确认使用同一组隔离条件，命中成功映射和待确认回执均阻止重发。"""
    where = "source_channel_id=? AND source_msg_id IN (" + ",".join("?" for _ in ids) + ")"
    table = "saved_message_mappings" if target == -1 else "dialog_message_mappings" if owner else "message_mappings"
    topic = current_topics().destination
    if topic:
        table = "topic_message_mappings"
    query = f"SELECT source_msg_id,'mapped','' FROM {table} WHERE {where}"
    args = [source,*ids]
    if target != -1:
        query += " AND target_channel_id=?"
        args.append(target)
    if topic:
        query += " AND target_topic_id=?"
        args.append(topic)
    if owner or target == -1 or topic:
        query += " AND owner_user_id=?"
        args.append(owner)
    query += (f" UNION ALL SELECT source_msg_id,status,reason FROM message_sync_receipts WHERE {where}"
              " AND target_channel_id=? AND owner_user_id=? AND target_topic_id=?")
    return query, (*args, source, *ids, target, owner, topic)


async def delivery_states(source, target, owner, ids):
    """一页或一个相册一次查询。实时任务只消费返回值，不替换历史任务的页缓存。"""
    rows = await _fetchall(*delivery_query(source, target, owner, ids))
    states = dict.fromkeys(ids, ("new", ""))
    for mid, status, reason in rows:
        states[mid] = (status, reason)
    return states
