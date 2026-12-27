"""辅助账号会话生命周期；完成身份验证与收藏夹绑定后才发布客户端。"""
import time
from pyrogram import Client as PyrogramClient
from pyrogram import raw
from pyrogram.errors import SessionPasswordNeeded
from pyrogram.session import Session
import database as db
from app_paths import pyrogram_user_session_base
from services.sync_services import begin_saved_messages_account_switch
from services.sync_services import finish_saved_messages_account_switch
from sync_worker.runtime import sync_state
from telegram_runtime import state
from telegram_runtime.config import (
    _telegram_config,
    _proxy_config,
    has_user_api_credentials,
)


class Client(PyrogramClient):
    async def invoke(self, query, retries=Session.MAX_RETRIES, timeout=Session.WAIT_TIMEOUT, sleep_threshold=None):
        # 历史任务中短限速也交给投递层，避免 SDK 内部静默等待时中断留下发送记录。
        if sync_state["is_syncing"] and sync_state["mode"] in {"API", "CLONE", "JSON"} and isinstance(query, (
            raw.functions.messages.SendMessage, raw.functions.messages.SendMedia,
            raw.functions.messages.SendMultiMedia, raw.functions.messages.ForwardMessages,
        )):
            sleep_threshold = 0
        return await super().invoke(query, retries, timeout, sleep_threshold)


def describe_user_client(client, fallback: str = "辅助账号") -> str:
    me = getattr(client, "me", None)
    if me is None:
        return fallback
    username = str(getattr(me, "username", "") or "").strip()
    if username:
        return f"{fallback} @{username}"
    first_name = str(getattr(me, "first_name", "") or "").strip()
    last_name = str(getattr(me, "last_name", "") or "").strip()
    full_name = " ".join(part for part in (first_name, last_name) if part).strip()
    if full_name:
        return f"{fallback} {full_name}"
    return fallback


def init_user_client():
    telegram = _telegram_config()
    proxy = _proxy_config()
    if not telegram.get("api_id") or not telegram.get("api_hash"):
        return None

    from pyrogram.connection.transport.tcp.tcp import TCP

    TCP.TIMEOUT = 60
    if proxy.get("enabled") and proxy.get("host"):
        async def _patched_connect(self, destination):
            from python_socks.async_.asyncio.v2 import Proxy
            if proxy.get("username") and proxy.get("password"):
                proxy_url = f"socks5://{proxy['username']}:{proxy['password']}@{proxy['host']}:{proxy['port']}"
            else:
                proxy_url = f"socks5://{proxy['host']}:{proxy['port']}"
            sock = await Proxy.from_url(proxy_url).connect(dest_host=destination[0], dest_port=destination[1])
            self.reader = sock.reader
            self.writer = sock.writer
        TCP._connect = _patched_connect

    return Client(str(pyrogram_user_session_base()), api_id=telegram["api_id"], api_hash=telegram["api_hash"], ipv6=False)


async def _dispose_client(client):
    if not client:
        return
    try:
        if hasattr(client, "stop_transmission"):
            client.stop_transmission()
    except Exception:
        pass
    try:
        if getattr(client, "is_initialized", False):
            await client.stop()
        elif getattr(client, "is_connected", False):
            await client.disconnect()
    except Exception:
        pass


def _clear_user_auth_state():
    state.user_auth_state.update({
        "client": None,
        "phone_number": "",
        "phone_code_hash": "",
        "awaiting_code": False,
        "awaiting_password": False,
        "password_hint": "",
        "send_code_available_at": 0.0,
    })


def get_send_code_cooldown_seconds():
    remaining = int(state.user_auth_state["send_code_available_at"] - time.time())
    return max(0, remaining)


async def _finalize_user_client(client):

    try:
        await client.invoke(raw.functions.updates.GetState())
        client.me = await client.get_me()
        await db.bind_saved_message_account(client.me.id)
        await client.initialize()
        state.pyro_user_app = client
        _clear_user_auth_state()
        return client.me
    except BaseException:
        await _discard_user_client(client)
        raise


async def _discard_user_client(client):

    state.pyro_user_app = None
    db.clear_saved_message_account()
    _clear_user_auth_state()
    await _dispose_client(client)


async def _begin_user_account_change():
    if sync_state.get("is_syncing"):
        raise ValueError("请先中断当前同步任务，待任务停止后再切换辅助账号")
    await begin_saved_messages_account_switch()


async def start_user_client_if_authorized():
    await _begin_user_account_change()
    try:
        client = None
        try:
            client = init_user_client()
            authorized = await client.connect() if client is not None else False
        except BaseException:
            await _discard_user_client(client)
            raise
        if not authorized:
            await _discard_user_client(client)
            return None
        return await _finalize_user_client(client)
    finally:
        await finish_saved_messages_account_switch()


