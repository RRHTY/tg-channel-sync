"""消息的实际发送身份；编辑使用持久回执，不能从当前映射配置猜测。"""
from aiogram import Bot
from dataclasses import dataclass

import database as db


@dataclass(frozen=True)
class SentResult:
    """回传实际执行发送的客户端身份，不依赖最初选择的发送配置。"""
    value: object
    sender_identity: str | None

    def __getattr__(self, name):
        return getattr(self.value, name)


def sender_identity(client) -> str | None:
    if isinstance(client, Bot):
        return f"bot:{client.id}"
    account = getattr(client, "me", None)
    identifier = getattr(account, "id", None)
    if isinstance(identifier, int) and identifier > 0:
        return f"{'bot' if getattr(account, 'is_bot', False) else 'user'}:{identifier}"
    return None


async def resolve_message_editor(source_id, source_msg_id, target_id, target_msg_id, target_type, bot, user):
    from telegram_runtime import state

    if target_id == -1 or target_type == "saved":
        # 调用方已经在账号占用锁内重新读取当前 owner 的收藏夹映射。
        if not getattr(user, "is_initialized", False):
            raise ValueError("收藏夹发送账号当前不可用，已跳过编辑")
        return user, True
    identity = await db.get_message_sender_identity(source_id, source_msg_id, target_id)
    clients = [bot, *(entry["client"] for entry in state.upload_bots)]
    available = {sender_identity(client): (client, False) for client in clients if client is not None}
    if getattr(user, "is_initialized", False):
        available[sender_identity(user)] = (user, True)
    available.pop(None, None)
    if identity is not None:
        if identity not in available:
            raise ValueError("原消息的发送账号当前不可用，已跳过编辑")
        return available[identity]
    # 基础群的消息 ID 属于各自账号；读取其他账号的同号消息也不能证明所有权。
    if not str(target_id).startswith("-100"):
        raise ValueError("旧消息缺少实际发送身份，基础群消息 ID 无法跨账号确认，已跳过编辑")
    if not getattr(user, "is_initialized", False):
        chat = await bot.get_chat(target_id)
        if getattr(chat.type, "value", chat.type) == "channel":
            return bot, False
        raise ValueError("旧消息缺少实际发送身份，需要已登录账号读取目标作者，已跳过编辑")
    target = await user.get_messages(target_id, target_msg_id)
    author = getattr(target, "from_user", None)
    author_id = getattr(author, "id", None)
    if not author_id:
        chat_type = getattr(getattr(target, "chat", None), "type", None)
        if getattr(chat_type, "value", chat_type) == "channel":
            # 频道消息 ID 在各账号间共享；旧匿名频道消息沿用主 Bot 的编辑权限。
            return bot, False
        raise ValueError("旧消息的实际发送作者无法确认，已跳过编辑")
    identity = f"{'bot' if getattr(author, 'is_bot', False) else 'user'}:{author_id}"
    if identity not in available:
        raise ValueError("旧消息的发送作者不是当前可用账号，已跳过编辑")
    return available[identity]
