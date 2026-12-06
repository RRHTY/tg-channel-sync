"""首页、配置、版本和服务控制接口。"""
import asyncio
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
import database as db
from app_config import get_config
from app_config import get_setup_status
from app_config import save_config
from app_paths import static_dir
from services.logging_config import configure_terminal_logging
from services.version_service import GITHUB_REPO
from services.version_service import get_local_version
from services.version_service import get_remote_version_info
from services.version_service import is_version_at_least
from fastapi import APIRouter
from web import runtime

router = APIRouter()


@router.get("/")
async def serve_index():
    return FileResponse(str(static_dir() / "index.html"))


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/api/setup/status")
async def get_setup_state():
    return get_setup_status(get_config())


@router.get("/api/config")
async def get_runtime_config():
    return get_config()


@router.post("/api/config")
async def update_runtime_config(request: Request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(status_code=415, detail="配置请求需要 application/json")
    payload = await request.json()
    try:
        config = save_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    configure_terminal_logging()
    return {"status": "success", "message": "配置已保存", "config": config}


@router.get("/api/app_info")
async def get_app_info():
    return runtime.app_info_cache


@router.get("/api/version")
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


@router.post("/api/server/stop")
async def stop_server():
    async def shutdown():

        if runtime.STOP_REQUESTED or runtime.RESTART_REQUESTED or runtime.SHUTDOWN_EVENT.is_set():
            return
        runtime.STOP_REQUESTED = True
        runtime.RESTART_REQUESTED = False
        await db.add_sys_log("WARNING", "收到关闭服务请求，正在停止服务...")
        print("[INFO] 正在关闭服务进程...")
        runtime._request_server_exit()

    asyncio.create_task(shutdown())
    return {"status": "success", "message": "服务端正在关闭，请稍候关闭此页面..."}


@router.post("/api/server/restart")
async def restart_server():
    async def restart():

        if runtime.RESTART_REQUESTED or runtime.STOP_REQUESTED or runtime.SHUTDOWN_EVENT.is_set():
            return
        runtime.RESTART_REQUESTED = True
        runtime.STOP_REQUESTED = False
        await db.add_sys_log("WARNING", "收到重启服务请求，正在准备重启...")
        print("[INFO] 正在当前终端原地重启服务...")
        runtime._request_server_exit()

    asyncio.create_task(restart())
    return {"status": "success", "message": "服务端正在重载配置并重启..."}
