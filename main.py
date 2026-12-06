import asyncio
import importlib
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()

import json
import shutil
import signal
import sys
from datetime import datetime
from contextlib import asynccontextmanager
from types import SimpleNamespace
from functools import wraps
from typing import Literal
from pydantic import BaseModel, Field

import uvicorn
from fastapi import BackgroundTasks, FastAPI, Form, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import database as db
from app_config import get_config, get_setup_status, save_config
from app_paths import ensure_runtime_dirs, static_dir, temp_dir
from server_runtime import launch_browser_when_ready, resolve_server_config, reuse_existing_instance_or_exit, should_auto_open_browser
from services.channel_mapping_sources import resolve_mapping_source
from services.logging_config import configure_terminal_logging
from services.sync_validation import load_json_export, validate_sync_request
from services.filter_rules import preview_filter_rule, preview_filter_chain
from services.sync_services import (
    SAVED_MESSAGES_TARGET_ID,
    format_channel_check_error,
    is_saved_messages_target,
    is_temporary_network_error,
    normalize_channel_username,
    resolve_chat_id,
)
from services.version_service import GITHUB_REPO, get_local_version, get_remote_version_info, is_version_at_least
from sync_worker.runtime import sync_state
from sync_worker.runtime.result import SyncResult

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

STATUS_NOT_CONFIGURED = "未配置"
STATUS_INITIALIZING = "初始化中"
STATUS_CONNECTED = "已连接"
STATUS_LOGGED_IN = "已登录"
STATUS_LOGIN_REQUIRED = "需要登录"
STATUS_TIMEOUT = "连接超时"
STATUS_START_FAILED = "启动失败"

app_info_cache = {
    "bot": {"name": "", "username": "", "status": STATUS_NOT_CONFIGURED},
    "user": {"name": "", "status": STATUS_NOT_CONFIGURED},
}
bot_engine = SimpleNamespace(aiogram_bot=None, pyro_user_app=None)
bot_engine_module = None
bot_engine_load_task = None
process_master_sync = None
polling_task = None
public_channel_polling_task = None
startup_task = None
TEMP_DIR = str(temp_dir())
_cleanup_done = False
SHUTDOWN_EVENT = asyncio.Event()
SERVER = None
RESTART_REQUESTED = False
STOP_REQUESTED = False


def refresh_app_info(bot_info=None, user_info=None):
    if bot_info:
        app_info_cache["bot"].update(bot_info)
    if user_info:
        app_info_cache["user"].update(user_info)


def _bot_is_initializing() -> bool:
    return app_info_cache.get("bot", {}).get("status") == STATUS_INITIALIZING


async def _ensure_bot_engine_loaded():
    global bot_engine, bot_engine_module, bot_engine_load_task
    if bot_engine_module is not None:
        return bot_engine_module
    if bot_engine_load_task is None or bot_engine_load_task.cancelled():
        bot_engine_load_task = asyncio.create_task(asyncio.to_thread(importlib.import_module, "bot_engine"))
    bot_engine_module = await asyncio.shield(bot_engine_load_task)
    bot_engine = bot_engine_module
    return bot_engine_module


def _get_loaded_bot_engine():
    return bot_engine_module


def _get_loaded_or_patched_bot_engine():
    if bot_engine_module is not None:
        return bot_engine_module
    if getattr(bot_engine, "aiogram_bot", None) is not None or getattr(bot_engine, "pyro_user_app", None) is not None:
        return bot_engine
    return None


async def _ensure_process_master_sync_loaded():
    global process_master_sync
    if process_master_sync is None:
        module = await asyncio.to_thread(importlib.import_module, "sync_worker.clone.process")
        process_master_sync = module.process_master_sync
    return process_master_sync


def _user_auth_status_before_engine_loaded():
    status = app_info_cache.get("user", {}).get("status") or STATUS_NOT_CONFIGURED
    return {
        "status": "initializing" if status == STATUS_INITIALIZING else status,
        "awaiting_code": False,
        "awaiting_password": False,
        "phone_number": "",
        "password_hint": "",
        "send_code_cooldown": 0,
        "user": None,
    }


