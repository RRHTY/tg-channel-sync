"""辅助账号登录接口；客户端与轮询生命周期由 runtime 持有。"""
from fastapi import Request
from fastapi import APIRouter
from web import runtime

router = APIRouter()


@router.get("/api/user_auth/status")
async def get_user_auth_status():
    loaded_bot_engine = runtime._get_loaded_bot_engine()
    if loaded_bot_engine is None:
        return runtime._user_auth_status_before_engine_loaded()
    auth = loaded_bot_engine.get_user_auth_status()
    if auth["status"] == "idle" and runtime.app_info_cache.get("user", {}).get("status") == runtime.STATUS_INITIALIZING:
        return {**auth, "status": "initializing"}
    return auth


@router.post("/api/user_auth/send_code")
async def send_user_auth_code(request: Request):
    try:
        loaded_bot_engine = await runtime._ensure_bot_engine_loaded()
        payload = await request.json()
        result = await loaded_bot_engine.begin_user_auth(payload.get("phone_number", ""))
        if result["status"] == "authorized":
            user = result["user"]
            runtime.refresh_app_info(user_info={"name": user["name"], "status": runtime.STATUS_LOGGED_IN})
            runtime._ensure_public_channel_polling(loaded_bot_engine)
        else:
            runtime.refresh_app_info(user_info={"name": "", "status": "等待验证码"})
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@router.post("/api/user_auth/sign_in")
async def sign_in_user_auth(request: Request):
    try:
        loaded_bot_engine = await runtime._ensure_bot_engine_loaded()
        payload = await request.json()
        result = await loaded_bot_engine.complete_user_auth(payload.get("phone_code", ""))
        if result["status"] == "authorized":
            user = result["user"]
            runtime.refresh_app_info(user_info={"name": user["name"], "status": runtime.STATUS_LOGGED_IN})
            runtime._ensure_public_channel_polling(loaded_bot_engine)
        elif result["status"] == "password_required":
            runtime.refresh_app_info(user_info={"name": "", "status": "等待两步验证"})
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@router.post("/api/user_auth/check_password")
async def check_user_auth_password(request: Request):
    try:
        loaded_bot_engine = await runtime._ensure_bot_engine_loaded()
        payload = await request.json()
        result = await loaded_bot_engine.complete_user_password(payload.get("password", ""))
        user = result["user"]
        runtime.refresh_app_info(user_info={"name": user["name"], "status": runtime.STATUS_LOGGED_IN})
        runtime._ensure_public_channel_polling(loaded_bot_engine)
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@router.post("/api/user_auth/cancel")
async def cancel_user_auth():
    try:
        loaded_bot_engine = await runtime._ensure_bot_engine_loaded()
        result = await loaded_bot_engine.cancel_user_auth()
        runtime.refresh_app_info(
            user_info={
                "name": "",
                "status": runtime.STATUS_LOGIN_REQUIRED if loaded_bot_engine.has_user_api_credentials() else runtime.STATUS_NOT_CONFIGURED,
            }
        )
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@router.post("/api/user_auth/switch_account")
async def switch_user_account():
    try:
        loaded_bot_engine = await runtime._ensure_bot_engine_loaded()
        result = await loaded_bot_engine.switch_user_account()
        runtime.refresh_app_info(
            user_info={
                "name": "",
                "status": runtime.STATUS_LOGIN_REQUIRED if loaded_bot_engine.has_user_api_credentials() else runtime.STATUS_NOT_CONFIGURED,
            }
        )
        return result
    except Exception as exc:
        return {"status": "error", "message": str(exc)}
