"""按需读取原生富消息，再执行历史同步的过滤、改写与结果确认。"""
import asyncio
from contextlib import AsyncExitStack
from pyrogram import raw

import database as db
from services.topics import current_topics
from services.sync_services import resolve_reply_target, SyncNetworkRetryExhaustedError, build_link_rewrite_context, execute_with_network_retry
from sync_worker.core.media import get_reply_source_msg_id
from sync_worker.runtime import (
    DeliveryGuard, SyncDeliveryPendingError, SyncMappingPersistenceError,
    record_success, sync_state, update_state_and_check_skip,
)
from .user_copy import copy_rich_message_via_user, UnconfirmedRichCopyError
from . import mtproto
from .raw_import import raw_rich_message
from .content import filter_rich_message, rich_type_allowed, rewrite_rich_links, rich_has_media
from .source_header import prepend_rich_source_header
from .user_sender import prepare_user_rich_message, send_user_rich_message
from .bot_api import send_rich_message
from .bot_delivery import send_bot_once, UnconfirmedBotRichError, release_rejected_delivery
from services.message_senders import sender_identity as get_sender_identity
from .clone_media import downloaded_rich_media


def is_unreadable_media(message):
    # 此类型也可能是其他新版消息，不能把所有 Unsupported 都当作 RichMessage。
    source = getattr(message, "raw", None)
    return getattr(source, "rich_message", None) is not None or isinstance(getattr(source, "media", None), raw.types.MessageMediaUnsupported)


async def copy_unreadable_history_message(mode, app, source_id, target_id, message, *,
                                          chat_id, force_send, safe_delay,
                                          hash_perturb=False, include_external_source_header=False,
                                          state_checked=False, bot=None, sender="user", source_username_override=None):
    downloads = AsyncExitStack()
    try:
        if not state_checked and await update_state_and_check_skip(
            source_id, target_id, message.id, "[SDK 未识别消息]", force_send=force_send,
        ):
            return "skipped"
        source = getattr(getattr(message, "raw", None), "rich_message", None)
        if source is None or getattr(source, "part", False):
            source = await mtproto.get_rich_message(app, source_id, message.id)
        original = raw_rich_message(source)
        settings = await db.get_all_settings()
        rules = await db.get_all_filter_rules()
        if not rich_type_allowed(original, settings):
            await db.add_msg_log("API_DROP_TYPE", f"消息ID:{message.id} | 富消息内的内容类型已被禁用")
            return "skipped"
        dropped, target = filter_rich_message(original, rules)
        if dropped:
            await db.add_msg_log("API_DROP_REGEX", f"消息ID:{message.id} | 富消息已被正则过滤拦截")
            return "skipped"
        if hash_perturb and rich_has_media(target):
            raise ValueError("富消息内嵌媒体暂不支持媒体扰动，请关闭媒体扰动后重试")
        context = await build_link_rewrite_context(bot, source_id, target_id, source_username_override)
        target, _ = await rewrite_rich_links(target, source_id, context)
        target = prepend_rich_source_header(target, message, include_external_source_header)
        if mode == "clone" and rich_has_media(target):
            target = await downloads.enter_async_context(downloaded_rich_media(
                app, target, source, message.id, sender=sender,
            ))
        reply_id = await resolve_reply_target(source_id, target_id, get_reply_source_msg_id(message, mode), "API", message.id)
        # 论坛中的原生转发只能指定话题根。需要恢复回复时改用带 reply_to 的富消息发送。
        copy_unchanged = mode == "api" and target == original and not (reply_id and current_topics().destination)
        if copy_unchanged:
            send = lambda: copy_rich_message_via_user(app, source_id, message.id, chat_id, reply_id, sync_state=sync_state)
        elif mode == "clone" and sender != "user":
            send = lambda: send_rich_message(bot, chat_id, target, reply_id)
        else:
            payload = await prepare_user_rich_message(app, chat_id, target)
            random_id = app.rnd_id()
            send = lambda: send_user_rich_message(app, chat_id, payload, reply_id, random_id=random_id)
        delivery = DeliveryGuard(source_id, target_id, [message.id], force_send=force_send)
        try:
            # 原样复制内部已经固定 random_id 重试，不再嵌套一层重新生成请求的重试。
            if copy_unchanged:
                sent = await delivery.send(send)
            elif mode == "clone" and sender != "user":
                sent = await delivery.send(lambda: send_bot_once(send))
            else:
                sent = await execute_with_network_retry(
                    lambda: delivery.send(send), action_label=f"历史富消息发送 {message.id}",
                    sync_state=sync_state, log_tag="SYNC_NETWORK_RETRY",
                )
        except UnconfirmedBotRichError as exc:
            await delivery.mark_unconfirmed(str(exc))
            await db.add_msg_log("API_SEND_UNCONFIRMED", f"消息ID:{message.id} | {exc}")
            raise SyncNetworkRetryExhaustedError(str(exc)) from exc
        except UnconfirmedRichCopyError as exc:
            await delivery.mark_unconfirmed(str(exc))
            await db.add_msg_log("API_SEND_UNCONFIRMED", f"消息ID:{message.id} | 新版消息复制回执异常，未自动重发")
            return "sent_unmapped"
        except Exception as exc:
            await release_rejected_delivery(delivery, exc)
            raise
        await record_success(source_id, target_id, message.id, sent.message_id,
                             force_send=force_send, owner_user_id=delivery.owner_user_id,
                             sender_identity=get_sender_identity(app if mode == "api" or sender == "user" else bot))
        await db.add_msg_log("API_SEND", f"源:[{source_id}] 消息ID:{message.id} | 目标:[{target_id}] 新ID:{sent.message_id} | 富消息同步成功")
        if safe_delay:
            await asyncio.sleep(safe_delay)
        return "sent_mapped"
    except SyncDeliveryPendingError:
        await db.add_msg_log("API_SEND_UNCONFIRMED", f"消息ID:{message.id} | 上次发送回执异常，未重复发送")
        return "sent_unmapped"
    except (SyncMappingPersistenceError, SyncNetworkRetryExhaustedError):
        raise
    except Exception as exc:
        await db.add_msg_log("ERROR", f"消息ID:{message.id} | SDK 未识别消息同步失败: {exc}")
        return "failed"
    finally:
        await downloads.aclose()
