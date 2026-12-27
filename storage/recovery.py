"""历史任务的补发清单。仅失败时落库，重发和人工确认都限定在原账号、来源及目标。"""
import json
from storage import state
from storage.accounts import get_mapping_owner_id
from storage.connection import _run_in_db, _fetchall, _fetchone, _executemany
from storage.deliveries import mapping_statement

_SCOPE = "source_channel_id=? AND target_channel_id=? AND owner_user_id=?"
_ADD = ("INSERT OR REPLACE INTO history_failures "
        "(source_channel_id,target_channel_id,owner_user_id,source_msg_id,mode) VALUES (?,?,?,?,?)")


async def save_failures(scope, ids, mode, reasons=None, params=None):
    # 只在失败时保存表单，不记录消息正文、账号凭据或强制重发选项。
    form = json.dumps({**params, "force_send": "0"}, ensure_ascii=False) if params else ""
    reasons = reasons or {}
    await _executemany(
        "INSERT OR REPLACE INTO history_failures "
        "(source_channel_id,target_channel_id,owner_user_id,source_msg_id,mode,reason,params) VALUES (?,?,?,?,?,?,?)",
        [(*scope, mid, mode, reasons.get(mid, ""), form) for mid in ids], commit=True)
    state.review_revision += 1


# 计数和清单共用同一条件，排除已补齐或已有回执记录的失败项。
_OPEN = """
 NOT EXISTS (SELECT 1 FROM message_sync_receipts r WHERE r.source_channel_id=f.source_channel_id
  AND r.source_msg_id=f.source_msg_id AND r.target_channel_id=f.target_channel_id AND r.owner_user_id=f.owner_user_id)
 AND NOT EXISTS (SELECT 1 FROM message_mappings m WHERE f.owner_user_id=0 AND m.source_channel_id=f.source_channel_id
  AND m.source_msg_id=f.source_msg_id AND m.target_channel_id=f.target_channel_id)
 AND NOT EXISTS (SELECT 1 FROM saved_message_mappings m WHERE f.target_channel_id=-1 AND m.owner_user_id=f.owner_user_id
  AND m.source_channel_id=f.source_channel_id AND m.source_msg_id=f.source_msg_id)
 AND NOT EXISTS (SELECT 1 FROM dialog_message_mappings m WHERE m.owner_user_id=f.owner_user_id
  AND m.source_channel_id=f.source_channel_id AND m.source_msg_id=f.source_msg_id AND m.target_channel_id=f.target_channel_id)
"""


_RECEIPTS = "FROM message_sync_receipts WHERE owner_user_id IN (0,?)"
_FAILURES = f"FROM history_failures f WHERE owner_user_id IN (0,?) AND {_OPEN}"


async def review_count():
    # 标题栏只取一个数字，不加载消息详情和原任务参数。
    row = await _fetchone(f"SELECT (SELECT COUNT(*) {_RECEIPTS}) + (SELECT COUNT(*) {_FAILURES})",
                          (get_mapping_owner_id(-1),) * 2)
    return row[0]


async def review_items():
    rows = await _fetchall(f"""
        SELECT source_channel_id,target_channel_id,owner_user_id,source_msg_id,status,reason,updated_at,'' AS mode,'' AS params
        {_RECEIPTS}
        UNION ALL
        SELECT source_channel_id,target_channel_id,owner_user_id,source_msg_id,'failed',reason,updated_at,mode,params
        {_FAILURES}
        ORDER BY updated_at DESC, source_msg_id
    """, (get_mapping_owner_id(-1),)*2)
    return [dict(source=str(s), target=str(t), owner=str(o), id=i, status=status, reason=reason,
                 stamp=stamp, mode=mode, params=json.loads(params) if params else None)
            for s,t,o,i,status,reason,stamp,mode,params in rows]


async def retry_ids(scope, selected):
    rows = await _fetchall(f"SELECT source_msg_id FROM history_failures f WHERE {_SCOPE} AND {_OPEN}", scope)
    available = {row[0] for row in rows}
    requested = set(selected)
    if not requested or not requested <= available:
        raise ValueError("补发记录已变化，请刷新后重新选择")
    return requested


async def resolve_items(scope, items, target_msg_id):
    src, tgt, owner = scope
    async def action(conn):
        await conn.execute("BEGIN IMMEDIATE")
        if owner and owner != get_mapping_owner_id(-1):
            raise ValueError("辅助账号已变更，请刷新后重试")
        for item in items:
            cursor = await conn.execute(
                f"DELETE FROM message_sync_receipts WHERE {_SCOPE} AND source_msg_id=? AND updated_at=? AND status=?",
                (*scope, item.id, item.stamp, item.status))
            if cursor.rowcount != 1:
                raise ValueError("记录已变化，请刷新后重试")
            if target_msg_id:
                sql, params = mapping_statement(src, item.id, tgt, target_msg_id, owner, True, None)
                await conn.execute(sql, params)
            else:
                # 只解除本条的阻塞，不立即投递，也不覆盖原有成功映射。
                await conn.execute(_ADD, (*scope, item.id, ''))
    await _run_in_db(action, commit=True)
    state.review_revision += 1
