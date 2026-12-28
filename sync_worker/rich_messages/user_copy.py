"""由 Telegram 服务端原样复制富消息，绕过旧 SDK 的 Message.copy 重建过程。"""
from types import SimpleNamespace

from services.topics import current_topics, raw_reply
from pyrogram import raw
from services.sync_services import execute_with_network_retry


class UnconfirmedRichCopyError(RuntimeError):
    """Telegram 调用已返回，但回包未包含可确认的目标 ID。"""


async def copy_rich_message_via_user(user, source_id, message_id, target_id, reply_to_id=None, *, sync_state=None):
    # 同一请求复用 random_id：网络重试仍是同一次 Telegram 发送操作。
    random_id = user.rnd_id()
    request = raw.functions.messages.ForwardMessages(
        from_peer=await user.resolve_peer(source_id),
        to_peer=await user.resolve_peer(target_id),
        id=[message_id], random_id=[random_id], drop_author=True,
        # ForwardMessages 的论坛位置使用 top_msg_id，不能同时传普通回复字段。
        top_msg_id=current_topics().destination or None,
        reply_to=None if current_topics().destination else raw_reply(reply_to_id),
    )
    result = await execute_with_network_retry(
        lambda: user.invoke(request), action_label=f"富消息原样复制 {message_id}",
        sync_state=sync_state, log_tag="SYNC_NETWORK_RETRY",
    )
    for update in result.updates:
        if isinstance(update, raw.types.UpdateMessageID) and update.random_id == random_id:
            return SimpleNamespace(message_id=update.id)
    for update in result.updates:
        if isinstance(update, (raw.types.UpdateNewMessage, raw.types.UpdateNewChannelMessage)):
            return SimpleNamespace(message_id=update.message.id)
    raise UnconfirmedRichCopyError("富消息复制没有返回消息 ID，请核对目标会话")
