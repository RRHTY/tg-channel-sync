"""应用生命周期与运行状态：客户端延迟加载、启动、停机和同一事件循环内重启。

HTTP 路由只调用这里的生命周期方法；任务句柄与关闭事件始终只有一份。
"""
import asyncio
import importlib
import shutil
import signal
from contextlib import asynccontextmanager
from types import SimpleNamespace
import uvicorn
from fastapi import FastAPI
import database as db
from app_config import get_config
from app_paths import ensure_runtime_dirs
from app_paths import temp_dir
from server_runtime import launch_browser_when_ready
from server_runtime import resolve_server_config
from server_runtime import should_auto_open_browser
from services.logging_config import configure_terminal_logging
from services.sync_services import is_temporary_network_error
from sync_worker.runtime import sync_state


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
    from sync_worker.runtime.control import run
    run.interrupt()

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


def run_server(app: FastAPI):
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
