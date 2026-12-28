"""实时富消息分支：复用映射、过滤、回复和日志，不经过普通 HTML 降级。"""
import database as db
from services.topics import current_topics, edit_scope, thread_kwargs
from sync_worker.runtime.topic_delivery import mapped_turn
from sync_worker.core.media import get_reply_source_msg_id
from services.sync_services import (
    build_link_rewrite_context, execute_with_network_retry, resolve_reply_for_forward,
    begin_saved_messages_operation, finish_saved_messages_operation, resolve_destination_chat_id,
)
from .bot_api import edit_rich_message, send_rich_message, rich_reply_parameters
from .content import get_rich_message, filter_rich_message, rich_type_allowed, rewrite_rich_links, rich_has_media
from .source_header import prepend_rich_source_header
from .user_copy import copy_rich_message_via_user
from .user_sender import prepare_user_rich_message, send_user_rich_message
from . import mtproto
from .bot_delivery import send_bot_once, UnconfirmedBotRichError, release_rejected_delivery
from sync_worker.runtime import DeliveryGuard, SyncDeliveryPendingError
from services.message_senders import sender_identity as get_sender_identity, resolve_message_editor


async def prepare_rich_message(message):
    rich = get_rich_message(message)
    if not rich_type_allowed(rich, await db.get_all_settings()):
        await db.add_msg_log("DROP_TYPE", f"消息ID:{message.message_id} | 富消息内的内容类型已被禁用")
        return None
    dropped, rich = filter_rich_message(rich, await db.get_all_filter_rules())
    if dropped:
        await db.add_msg_log("DROP_REGEX", f"消息ID:{message.message_id} | 富消息已被正则过滤拦截")
        return None
    return rich


async def sync_rich_post(message, mappings, bot, user):
    from sync_worker.realtime.bot_media import _realtime_sync_options
    rich = await prepare_rich_message(message)
    if rich is None:
        return
    source_id, msg_id = message.chat.id, message.message_id
    await db.add_msg_log("RECV", f"源频道:{source_id} | 消息ID:{msg_id} | 类型:rich_message")
    for mapping in mappings:
        async with mapped_turn(mapping, source_id, [msg_id]):
            target_id = mapping["target_id"]
            target_type = mapping.get("target_type", "channel")
            saved_operation = await begin_saved_messages_operation(target_type, target_id)
            delivery = None
            try:
                options = _realtime_sync_options(mapping)
                if options.get("hash_perturb") and rich_has_media(rich):
                    raise ValueError("富消息内嵌媒体暂不支持媒体扰动，请关闭媒体扰动后重试")
                chat_id = await resolve_destination_chat_id(target_type, target_id, user)
                context = await build_link_rewrite_context(bot, source_id, target_id)
                target, _ = await rewrite_rich_links(rich, source_id, context)
                target = prepend_rich_source_header(target, message, options["include_external_source_header"])
                reply_id = await resolve_reply_for_forward(source_id, target_id, msg_id, get_reply_source_msg_id(message, "realtime"))
                if options["sender"] == "user" or target_type == "saved":
                    transport = user
                    if current_topics().fields:
                        if not getattr(user, "is_initialized", False):
                            raise ValueError("实时同步使用辅助账号发送前，请先完成辅助账号登录")
                        delivery = DeliveryGuard(source_id, target_id, [msg_id])
                        transport = delivery.wrap_client(user)
                    if target == get_rich_message(message) and not (reply_id and current_topics().destination):
                        sent = await copy_rich_message_via_user(transport, source_id, msg_id, chat_id, reply_id)
                    else:
                        payload = await prepare_user_rich_message(user, chat_id, target)
                        random_id = user.rnd_id()
                        sent = await execute_with_network_retry(
                            lambda: send_user_rich_message(transport, chat_id, payload, reply_id, random_id=random_id),
                            action_label=f"实时账号富消息发送 {msg_id}", log_tag="REALTIME_NETWORK_RETRY",
                        )
                elif target == get_rich_message(message):
                    delivery = DeliveryGuard(source_id, target_id, [msg_id])
                    sent = await delivery.send(lambda: send_bot_once(
                        lambda: bot.copy_message(**thread_kwargs(), chat_id=target_id, from_chat_id=source_id, message_id=msg_id,
                                                 reply_parameters=rich_reply_parameters(reply_id, message.quote))))
                else:
                    delivery = DeliveryGuard(source_id, target_id, [msg_id])
                    sent = await delivery.send(lambda: send_bot_once(
                        lambda: send_rich_message(bot, target_id, target, reply_id, message.quote)))
                actual_client = user if options["sender"] == "user" or target_type == "saved" else bot
                await db.save_msg_mapping(source_id, msg_id, target_id, sent.message_id,
                                          sender_identity=get_sender_identity(actual_client))
                await db.add_msg_log("SEND", f"源频道:{source_id} | 消息ID:{msg_id} | 目标频道:{target_id} | 新消息ID:{sent.message_id} | 富消息发送成功")
            except UnconfirmedBotRichError as exc:
                await delivery.mark_unconfirmed(str(exc))
                await db.add_msg_log("SEND_UNCONFIRMED", f"消息ID:{msg_id} | 目标频道:{target_id} | {exc}")
            except SyncDeliveryPendingError:
                await db.add_msg_log("SEND_UNCONFIRMED", f"消息ID:{msg_id} | 目标频道:{target_id} | 上次发送回执异常，未重复发送")
            except Exception as exc:
                if delivery and delivery.reserved:
                    await release_rejected_delivery(delivery, exc)
                await db.add_msg_log("ERROR", f"消息ID:{msg_id} | 目标频道:{target_id} | 富消息发送失败: {exc}")
            finally:
                await finish_saved_messages_operation(saved_operation)


async def sync_rich_edit(message, mappings, bot, user=None):
    from sync_worker.realtime.bot_media import _realtime_sync_options
    rich = await prepare_rich_message(message)
    if rich is None:
        return
    source_id, msg_id = message.chat.id, message.message_id
    for row in mappings:
        target_id, target_msg_id, target_type, scope = edit_scope(row)
        with scope:
            saved_operation = await begin_saved_messages_operation(target_type, target_id)
            try:
                if saved_operation:
                    target_msg_id = await db.get_target_msg_id(source_id, msg_id, target_id)
                    if target_msg_id is None:
                        continue
                options = _realtime_sync_options()
                context = await build_link_rewrite_context(bot, source_id, target_id)
                target, _ = await rewrite_rich_links(rich, source_id, context)
                target = prepend_rich_source_header(target, message, options["include_external_source_header"])
                editor, as_user = await resolve_message_editor(
                    source_id, msg_id, target_id, target_msg_id, target_type, bot, user,
                )
                if as_user:
                    chat_id = await resolve_destination_chat_id(target_type, target_id, editor)
                    payload = await prepare_user_rich_message(editor, chat_id, target)
                    edit = lambda: mtproto.edit_rich_message(editor, chat_id, target_msg_id, payload)
                else:
                    edit = lambda: edit_rich_message(editor, target_id, target_msg_id, target)
                await execute_with_network_retry(edit, action_label=f"富消息编辑 {msg_id}", log_tag="REALTIME_NETWORK_RETRY")
                await db.add_msg_log("EDIT", f"源消息ID:{msg_id} | 目标频道:{target_id} | 目标消息ID:{target_msg_id} | 富消息编辑成功")
            except Exception as exc:
                await db.add_msg_log("ERROR", f"源消息ID:{msg_id} | 目标频道:{target_id} | 富消息编辑失败: {exc}")
            finally:
                await finish_saved_messages_operation(saved_operation)
