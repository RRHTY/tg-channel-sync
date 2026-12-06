"""历史任务提交与停止接口；提交占用和释放保持在同一控制流程中。"""
import asyncio
from functools import wraps
from fastapi import BackgroundTasks
from fastapi import Form
import database as db
from services.sync_validation import load_json_export
from services.sync_validation import validate_sync_request
from services.sync_services import format_channel_check_error
from services.sync_services import normalize_channel_username
from services.sync_services import resolve_chat_id
from sync_worker.runtime import sync_state
from sync_worker.runtime.result import SyncResult
from fastapi import APIRouter
from web import runtime

router = APIRouter()


@router.post("/api/stop_sync")
async def stop_sync():
    if sync_state["is_syncing"]:
        sync_state["stop_requested"] = True
        return {"status": "success", "message": "已下发中断指令"}
    return {"status": "error", "message": "当前没有运行中的任务"}


def _reserve_history_start(func):
    @wraps(func)
    async def guarded(*args, **kwargs):
        # No await between checking and claiming: atomic on the server's event loop.
        if sync_state["is_syncing"]:
            return {"status": "error", "message": "任务正在启动或运行中"}
        sync_state.update(is_syncing=True, starting=True, stop_requested=False)
        accepted = False
        try:
            response = await func(*args, **kwargs)
            accepted = response.get("status") == "success"
            return response
        finally:
            if not accepted:
                sync_state.update(is_syncing=False, starting=False, stop_requested=False)
    return guarded


async def _run_reserved_sync(sync_func, *args, **kwargs):
    try:
        if sync_state.get("stop_requested"):
            sync_state["result"] = SyncResult().snapshot(stopped=True)
            return
        sync_state["starting"] = False
        await sync_func(*args, **kwargs)
    except asyncio.CancelledError:
        sync_state["result"] = SyncResult().snapshot(stopped=True)
        raise
    except Exception as exc:
        sync_state["result"] = SyncResult().snapshot(error=str(exc) or type(exc).__name__)
        raise
    finally:
        sync_state.update(is_syncing=False, starting=False, stop_requested=False)


@router.post("/api/start_sync")
@_reserve_history_start
async def start_sync(
    background_tasks: BackgroundTasks,
    mode: str = Form(...),
    sender: str = Form("bot"),
    source_id: str = Form(""),
    target_id: str = Form(""),
    delay: float = Form(5),
    start_id: int = Form(0),
    end_id: int = Form(0),
    json_path: str = Form(""),
    json_source_username: str = Form(""),
    json_media_group_window_seconds: int = Form(3),
    force_send: str = Form("0"),
    hash_perturb: str = Form("0"),
    clone_fallback_to_user: str = Form("1"),
    target_type: str = Form("channel"),
):
    json_media_group_window_seconds = getattr(json_media_group_window_seconds, "default", json_media_group_window_seconds)
    json_data = None
    try:
        validate_sync_request(mode, sender, target_type, source_id, target_id, delay, start_id, end_id, json_media_group_window_seconds)
        if mode == "json":
            json_data = await asyncio.to_thread(load_json_export, json_path)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    loaded_bot_engine = runtime._get_loaded_or_patched_bot_engine()
    if loaded_bot_engine is None:
        if runtime._bot_is_initializing():
            return {"status": "error", "message": "Bot 初始化中，请稍后重试"}
        loaded_bot_engine = await runtime._ensure_bot_engine_loaded()
    if loaded_bot_engine.aiogram_bot is None:
        if runtime._bot_is_initializing():
            return {"status": "error", "message": "Bot 初始化中，请稍后重试"}
        return {"status": "error", "message": "请先在设置中配置并重启 BOT"}
    is_saved_target = str(target_type or "").strip() == "saved"
    if is_saved_target:
        # 收藏夹目标：Bot 无法发送到 Saved Messages，恒定由辅助账号(user)发送。
        user_app = getattr(loaded_bot_engine, "pyro_user_app", None)
        if user_app is None or not getattr(user_app, "is_initialized", False):
            return {"status": "error", "message": "收藏夹目标需要先完成辅助账号登录"}
        sender = "user"
    user_ready = bool(getattr(getattr(loaded_bot_engine, "pyro_user_app", None), "is_initialized", False))
    if mode in ["api", "clone"] and not user_ready:
        return {"status": "error", "message": "请先完成辅助账号登录"}
    if mode == "json" and sender == "user" and not user_ready:
        return {"status": "error", "message": "JSON 导入使用辅助账号发送前，请先完成辅助账号登录"}

    try:
        resolved_source = None
        if mode in {"api", "clone"}:
            resolved_source = await resolve_chat_id(loaded_bot_engine.aiogram_bot, source_id)
        if not is_saved_target:
            resolved_target = await resolve_chat_id(loaded_bot_engine.aiogram_bot, target_id)
            if resolved_source is not None and resolved_source == resolved_target:
                return {"status": "error", "message": "源频道与目标频道不能相同"}
    except Exception as exc:
        message = format_channel_check_error(exc)
        await db.add_sys_log("WARNING", f"启动任务失败: {message}")
        return {"status": "error", "message": message}

    json_media_group_window_seconds = getattr(
        json_media_group_window_seconds,
        "default",
        json_media_group_window_seconds,
    )

    sync_func = await runtime._ensure_process_master_sync_loaded()
    background_tasks.add_task(
        _run_reserved_sync,
        sync_func,
        mode,
        sender,
        source_id,
        target_id,
        delay,
        start_id,
        end_id,
        json_path,
        force_send == "1",
        json_source_username,
        max(1, int(json_media_group_window_seconds or 3)),
        hash_perturb == "1",
        clone_fallback_to_user == "1",
        target_type,
        **({"json_data": json_data} if mode == "json" else {}),
    )

    target_label = "收藏夹" if is_saved_target else target_id
    if mode == "json":
        normalized_source_username = normalize_channel_username(json_source_username)
        await db.add_sys_log(
            "INFO",
            f"启动 JSON 任务 -> {target_label} | 发送身份:{'辅助账号' if sender == 'user' else '机器人'}"
            + (f" | 源频道用户名:@{normalized_source_username}" if normalized_source_username else ""),
        )
    else:
        await db.add_sys_log("INFO", f"启动 {mode.upper()} 任务: {source_id} -> {target_label}")
    return {"status": "success", "message": f"启动 {mode.upper()} 任务成功"}