def _ensure_public_channel_polling(loaded_bot_engine) -> None:
    global public_channel_polling_task
    if public_channel_polling_task is None or public_channel_polling_task.done():
        public_channel_polling_task = asyncio.create_task(
            loaded_bot_engine.poll_public_user_channel_mappings(),
            name="public-channel-mapping-poller",
        )


async def _force_cleanup():
    global polling_task, public_channel_polling_task, startup_task
    SHUTDOWN_EVENT.set()
    sync_state["stop_requested"] = True

    if startup_task:
        try:
            if not startup_task.done():
                startup_task.cancel()
            await asyncio.wait_for(startup_task, timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError, RuntimeError):
            pass
        except Exception:
            pass
        startup_task = None

    loaded_bot_engine = _get_loaded_bot_engine()

    if polling_task:
        try:
            if not polling_task.done():
                if loaded_bot_engine is not None:
                    try:
                        await asyncio.wait_for(loaded_bot_engine.dp.stop_polling(), timeout=5)
                    except RuntimeError:
                        pass
                else:
                    polling_task.cancel()
            await asyncio.wait_for(polling_task, timeout=5)
        except asyncio.TimeoutError:
            polling_task.cancel()
            try:
                await polling_task
            except (asyncio.CancelledError, Exception):
                pass
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
        polling_task = None

    if public_channel_polling_task:
        public_channel_polling_task.cancel()
        try:
            await asyncio.wait_for(public_channel_polling_task, timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception:
            pass
        public_channel_polling_task = None

    if loaded_bot_engine is not None:
        await loaded_bot_engine.close_user_client()
        await loaded_bot_engine.close_bot_client()
    await db.close_db()


def _request_server_exit():
    global SERVER
    SHUTDOWN_EVENT.set()
    if SERVER is not None:
        if SERVER.should_exit:
            SERVER.force_exit = True
        else:
            SERVER.should_exit = True


def _reset_startup_app_info() -> None:
    config = get_config()
    telegram = config["telegram"]
    refresh_app_info(
        {
            "name": "",
            "username": "",
            "status": STATUS_NOT_CONFIGURED if not telegram.get("bot_token") else STATUS_INITIALIZING,
        },
        {
            "name": "",
            "status": STATUS_NOT_CONFIGURED
            if not (telegram.get("api_id") and telegram.get("api_hash"))
            else STATUS_INITIALIZING,
        },
    )


async def _get_bot_me_with_retry(bot):
    from aiogram.exceptions import TelegramNetworkError
    from aiohttp_socks import ProxyConnectionError, ProxyTimeoutError

    for attempt in range(3):
        if SHUTDOWN_EVENT.is_set():
            raise asyncio.CancelledError
        try:
            return await bot.get_me(request_timeout=10)
        except Exception as exc:
            temporary = isinstance(exc, (
                TelegramNetworkError, asyncio.TimeoutError, ProxyConnectionError, ProxyTimeoutError,
            )) or (
                isinstance(exc, OSError) and is_temporary_network_error(exc)
            )
            if not temporary or attempt == 2:
                raise
            wait_seconds = 2 * (attempt + 1)
            await db.add_sys_log(
                "WARNING",
                f"Bot 连接暂时失败，{wait_seconds} 秒后自动重试 ({attempt + 1}/2): {exc}",
            )
            await asyncio.sleep(wait_seconds)


async def _initialize_clients_in_background() -> None:
    global polling_task, public_channel_polling_task
    if SHUTDOWN_EVENT.is_set():
        return
    loaded_bot_engine = await _ensure_bot_engine_loaded()
    from aiogram.exceptions import TelegramUnauthorizedError
    from aiogram.utils.token import TokenValidationError

    try:
        bot = loaded_bot_engine.init_bot_client()
        if bot and not SHUTDOWN_EVENT.is_set():
            try:
                me = await _get_bot_me_with_retry(bot)
            except (TelegramUnauthorizedError, TokenValidationError):
                raise
            except Exception as exc:
                if loaded_bot_engine.has_local_bot_api_server() and loaded_bot_engine.is_using_local_bot_api():
                    await db.add_sys_log("WARNING", f"BOT_API_BASE_URL 不可用，已回退官方 Bot API: {exc}")
                    await loaded_bot_engine.close_bot_client()
                    bot = loaded_bot_engine.init_bot_client(use_local_api=False)
                    me = await _get_bot_me_with_retry(bot)
                else:
                    raise
            refresh_app_info({"name": me.first_name, "username": me.username, "status": STATUS_CONNECTED})
            polling_task = asyncio.create_task(
                loaded_bot_engine.dp.start_polling(
                    bot,
                    handle_signals=False,
                    close_bot_session=False,
                )
            )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        refresh_app_info({"status": STATUS_START_FAILED})
        await db.add_sys_log("ERROR", f"Bot 启动失败: {exc}")

    if SHUTDOWN_EVENT.is_set():
        return

    if loaded_bot_engine.has_user_api_credentials():
        try:
            user_me = await asyncio.wait_for(loaded_bot_engine.start_user_client_if_authorized(), timeout=30)
            if user_me:
                refresh_app_info(user_info={"name": user_me.first_name, "status": STATUS_LOGGED_IN})
                _ensure_public_channel_polling(loaded_bot_engine)
            else:
                refresh_app_info(user_info={"name": "", "status": STATUS_LOGIN_REQUIRED})
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            refresh_app_info(user_info={"status": STATUS_TIMEOUT})
            await db.add_sys_log("WARNING", "辅助账号连接超时，API 模式暂不可用")
        except Exception as exc:
            refresh_app_info(user_info={"status": STATUS_START_FAILED})
            await db.add_sys_log("WARNING", f"辅助账号启动失败: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global startup_task, _cleanup_done

    def _sigint_handler(signum, frame):
        print("\n[INFO] 收到关闭信号，正在退出...")
        _request_server_exit()

    signal.signal(signal.SIGINT, _sigint_handler)

    ensure_runtime_dirs()
    await db.init_db()
    if temp_dir().exists():
        shutil.rmtree(temp_dir(), ignore_errors=True)
    temp_dir().mkdir(parents=True, exist_ok=True)

    _reset_startup_app_info()
    startup_task = asyncio.create_task(_initialize_clients_in_background())

    yield

    print("\n[INFO] 收到关闭信号，正在安全释放系统资源...")
    SHUTDOWN_EVENT.set()
    try:
        if not _cleanup_done:
            _cleanup_done = True
            await _force_cleanup()
    except (asyncio.CancelledError, RuntimeError):
        pass


app = FastAPI(title="TG Channel Sync", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(static_dir())), name="static")


@app.get("/")
async def serve_index():
    return FileResponse(str(static_dir() / "index.html"))


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/api/setup/status")
async def get_setup_state():
    return get_setup_status(get_config())


@app.get("/api/config")
async def get_runtime_config():
    return get_config()


@app.post("/api/config")
async def update_runtime_config(request: Request):
    payload = await request.json()
    config = save_config(payload)
    configure_terminal_logging()
    return {"status": "success", "message": "配置已保存", "config": config}


@app.get("/api/app_info")
async def get_app_info():
    return app_info_cache


@app.get("/api/version")
async def get_version_info():
    current_version = get_local_version()
    try:
        remote = await asyncio.to_thread(get_remote_version_info)
        latest_version = remote.get("latest_version", "")
        return {
            "status": "success",
            "repo": GITHUB_REPO,
            "current_version": current_version,
            "latest_version": latest_version,
            "source": remote.get("source", ""),
            "url": remote.get("url", f"https://github.com/{GITHUB_REPO}"),
            "up_to_date": is_version_at_least(current_version, latest_version),
        }
    except Exception as exc:
        return {
            "status": "error",
            "repo": GITHUB_REPO,
            "current_version": current_version,
            "latest_version": "",
            "source": "",
            "url": f"https://github.com/{GITHUB_REPO}",
            "up_to_date": False,
            "message": str(exc),
        }


@app.get("/api/user_auth/status")
async def get_user_auth_status():
    loaded_bot_engine = _get_loaded_bot_engine()
    if loaded_bot_engine is None:
        return _user_auth_status_before_engine_loaded()
    auth = loaded_bot_engine.get_user_auth_status()
    if auth["status"] == "idle" and app_info_cache.get("user", {}).get("status") == STATUS_INITIALIZING:
        return {**auth, "status": "initializing"}
    return auth


@app.post("/api/user_auth/send_code")
async def send_user_auth_code(request: Request):
    try:
        loaded_bot_engine = await _ensure_bot_engine_loaded()
        payload = await request.json()
        result = await loaded_bot_engine.begin_user_auth(payload.get("phone_number", ""))
        if result["status"] == "authorized":
            user = result["user"]
            refresh_app_info(user_info={"name": user["name"], "status": STATUS_LOGGED_IN})
            _ensure_public_channel_polling(loaded_bot_engine)
        else:
            refresh_app_info(user_info={"name": "", "status": "等待验证码"})
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@app.post("/api/user_auth/sign_in")
async def sign_in_user_auth(request: Request):
    try:
        loaded_bot_engine = await _ensure_bot_engine_loaded()
        payload = await request.json()
        result = await loaded_bot_engine.complete_user_auth(payload.get("phone_code", ""))
        if result["status"] == "authorized":
            user = result["user"]
            refresh_app_info(user_info={"name": user["name"], "status": STATUS_LOGGED_IN})
            _ensure_public_channel_polling(loaded_bot_engine)
        elif result["status"] == "password_required":
            refresh_app_info(user_info={"name": "", "status": "等待两步验证"})
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@app.post("/api/user_auth/check_password")
async def check_user_auth_password(request: Request):
    try:
        loaded_bot_engine = await _ensure_bot_engine_loaded()
        payload = await request.json()
        result = await loaded_bot_engine.complete_user_password(payload.get("password", ""))
        user = result["user"]
        refresh_app_info(user_info={"name": user["name"], "status": STATUS_LOGGED_IN})
        _ensure_public_channel_polling(loaded_bot_engine)
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@app.post("/api/user_auth/cancel")
async def cancel_user_auth():
    try:
        loaded_bot_engine = await _ensure_bot_engine_loaded()
        result = await loaded_bot_engine.cancel_user_auth()
        refresh_app_info(
            user_info={
                "name": "",
                "status": STATUS_LOGIN_REQUIRED if loaded_bot_engine.has_user_api_credentials() else STATUS_NOT_CONFIGURED,
            }
        )
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@app.post("/api/user_auth/switch_account")
async def switch_user_account():
    try:
        loaded_bot_engine = await _ensure_bot_engine_loaded()
        result = await loaded_bot_engine.switch_user_account()
        refresh_app_info(
            user_info={
                "name": "",
                "status": STATUS_LOGIN_REQUIRED if loaded_bot_engine.has_user_api_credentials() else STATUS_NOT_CONFIGURED,
            }
        )
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@app.get("/api/stream")
async def sse_stream(request: Request):
    async def event_generator():
        last_sys_id, last_msg_id = 0, 0
        sys_logs = await db.get_recent_sys_logs(limit=1)
        msg_logs = await db.get_recent_msg_logs(limit=1)
        if sys_logs:
            last_sys_id = sys_logs[0][0]
        if msg_logs:
            last_msg_id = msg_logs[0][0]

        try:
            while not SHUTDOWN_EVENT.is_set():
                if await request.is_disconnected():
                    break
                payload = {"status": sync_state, "app_info": app_info_cache}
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
                await asyncio.sleep(0 if len(new_sys) == 50 or len(new_msg) == 50 else 1)
        except asyncio.CancelledError:
            pass

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/logs/system")
async def get_system_logs():
    rows = await db.get_recent_sys_logs(limit=db.get_log_retention_limit("system_logs"))
    return [{"id": row[0], "time": row[1], "level": row[2], "msg": row[3]} for row in reversed(rows)]


@app.get("/api/logs/system/export")
async def export_system_logs():
    rows = await db.get_all_sys_logs()
    content = "\n".join(f"[{row[1]}] [{row[2]}] {row[3]}" for row in rows)
    filename = f"system-logs-{datetime.now().strftime('%Y-%m-%d-%H%M%S')}.txt"
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.delete("/api/logs/system")
async def clear_system_logs():
    await db.clear_sys_logs()
    return {"status": "success", "message": "系统日志已清理"}


@app.get("/api/logs/message")
async def get_message_logs():
    rows = await db.get_recent_msg_logs(limit=db.get_log_retention_limit("message_logs"))
    return [{"id": row[0], "time": row[1], "action": row[2], "detail": row[3]} for row in reversed(rows)]


@app.get("/api/logs/message/export")
async def export_message_logs():
    rows = await db.get_all_msg_logs()
    content = "\n".join(f"[{row[1]}] [{row[2]}] {row[3]}" for row in rows)
    filename = f"message-logs-{datetime.now().strftime('%Y-%m-%d-%H%M%S')}.txt"
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.delete("/api/logs/message")
async def clear_message_logs():
    await db.clear_msg_logs()
    return {"status": "success", "message": "消息日志已清理"}


@app.post("/api/server/stop")
async def stop_server():
    async def shutdown():
        global STOP_REQUESTED, RESTART_REQUESTED
        if STOP_REQUESTED or RESTART_REQUESTED or SHUTDOWN_EVENT.is_set():
            return
        STOP_REQUESTED = True
        RESTART_REQUESTED = False
        await db.add_sys_log("WARNING", "收到关闭服务请求，正在停止服务...")
        print("[INFO] 正在关闭服务进程...")
        _request_server_exit()

    asyncio.create_task(shutdown())
    return {"status": "success", "message": "服务端正在关闭，请稍候关闭此页面..."}


@app.post("/api/server/restart")
async def restart_server():
    async def restart():
        global RESTART_REQUESTED, STOP_REQUESTED
        if RESTART_REQUESTED or STOP_REQUESTED or SHUTDOWN_EVENT.is_set():
            return
        RESTART_REQUESTED = True
        STOP_REQUESTED = False
        await db.add_sys_log("WARNING", "收到重启服务请求，正在准备重启...")
        print("[INFO] 正在当前终端原地重启服务...")
        _request_server_exit()

    asyncio.create_task(restart())
    return {"status": "success", "message": "服务端正在重载配置并重启..."}


@app.get("/api/mappings")
async def get_mappings():
    mappings = [
        {
            "source_id": row[0],
            "target_id": row[1],
            "realtime_sender": row[2] or "bot",
            "realtime_fallback_to_user": bool(row[3]),
            "realtime_hash_perturb": bool(row[4]),
            "source_mode": row[5] or "bot",
            "source_ref": row[6] or "",
            "last_polled_message_id": int(row[7] or 0),
            "target_type": row[8] or "channel",
            "enabled": bool(row[9]),
            "source_title": row[10] or row[6] or str(row[0]),
            "target_title": row[11] or ("收藏夹" if row[8] == "saved" else str(row[1])),
        }
        for row in await db.get_all_channel_mappings()
    ]
    grouped = {}
    for item in mappings:
        target_id = item["target_id"]
        grouped.setdefault(target_id, []).append(item)
    grouped_mappings = [
        {"target_id": target_id, "sources": sorted(sources, key=lambda item: item["source_id"])}
        for target_id, sources in sorted(grouped.items(), key=lambda pair: pair[0])
    ]
    return {"mappings": mappings, "grouped_mappings": grouped_mappings}


@app.post("/api/mappings")
async def add_mapping(
    source_id: str = Form(...),
    target_id: str = Form(...),
    realtime_sender: str = Form("bot"),
    realtime_fallback_to_user: str = Form("1"),
    realtime_hash_perturb: str = Form("0"),
    target_type: str = Form("channel"),
):
    try:
        loaded_bot_engine = _get_loaded_or_patched_bot_engine()
        if loaded_bot_engine is None:
            if _bot_is_initializing():
                return {"status": "error", "message": "Bot 初始化中，请稍后重试"}
            loaded_bot_engine = await _ensure_bot_engine_loaded()
        if loaded_bot_engine.aiogram_bot is None and _bot_is_initializing():
            return {"status": "error", "message": "Bot 初始化中，请稍后重试"}
        is_saved_target = str(target_type or "").strip() == "saved"
        allow_public_user_fallback = realtime_fallback_to_user == "1"
        src, source_mode, source_ref = await resolve_mapping_source(
            loaded_bot_engine,
            source_id,
            allow_public_user_fallback=allow_public_user_fallback,
        )
        if is_saved_target:
            # 收藏夹目标：Bot 无法发送到 Saved Messages，恒定由辅助账号(user)发送。
            # target_id 存 sentinel 占位值（账号无关、跨重登录稳定），发送时再即时解析当前 own id。
            user_app = getattr(loaded_bot_engine, "pyro_user_app", None)
            if user_app is None or not getattr(user_app, "is_initialized", False):
                message = "收藏夹目标需要先完成辅助账号登录"
                await db.add_sys_log("WARNING", f"添加频道映射失败: {message} ({src} -> 收藏夹)")
                return {"status": "error", "message": message}
            tgt = SAVED_MESSAGES_TARGET_ID
            mapping_sender = "user"
        else:
            tgt = await resolve_chat_id(loaded_bot_engine.aiogram_bot, target_id)
            mapping_sender = "user" if source_mode == "public_user" else realtime_sender
        if src == tgt:
            message = "源频道和目标频道不能相同"
            await db.add_sys_log("WARNING", f"添加频道映射失败: {message} ({src} -> {tgt})")
            return {"status": "error", "message": message}
        if await db.has_channel_mapping(src, tgt):
            message = "该频道映射已存在，请先删除后重新添加"
            await db.add_sys_log("WARNING", f"添加频道映射失败: {message} ({src} -> {tgt})")
            return {"status": "error", "message": message}
        if await db.would_create_channel_mapping_cycle(src, tgt):
            message = "该映射会形成循环同步，已拒绝保存"
            await db.add_sys_log("WARNING", f"添加频道映射失败: {message} ({src} -> {tgt})")
            return {"status": "error", "message": message}
        last_polled_message_id = 0
        if source_mode == "public_user":
            last_polled_message_id = await loaded_bot_engine.get_public_channel_last_message_id(source_ref)
        await db.add_channel_mapping(
            src,
            tgt,
            realtime_sender=mapping_sender,
            realtime_fallback_to_user=realtime_fallback_to_user == "1",
            realtime_hash_perturb=realtime_hash_perturb == "1",
            source_mode=source_mode,
            source_ref=source_ref,
            last_polled_message_id=last_polled_message_id,
            target_type="saved" if is_saved_target else "channel",
        )
        async def title_for(client, chat_id):
            try:
                chat = await asyncio.wait_for(client.get_chat(chat_id), 3)
                return str(getattr(chat, "title", None) or getattr(chat, "first_name", None) or "")
            except Exception:
                return ""
        source_title, target_title = await asyncio.gather(
            title_for(loaded_bot_engine.pyro_user_app if source_mode == "public_user" else loaded_bot_engine.aiogram_bot, src),
            title_for(loaded_bot_engine.aiogram_bot, tgt) if not is_saved_target else asyncio.sleep(0, result="收藏夹"),
        )
        await db.update_channel_mapping(src, tgt, source_title=source_title, target_title=target_title)
        if source_mode == "public_user":
            _ensure_public_channel_polling(loaded_bot_engine)
        mode_label = f"public:@{source_ref}" if source_mode == "public_user" else str(src)
        target_label = "收藏夹" if is_saved_target else str(tgt)
        await db.add_sys_log("INFO", f"添加频道映射: {mode_label} -> {target_label}")
        return {"status": "success", "message": "映射规则添加成功"}
    except Exception as exc:
        message = format_channel_check_error(exc)
        await db.add_sys_log("WARNING", f"添加频道映射失败: {message}")
        return {"status": "error", "message": message}


@app.delete("/api/mappings/{source_id}")
async def delete_mapping(source_id: int, target_id: int | None = None):
    await db.delete_channel_mapping(source_id, target_id=target_id)
    return {"status": "success", "message": "规则已删除"}


class MappingUpdate(BaseModel):
    model_config = {"extra": "forbid"}
    enabled: bool | None = None
    realtime_sender: Literal["bot", "user"] | None = None
    realtime_fallback_to_user: bool | None = None
    realtime_hash_perturb: bool | None = None
    source_title: str | None = Field(None, max_length=100)
    target_title: str | None = Field(None, max_length=100)


@app.patch("/api/mappings/{source_id}/{target_id}")
async def update_mapping(source_id: int, target_id: int, payload: MappingUpdate):
    row = next((r for r in await db.get_all_channel_mappings() if r[0] == source_id and r[1] == target_id), None)
    if row is None:
        return {"status": "error", "message": "映射不存在，请刷新列表"}
    changes = payload.model_dump(exclude_none=True)
    if row[5] == "public_user" or row[8] == "saved":
        changes["realtime_sender"] = "user"
    await db.update_channel_mapping(source_id, target_id, **changes)
    return {"status": "success", "message": "映射已更新"}


@app.get("/api/filter_rules")
async def get_filter_rules():
    return [
        {
            "id": row[0],
            "rule_type": row[1],
            "pattern": row[2],
            "replacement": row[3],
            "is_case_sensitive": row[4],
            "enabled": bool(row[5]),
            "position": row[6],
        }
        for row in await db.get_all_filter_rules()
    ]


@app.post("/api/filter_rules")
async def add_filter_rule(
    rule_type: str = Form(...),
    pattern: str = Form(...),
    replacement: str = Form(""),
    is_case_sensitive: int = Form(0),
):
    try:
        await db.add_filter_rule(rule_type, pattern, replacement, is_case_sensitive)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    await db.add_sys_log("INFO", f"添加过滤规则 [{rule_type}]: {pattern}")
    return {"status": "success", "message": "过滤规则添加成功"}


class FilterPreview(BaseModel):
    rule_type: str = Field(max_length=20)
    pattern: str = Field(max_length=1000)
    replacement: str = Field(default="", max_length=1000)
    is_case_sensitive: int = 0
    text: str = Field(default="", max_length=4000)
    file_name: str = Field(default="", max_length=255)


class FilterRuleUpdate(BaseModel):
    rule_type: str | None = None
    pattern: str | None = None
    replacement: str | None = None
    is_case_sensitive: int | None = None
    enabled: bool | None = None


@app.patch('/api/filter_rules/{rule_id}')
async def update_filter_rule(rule_id: int, payload: FilterRuleUpdate):
    try:
        await db.update_filter_rule(rule_id, **payload.model_dump(exclude_none=True))
    except ValueError as exc:
        return {'status': 'error', 'message': str(exc)}
    return {'status': 'success', 'message': '过滤规则已更新'}


class FilterRuleMove(BaseModel):
    direction: Literal['up', 'down']


@app.post('/api/filter_rules/{rule_id}/move')
async def move_filter_rule(rule_id: int, payload: FilterRuleMove):
    try:
        await db.move_filter_rule(rule_id, payload.direction)
    except ValueError as exc:
        return {'status': 'error', 'message': str(exc)}
    return {'status': 'success'}


class FilterChainPreview(BaseModel):
    text: str = Field(default='', max_length=4000)
    file_name: str = Field(default='', max_length=255)


@app.post('/api/filter_rules/preview_chain')
async def preview_filter_chain_route(payload: FilterChainPreview):
    try:
        rules = await db.get_all_filter_rules()
        return await asyncio.to_thread(preview_filter_chain, rules, payload.text, payload.file_name)
    except ValueError as exc:
        return {'status': 'error', 'message': str(exc)}


@app.post("/api/filter_rules/preview")
async def preview_filter(payload: FilterPreview):
    try:
        result = await asyncio.to_thread(preview_filter_rule, payload.rule_type, payload.pattern, payload.replacement, payload.is_case_sensitive, payload.text, payload.file_name)
        return {"status": "success", **result}
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}