def get_user_auth_status():
    if state.pyro_user_app and getattr(state.pyro_user_app, "is_initialized", False):
        me = getattr(state.pyro_user_app, "me", None)
        return {
            "status": "authorized",
            "awaiting_code": False,
            "awaiting_password": False,
            "phone_number": "",
            "password_hint": "",
            "send_code_cooldown": get_send_code_cooldown_seconds(),
            "user": {
                "id": getattr(me, "id", None),
                "name": getattr(me, "first_name", "") or "",
                "username": getattr(me, "username", "") or "",
            },
        }
    return {
        "status": "awaiting_password" if state.user_auth_state["awaiting_password"] else "awaiting_code" if state.user_auth_state["awaiting_code"] else "idle",
        "awaiting_code": state.user_auth_state["awaiting_code"],
        "awaiting_password": state.user_auth_state["awaiting_password"],
        "phone_number": state.user_auth_state["phone_number"],
        "password_hint": state.user_auth_state["password_hint"],
        "send_code_cooldown": get_send_code_cooldown_seconds(),
        "user": None,
    }


async def begin_user_auth(phone_number: str):
    phone_number = (phone_number or "").strip()
    if not phone_number:
        raise ValueError("手机号不能为空")
    if not has_user_api_credentials():
        raise ValueError("请先配置 API_ID 和 API_HASH")

    cooldown = get_send_code_cooldown_seconds()
    if cooldown > 0:
        raise ValueError(f"请等待 {cooldown} 秒后再发送验证码")

    await _begin_user_account_change()
    try:
        await close_user_client()
        client = init_user_client()
        if client is None:
            raise ValueError("辅助账号客户端初始化失败")
        try:
            authorized = await client.connect()
            if not authorized:
                sent_code = await client.send_code(phone_number)
        except BaseException:
            await _discard_user_client(client)
            raise
        if authorized:
            me = await _finalize_user_client(client)
            return {"status": "authorized", "message": "辅助账号已登录", "user": {"id": me.id, "name": me.first_name or "", "username": me.username or ""}}

        state.user_auth_state.update({
            "client": client,
            "phone_number": phone_number,
            "phone_code_hash": sent_code.phone_code_hash,
            "awaiting_code": True,
            "awaiting_password": False,
            "password_hint": "",
            "send_code_available_at": time.time() + 30,
        })
        return {"status": "code_sent", "message": "验证码已发送，请在页面中继续输入验证码", "send_code_cooldown": 30}
    finally:
        await finish_saved_messages_account_switch()


async def complete_user_auth(phone_code: str):
    await _begin_user_account_change()
    try:
        client = state.user_auth_state["client"]
        phone_number = state.user_auth_state["phone_number"]
        phone_code_hash = state.user_auth_state["phone_code_hash"]
        if not client or not state.user_auth_state["awaiting_code"] or not phone_code_hash:
            raise ValueError("当前没有待确认的登录请求")
        try:
            await client.sign_in(phone_number, phone_code_hash, (phone_code or "").strip())
        except SessionPasswordNeeded:
            state.user_auth_state["awaiting_code"] = False
            state.user_auth_state["awaiting_password"] = True
            state.user_auth_state["password_hint"] = await client.get_password_hint()
            return {"status": "password_required", "message": "该账号已开启两步验证，请输入密码", "password_hint": state.user_auth_state["password_hint"]}
        me = await _finalize_user_client(client)
        return {"status": "authorized", "message": "辅助账号登录成功", "user": {"id": me.id, "name": me.first_name or "", "username": me.username or ""}}
    finally:
        await finish_saved_messages_account_switch()


async def complete_user_password(password: str):
    await _begin_user_account_change()
    try:
        client = state.user_auth_state["client"]
        if not client or not state.user_auth_state["awaiting_password"]:
            raise ValueError("当前没有待输入密码的登录请求")
        await client.check_password(password or "")
        me = await _finalize_user_client(client)
        return {"status": "authorized", "message": "辅助账号登录成功", "user": {"id": me.id, "name": me.first_name or "", "username": me.username or ""}}
    finally:
        await finish_saved_messages_account_switch()


async def cancel_user_auth():
    await begin_saved_messages_account_switch()
    try:
        client = state.user_auth_state["client"]
        _clear_user_auth_state()
        await _dispose_client(client)
        return {"status": "cancelled", "message": "已取消辅助账号登录流程"}
    finally:
        await finish_saved_messages_account_switch()


async def switch_user_account():
    await _begin_user_account_change()
    try:
        await close_user_client()
        session_base = pyrogram_user_session_base()
        for path in session_base.parent.glob(f"{session_base.name}*"):
            try:
                if path.is_file():
                    path.unlink()
            except Exception:
                pass
        return {"status": "success", "message": "已清除当前辅助账号会话，请重新登录新账号"}
    finally:
        await finish_saved_messages_account_switch()


async def close_user_client():

    current_client = state.pyro_user_app
    pending_client = state.user_auth_state["client"]
    state.pyro_user_app = None
    db.clear_saved_message_account()
    _clear_user_auth_state()
    await _dispose_client(current_client)
    if pending_client is not current_client:
        await _dispose_client(pending_client)
