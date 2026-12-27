"""日志读取、导出、清理与 SSE；沿用原游标批次和事件格式。"""
import asyncio
import json
from datetime import datetime
from fastapi import Request
from fastapi.responses import Response
from fastapi.responses import StreamingResponse
import database as db
from storage import recovery, state
from sync_worker.runtime.control import run
from fastapi import APIRouter
from web import runtime
from web.routes.auth import get_user_auth_status

router = APIRouter()


@router.get("/api/stream")
async def sse_stream(request: Request):
    async def event_generator():
        last_sys_id, last_msg_id = 0, 0
        sys_logs = await db.get_recent_sys_logs(limit=1)
        msg_logs = await db.get_recent_msg_logs(limit=1)
        if sys_logs:
            last_sys_id = sys_logs[0][0]
        if msg_logs:
            last_msg_id = msg_logs[0][0]

        changed = asyncio.Event()
        review_key, review_count, last_result = None, 0, None
        run.listeners.add(changed)
        try:
            while not runtime.SHUTDOWN_EVENT.is_set():
                changed.clear()
                if await request.is_disconnected():
                    break
                status = run.snapshot()
                # 在途消息也会临时写入收据。仅空闲时统计，普通心跳和正常发送复用上次数字。
                if not status["is_syncing"] and status["mode"] not in {"PUBLIC", "DIALOG"}:
                    key = (db.get_mapping_owner_id(-1), state.review_revision)
                    result = status.get("result")
                    # 后续任务可能补齐旧记录，异常中止也可能留下未确认的收据。
                    finished = result is not None and result is not last_result
                    if key != review_key or (finished and (review_count or result["status"] != "completed")):
                        review_count = await recovery.review_count()
                        review_key = key
                    last_result = result
                status["review_count"] = review_count
                payload = {"status": status, "app_info": runtime.app_info_cache}
                new_sys = await db.get_sys_logs_after(last_sys_id)
                if new_sys:
                    last_sys_id = new_sys[-1][0]
                    payload["sys_logs"] = [
                        {"id": row[0], "time": row[1], "level": row[2], "msg": row[3]}
                        for row in new_sys
                    ]
                new_msg = await db.get_msg_logs_after(last_msg_id)
                if new_msg:
                    last_msg_id = new_msg[-1][0]
                    payload["msg_logs"] = [
                        {"id": row[0], "time": row[1], "action": row[2], "detail": row[3]}
                        for row in new_msg
                    ]

                payload["user_auth"] = await get_user_auth_status()
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if len(new_sys) < 50 and len(new_msg) < 50:
                    try:
                        await asyncio.wait_for(changed.wait(), 1)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            pass
        finally:
            run.listeners.discard(changed)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/api/logs/system")
async def get_system_logs():
    rows = await db.get_recent_sys_logs(limit=db.get_log_retention_limit("system_logs"))
    return [{"id": row[0], "time": row[1], "level": row[2], "msg": row[3]} for row in reversed(rows)]


@router.get("/api/logs/system/export")
async def export_system_logs():
    rows = await db.get_all_sys_logs()
    content = "\n".join(f"[{row[1]}] [{row[2]}] {row[3]}" for row in rows)
    filename = f"system-logs-{datetime.now().strftime('%Y-%m-%d-%H%M%S')}.txt"
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/api/logs/system")
async def clear_system_logs():
    await db.clear_sys_logs()
    return {"status": "success", "message": "系统日志已清理"}


@router.get("/api/logs/message")
async def get_message_logs():
    rows = await db.get_recent_msg_logs(limit=db.get_log_retention_limit("message_logs"))
    return [{"id": row[0], "time": row[1], "action": row[2], "detail": row[3]} for row in reversed(rows)]


@router.get("/api/logs/message/export")
async def export_message_logs():
    rows = await db.get_all_msg_logs()
    content = "\n".join(f"[{row[1]}] [{row[2]}] {row[3]}" for row in rows)
    filename = f"message-logs-{datetime.now().strftime('%Y-%m-%d-%H%M%S')}.txt"
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/api/logs/message")
async def clear_message_logs():
    await db.clear_msg_logs()
    return {"status": "success", "message": "消息日志已清理"}