@app.delete("/api/filter_rules/{rule_id}")
async def delete_filter_rule(rule_id: int):
    await db.delete_filter_rule(rule_id)
    return {"status": "success", "message": "规则已删除"}


@app.get("/api/global_settings")
async def get_global_settings():
    return await db.get_all_settings()


@app.post("/api/global_settings")
async def update_global_settings(
    sync_text: str = Form("1"),
    sync_photo: str = Form("1"),
    sync_video: str = Form("1"),
    sync_document: str = Form("1"),
    sync_sticker: str = Form("1"),
    sync_gif: str = Form("1"),
    sync_audio: str = Form("1"),
    sync_voice: str = Form("1"),
):
    await db.update_settings(
        {
            "sync_text": sync_text,
            "sync_photo": sync_photo,
            "sync_video": sync_video,
            "sync_document": sync_document,
            "sync_sticker": sync_sticker,
            "sync_gif": sync_gif,
            "sync_audio": sync_audio,
            "sync_voice": sync_voice,
        }
    )
    await db.add_sys_log("INFO", "全局消息过滤配置已保存")
    return {"status": "success", "message": "全局消息过滤配置已保存"}


@app.post("/api/stop_sync")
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


async def _run_reserved_sync(sync_func, *args):
    try:
        if sync_state.get("stop_requested"):
            sync_state["result"] = SyncResult().snapshot(stopped=True)
            return
        sync_state["starting"] = False
        await sync_func(*args)
    except asyncio.CancelledError:
        sync_state["result"] = SyncResult().snapshot(stopped=True)
        raise
    except Exception as exc:
        sync_state["result"] = SyncResult().snapshot(error=str(exc) or type(exc).__name__)
        raise
    finally:
        sync_state.update(is_syncing=False, starting=False, stop_requested=False)


