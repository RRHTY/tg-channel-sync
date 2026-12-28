"""历史任务提交与停止接口；提交占用和释放保持在同一控制流程中。"""
import asyncio
from functools import wraps
from typing import Annotated, Literal
from fastapi import BackgroundTasks
from fastapi import Form
import database as db
from services.forum_catalog import validate_topics
from services.topics import Topics, topic_scope, review_scope, message_topic
from services.dialogs import dialog_owner, dialog_session, resolve_dialog
from services.sync_validation import load_json_export
from services.sync_validation import validate_sync_request
from services.sync_services import format_channel_check_error
from services.sync_services import normalize_channel_username
from services.sync_services import resolve_chat_id
from sync_worker.runtime import sync_state
from sync_worker.runtime.control import run
from sync_worker.runtime.result import SyncResult
from fastapi import APIRouter
from web import runtime
from storage import recovery
from .recovery import RetrySelection, router as review_router

router = APIRouter()
router.include_router(review_router)


@router.post("/api/pause_sync")
async def pause_sync():
    if not sync_state["is_syncing"] or sync_state.get("starting") or sync_state["stop_requested"]:
        return {"status": "error", "message": "当前没有运行中的任务"}
    sync_state["pause_requested"] = True
    run.interrupt()
    return {"status": "success"}


@router.post("/api/resume_sync")
async def resume_sync():
    sync_state["pause_requested"] = False
    run.interrupt()
    return {"status": "success"}


@router.post("/api/stop_sync")
async def stop_sync():
    if sync_state["is_syncing"]:
        sync_state["stop_requested"] = True
        run.interrupt()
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


async def _run_reserved_sync(sync_func, *args, account=None, owner=0, topics=Topics(), **kwargs):
    try:
        if sync_state.get("stop_requested"):
            sync_state["result"] = SyncResult().snapshot(stopped=True)
            return
        sync_state["starting"] = False
        async with dialog_session(account, owner):
            with topic_scope(topics):
                await sync_func(*args, **kwargs)
    except asyncio.CancelledError:
        sync_state["result"] = SyncResult().snapshot(stopped=True)
        raise
    except Exception as exc:
        sync_state["result"] = SyncResult().snapshot(error=str(exc) or type(exc).__name__)
        raise
    finally:
        sync_state.update(is_syncing=False, starting=False, stop_requested=False)
        run.notify()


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
    source_type: Annotated[Literal["channel", "saved", "private"], Form()] = "channel",
    retry_selection: Annotated[str, Form()] = "",
    source_topic_id: Annotated[int, Form()] = 0,
    target_topic_id: Annotated[int, Form()] = 0,
):
    if mode == "json":
        source_type = "channel"
    if source_type == "saved":
        source_id = "me"
    json_media_group_window_seconds = getattr(json_media_group_window_seconds, "default", json_media_group_window_seconds)
    json_data = None
    try:
        retry = RetrySelection.model_validate_json(retry_selection) if retry_selection else None
    except ValueError:
        return {"status": "error", "message": "补发参数无效"}
    if retry:
        force_send = "0"
        start_id = end_id = 0
    try:
        topics = Topics(source_topic_id, target_topic_id)
        validate_sync_request(mode, sender, target_type, source_id, target_id, delay, start_id, end_id, json_media_group_window_seconds)
        if mode == "json":
            json_data = await asyncio.to_thread(load_json_export, json_path)
            if topics.source and not any(message_topic(m) == topics.source for m in json_data["messages"]):
                raise ValueError("导出文件没有匹配的话题标识，请使用 API 复制或下载重传")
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

    owner = 0
    account = getattr(loaded_bot_engine, "pyro_user_app", None)
    try:
        if source_type != "channel" or target_type == "private":
            owner = dialog_owner(account)
            sender = "user"
        resolved_source = None
        if mode in {"api", "clone"}:
            if source_type != "channel":
                resolved_source, _ = await resolve_dialog(account, source_type, source_id)
                source_id = str(resolved_source)
            else:
                resolved_source = await resolve_chat_id(loaded_bot_engine.aiogram_bot, source_id)
                if isinstance(resolved_source, int) and resolved_source >= -1:
                    raise ValueError("请在来源类型中选择私聊或收藏夹")
        if target_type == "private":
            resolved_target, _ = await resolve_dialog(account, target_type, target_id)
            target_id = str(resolved_target)
        elif is_saved_target:
            resolved_target = owner or None
        else:
            resolved_target = await resolve_chat_id(loaded_bot_engine.aiogram_bot, target_id)
            if isinstance(resolved_target, int) and resolved_target >= -1:
                raise ValueError("请在接收类型中选择私聊或收藏夹")
        if retry:
            if mode == "json":
                from sync_worker.json_import.process import resolve_json_source
                retry._json_source = await resolve_json_source(json_data, json_source_username)
                resolved_source = retry._json_source[0]
            actual_owner = db.get_mapping_owner_id(-1) if is_saved_target else owner
            if (retry.owner != actual_owner or retry.target != (-1 if is_saved_target else resolved_target)
                    or (resolved_source is not None and retry.source != resolved_source)):
                return {"status": "error", "message": "补发来源、接收方或账号不匹配，请检查历史同步参数"}
            if retry.scope != review_scope(retry.source, retry.target, actual_owner, topics):
                return {"status": "error", "message": "补发话题与原记录不一致，请核对来源和接收话题"}
        same_chat = mode != "json" and resolved_source is not None and resolved_source == resolved_target
        topics.validate(source_type, target_type, same_chat)
        titles = await validate_topics(
            loaded_bot_engine, topics, resolved_source, resolved_target, json_source=mode == "json",
            bot_only=mode == "json" and sender == "bot",
        )
        # 话题编号只在当前群内有意义，运行时绑定已经核对的群 ID，避免用户名二次解析到别处。
        if topics.source and mode != "json":
            source_id = str(resolved_source)
        if topics.target:
            target_id = str(resolved_target)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    except Exception as exc:
        message = format_channel_check_error(exc)
        await db.add_sys_log("WARNING", f"启动任务失败: {message}")
        return {"status": "error", "message": message}

    json_media_group_window_seconds = getattr(
        json_media_group_window_seconds,
        "default",
        json_media_group_window_seconds,
    )

    if retry:
        try:
            wanted = await recovery.retry_ids(retry.scope, retry.ids)
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}
        if mode == "json" and sum(m.get("id") in wanted for m in json_data["messages"]) != len(wanted):
            return {"status": "error", "message": "导出文件未包含所选消息，请检查文件"}

    sync_func = await runtime._ensure_process_master_sync_loaded()
    # 只保留运行所需的表单字段，供新打开的页面和补发使用。
    params = dict(
        mode=mode, sender=sender, delay=delay, source_type=source_type, target_type=target_type,
        source_id="" if source_type == "saved" or mode == "json" else str(source_id),
        target_id="" if is_saved_target else str(target_id), start_id=start_id or "", end_id=end_id or "",
        json_path=json_path if mode == "json" else "", json_source_username=json_source_username if mode == "json" else "",
        json_media_group_window_seconds=json_media_group_window_seconds, force_send="0",
        hash_perturb="1" if hash_perturb == "1" and not owner else "0",
        clone_fallback_to_user="1" if clone_fallback_to_user == "1" else "0",
    )
    params.update(topics.fields, **titles)
    sync_state.update(params=params, result=None, retry_count=len(retry.ids) if retry else 0)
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
        hash_perturb == "1" and not owner,
        clone_fallback_to_user == "1",
        target_type,
        account=account, owner=owner, topics=topics,
        **({"retry": retry} if retry else {}),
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
