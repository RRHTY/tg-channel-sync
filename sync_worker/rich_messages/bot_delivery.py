"""Bot API 没有发送幂等键；回包丢失时留待核对，不能自动再次提交。"""
from aiogram.exceptions import TelegramNetworkError, TelegramBadRequest
from pyrogram.errors import BadRequest
from services.sync_services import is_temporary_network_error


class UnconfirmedBotRichError(RuntimeError):
    pass


async def release_rejected_delivery(delivery, error):
    """服务器明确返回 400 时没有发送成功；释放本次意图，允许修正权限后重试。"""
    if delivery is not None and isinstance(error, (BadRequest, TelegramBadRequest)):
        await delivery.release()


async def send_bot_once(action):
    try:
        return await action()
    except Exception as exc:
        if isinstance(exc, TelegramBadRequest):
            raise
        if isinstance(exc, (TimeoutError, ConnectionError, TelegramNetworkError)) or is_temporary_network_error(exc):
            raise UnconfirmedBotRichError(f"Bot 富消息发送回包未确认，未自动重发: {exc}") from exc
        raise