@app.post("/api/start_sync")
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
    try:
        validate_sync_request(mode, sender, target_type, source_id, target_id, delay, start_id, end_id, json_media_group_window_seconds)
        if mode == "json":
            await asyncio.to_thread(load_json_export, json_path)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    loaded_bot_engine = _get_loaded_or_patched_bot_engine()
    if loaded_bot_engine is None:
        if _bot_is_initializing():
            return {"status": "error", "message": "Bot 初始化中，请稍后重试"}
        loaded_bot_engine = await _ensure_bot_engine_loaded()
    if loaded_bot_engine.aiogram_bot is None:
        if _bot_is_initializing():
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

    sync_func = await _ensure_process_master_sync_loaded()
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


def run_server():
    async def serve_until_stopped():
        global SERVER, _cleanup_done, RESTART_REQUESTED, STOP_REQUESTED
        while True:
            SHUTDOWN_EVENT.clear()
            _cleanup_done = False
            RESTART_REQUESTED = False
            STOP_REQUESTED = False
            config = get_config()
            configure_terminal_logging()
            server_cfg = resolve_server_config(config["server"])
            host = str(server_cfg["host"])
            port = int(server_cfg["port"])
            if should_auto_open_browser(server_cfg):
                launch_browser_when_ready(host, port, SHUTDOWN_EVENT)
            uvicorn_config = uvicorn.Config(
                app,
                host=host,
                port=port,
                timeout_keep_alive=0,
            )
            SERVER = uvicorn.Server(uvicorn_config)
            try:
                await SERVER.serve()
            finally:
                SERVER = None
            # Preserve the old asyncio.run shutdown boundary for work from this cycle.
            remaining_tasks = [
                task for task in asyncio.all_tasks()
                if task is not asyncio.current_task() and task is not bot_engine_load_task
            ]
            for task in remaining_tasks:
                task.cancel()
            await asyncio.gather(*remaining_tasks, return_exceptions=True)
            if not RESTART_REQUESTED:
                return
            print("[INFO] 服务已停止，正在当前终端重新启动...")

    # Dispatcher and other async clients keep their event-loop bindings across restarts.
    asyncio.run(serve_until_stopped())

if __name__ == "__main__":
    if "--bundle-smoke" in sys.argv:
        from services.bundle_smoke import run_bundle_smoke

        print(f"BUNDLE_SMOKE_OK {json.dumps(run_bundle_smoke(), ensure_ascii=False, sort_keys=True)}")
        raise SystemExit(0)

    startup_config = get_config()
    startup_server_cfg = resolve_server_config(startup_config["server"])
    startup_host = str(startup_server_cfg["host"])
    startup_port = int(startup_server_cfg["port"])
    startup_auto_open_browser = should_auto_open_browser(startup_server_cfg)
    if not reuse_existing_instance_or_exit(startup_host, startup_port, startup_auto_open_browser):
        raise SystemExit(0)

    run_server()
