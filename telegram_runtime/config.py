"""Telegram 凭据和代理配置的读取与地址构造。"""
from app_config import get_config


def _telegram_config():
    return get_config()["telegram"]


def _proxy_config():
    return get_config()["proxy"]


def build_proxy_url():
    proxy = _proxy_config()
    if not proxy.get("enabled") or not proxy.get("host"):
        return None
    if proxy.get("username") and proxy.get("password"):
        return f"socks5://{proxy['username']}:{proxy['password']}@{proxy['host']}:{proxy['port']}"
    return f"socks5://{proxy['host']}:{proxy['port']}"


def has_bot_token():
    return bool(_telegram_config().get("bot_token"))


def has_local_bot_api_server():
    return bool(_telegram_config().get("bot_api_base_url"))


def has_user_api_credentials():
    telegram = _telegram_config()
    return bool(telegram.get("api_id") and telegram.get("api_hash"))
