"""沿用现有 aiogram 会话调用富消息 API，不另建客户端或改变代理配置。"""
from services.topics import thread_kwargs
from aiogram.methods.base import TelegramMethod
from aiogram.types import Message, ReplyParameters

from .content import to_input_rich_message


class SendRichMessage(TelegramMethod[Message]):
    __api_method__ = "sendRichMessage"
    __returning__ = Message
    chat_id: int | str
    rich_message: dict
    message_thread_id: int | None = None
    reply_parameters: ReplyParameters | None = None


class EditRichMessage(TelegramMethod[Message | bool]):
    __api_method__ = "editMessageText"
    __returning__ = Message | bool
    chat_id: int | str
    message_id: int
    rich_message: dict


def rich_reply_parameters(reply_to_id, quote=None):
    if not reply_to_id:
        return None
    values = {"message_id": reply_to_id}
    if quote is not None:
        quote = quote.model_dump(mode="json", exclude_none=True) if hasattr(quote, "model_dump") else quote
        if quote.get("rich_texts"):
            values["quote_rich_texts"] = quote["rich_texts"]
        elif quote.get("text"):
            values["quote"] = quote["text"]
            if quote.get("entities"):
                values["quote_entities"] = quote["entities"]
        if quote.get("position") is not None:
            values["quote_position"] = quote["position"]
    return ReplyParameters(**values)


async def send_rich_message(bot, chat_id, rich_message, reply_to_id=None, quote=None):
    return await bot(SendRichMessage(
        chat_id=chat_id, **thread_kwargs(),
        rich_message=to_input_rich_message(rich_message),
        reply_parameters=rich_reply_parameters(reply_to_id, quote),
    ))


async def edit_rich_message(bot, chat_id, message_id, rich_message):
    return await bot(EditRichMessage(
        chat_id=chat_id, message_id=message_id,
        rich_message=to_input_rich_message(rich_message),
    ))
