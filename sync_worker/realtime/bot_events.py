"""Bot 事件订阅、相册聚合及消息编辑；聚合任务与缓存由共享运行状态持有。"""
import asyncio
import logging
from aiogram.types import Message
from pyrogram.enums import ParseMode
import database as db
from storage.delivery_batch import delivery_states
from sync_worker.runtime.state import SyncDeliveryPendingError
from sync_worker.runtime.topic_delivery import mapped_turn, submission, use_submission, realtime_sender
from services.topics import Topics, topic_scope, edit_scope, matches_topic, message_topic, thread_kwargs
from app_config import get_config
from services.sync_services import begin_saved_messages_operation
from services.sync_services import build_link_rewrite_context
from services.sync_services import execute_with_network_retry
from services.sync_services import finish_saved_messages_operation
from services.sync_services import get_quote_payload
from services.sync_services import is_saved_messages_target
from services.sync_services import resolve_destination_chat_id
from services.sync_services import resolve_reply_for_forward
from services.sync_services import rewrite_message_links
from services.message_senders import resolve_message_editor, sender_identity
from sync_worker.core.text import prepend_source_header_html
from sync_worker.core.media import get_reply_source_msg_id
from sync_worker.rich_messages import get_rich_message
from sync_worker.rich_messages.realtime import sync_rich_post, sync_rich_edit
from sync_worker.realtime.bot_album import build_cached_album_media, album_reply_parameters
from sync_worker.realtime.bot_edit import edit_realtime_message
from telegram_runtime import state
from sync_worker.realtime.bot_media import (
    get_chat_name,
    get_msg_type,
    _realtime_sync_options,
    _realtime_needs_reupload,
    _send_realtime_text_with_identity,
    _send_realtime_media_upload,
    _send_realtime_media_group_upload,
)


logger = logging.getLogger("tg-channel-sync.bot")


def _debug_terminal_logs_enabled() -> bool:
    return bool(get_config().get("app", {}).get("debug_terminal_logs", False))


def _message_preview(message: Message) -> str:
    return (getattr(message, "text", None) or getattr(message, "caption", None) or "")[:200]


async def is_type_allowed(msg_type: str) -> bool:
    settings = await db.get_all_settings()
    key_map = {msg_type: f"sync_{msg_type}" for msg_type in state.MSG_TYPES}
    key_map["animation"] = "sync_gif"
    return settings.get(key_map.get(msg_type, "sync_text"), "1") == "1"


async def _queue_realtime_media_group(message, source_id, target_mappings, chat_name):
    cache_key = (source_id, str(message.media_group_id))
    if topic := message_topic(message):
        cache_key += (topic,)
    state.media_group_cache.setdefault(cache_key, []).append(message)

    previous_task = state.media_group_tasks.get(cache_key)
    if previous_task and not previous_task.done():
        previous_task.cancel()

    state.media_group_tasks[cache_key] = asyncio.create_task(
        _flush_realtime_media_group_after_delay(cache_key, source_id, target_mappings, chat_name)
    )


async def _flush_realtime_media_group_after_delay(cache_key, source_id, target_mappings, chat_name):
    try:
        await asyncio.sleep(state.MEDIA_GROUP_FLUSH_DELAY_SECONDS)
        await _process_realtime_media_group(cache_key, source_id, target_mappings, chat_name)
    except asyncio.CancelledError:
        return
    finally:
        current_task = asyncio.current_task()
        if state.media_group_tasks.get(cache_key) is current_task:
            state.media_group_tasks.pop(cache_key, None)


async def _record_unsent_members(source_id, target_id, ids):
    """发生竞争时不能整组丢弃。新成员进原范围的补发清单，已发和回执异常项不动。"""
    from storage import recovery
    from services.topics import review_scope

    owner = db.get_mapping_owner_id(target_id)
    states = await delivery_states(source_id, target_id, owner, ids)
    missing = [mid for mid, (status, _) in states.items() if status == "new"]
    if missing:
        await recovery.save_failures(review_scope(source_id, target_id, owner), missing, "API",
                                     {mid: "同组消息正在投递，未重复发送" for mid in missing})


async def _process_realtime_media_group(cache_key, source_id, target_mappings, chat_name):
    group = sorted(state.media_group_cache.pop(cache_key, []), key=lambda item: item.message_id)
    if not group:
        return
    quote_data = get_quote_payload(group[0])

    include_external_source_header = _realtime_sync_options(target_mappings[0])["include_external_source_header"]

    filtered_captions = {}
    captions_changed = False
    for item in group:
        text_html = item.html_text if item.text or item.caption else ""
        file_name = item.document.file_name if item.document else (item.video.file_name if item.video else "")
        should_skip, filtered_text = await db.apply_message_filters(text_html, True, file_name or "")
        filtered_captions[item.message_id] = filtered_text
        captions_changed = captions_changed or filtered_text != text_html
        if should_skip:
            await db.add_msg_log("DROP_REGEX", f"[{chat_name}] 媒体组消息ID:{[m.message_id for m in group]} | 已被正则过滤拦截")
            return

    album = group
    msg_ids = [item.message_id for item in album]
    await db.add_msg_log("RECV_GROUP", f"[{chat_name}] 媒体组消息ID:{msg_ids}")
    for target_mapping in target_mappings:
        async with mapped_turn(target_mapping, source_id, (item.message_id for item in album)):
            target_id = target_mapping["target_id"]
            target_type = str(target_mapping.get("target_type", "") or "channel")
            # 各话题的已发成员可能不同，不能按最后一张图片的映射决定整组目标。
            group = album
            if target_mapping.get("source_topic_id") or target_mapping.get("target_topic_id"):
                states = await delivery_states(source_id, target_id, db.get_mapping_owner_id(target_id),
                                               [item.message_id for item in album])
                group = [item for item in album if states[item.message_id][0] == "new"]
                if not group:
                    continue
            msg_ids = [item.message_id for item in group]
            captions = []
            saved_operation = await begin_saved_messages_operation(target_type, target_id)
            delivery = None
            try:
                # 收藏夹目标：chat_id 为当前辅助账号 own id（即时解析），target_id 仍是 DB 键（sentinel）。
                chat_id = await resolve_destination_chat_id(target_type, target_id, state.pyro_user_app)
                realtime_options = _realtime_sync_options(target_mapping)
                reply_to_id = await resolve_reply_for_forward(source_id, target_id, group[0].message_id, get_reply_source_msg_id(group[0], "realtime"))
                target_captions_changed = captions_changed
                link_context = await build_link_rewrite_context(state.aiogram_bot, source_id, target_id)
                for item in group:
                    item_text = prepend_source_header_html(filtered_captions[item.message_id], item, enabled=include_external_source_header)
                    item_text, _ = await rewrite_message_links(item_text, source_id, link_context)
                    captions.append(item_text)
                    target_captions_changed = target_captions_changed or item_text != (item.html_text if item.text or item.caption else "")
                delivery = submission(target_mapping, source_id, msg_ids)
                with use_submission(delivery):
                    if len(group) == 1 and len(album) > 1 and _realtime_needs_reupload(get_msg_type(group[0]), realtime_options):
                        item = group[0]
                        sent = await _send_realtime_media_upload(
                            source_id, chat_id, item, get_msg_type(item), captions[0], reply_to_id, quote_data, realtime_options,
                        )
                        if sent is None and delivery:
                            await delivery.unconfirmed("未收到回执")
                        if sent is not None:
                            await db.save_msg_mapping(source_id, item.message_id, target_id, sent.value,
                                                      sender_identity=sent.sender_identity)
                        continue
                    if any(_realtime_needs_reupload(get_msg_type(item), realtime_options) for item in group):
                        sent = await _send_realtime_media_group_upload(
                            source_id,
                            chat_id,
                            group,
                            captions,
                            reply_to_id,
                            quote_data,
                            realtime_options,
                        )
                        if sent is None:
                            if delivery:
                                await delivery.unconfirmed("未收到回执")
                            continue
                        if delivery and len(sent.value) != len(group):
                            raise RuntimeError("媒体组回执数量不匹配")
                        for original, sent_id in zip(group, sent.value):
                            await db.save_msg_mapping(source_id, original.message_id, target_id, sent_id,
                                                      sender_identity=sent.sender_identity)
                        await db.add_msg_log("SEND_GROUP", f"源频道:{source_id} | 目标频道:{target_id} | 媒体组消息ID:{msg_ids} | 重传成功")
                        continue
                    if reply_to_id or target_captions_changed:
                        reply_parameters = album_reply_parameters(reply_to_id, quote_data)
                        if len(group) > 1:
                            # copyMessages 不支持回复或改写说明；file_id 组发送保留相册结构。
                            media = build_cached_album_media(group, captions)
                            copied_ids = await realtime_sender(execute_with_network_retry)(
                                lambda: state.aiogram_bot.send_media_group(
                                    chat_id=target_id, media=media, reply_parameters=reply_parameters, **thread_kwargs(),
                                ),
                                action_label=f"实时媒体组发送 {group[0].message_id}",
                                log_tag="REALTIME_NETWORK_RETRY",
                            )
                        else:
                            # 类型筛选后只剩一项时，Telegram 不接受单项 sendMediaGroup。
                            copied = await realtime_sender(execute_with_network_retry)(
                                lambda: state.aiogram_bot.copy_message(
                                    chat_id=target_id, from_chat_id=source_id, message_id=group[0].message_id, **thread_kwargs(),
                                    caption=captions[0], parse_mode="HTML", reply_parameters=reply_parameters,
                                ),
                                action_label=f"实时复制 {group[0].message_id}",
                                log_tag="REALTIME_NETWORK_RETRY",
                            )
                            copied_ids = [copied]
                    else:
                        copied_ids = await realtime_sender(execute_with_network_retry)(
                            lambda: state.aiogram_bot.copy_messages(
                                chat_id=target_id, from_chat_id=source_id, message_ids=msg_ids, **thread_kwargs(),
                            ),
                            action_label=f"实时媒体组复制 {group[0].message_id}",
                            log_tag="REALTIME_NETWORK_RETRY",
                        )
                if delivery and len(copied_ids) != len(group):
                    raise RuntimeError("媒体组回执数量不匹配")
                for original, copied in zip(group, copied_ids):
                    await db.save_msg_mapping(source_id, original.message_id, target_id, copied.message_id,
                                              sender_identity=sender_identity(state.aiogram_bot))
                if quote_data and reply_to_id:
                    await db.add_msg_log("QUOTE_GROUP_SEND", f"源频道:{source_id} | 目标频道:{target_id} | 组首消息ID:{group[0].message_id} | 已保留引用回复")
                await db.add_msg_log("SEND_GROUP", f"源频道:{source_id} | 目标频道:{target_id} | 媒体组消息ID:{msg_ids} | 转发成功")
            except SyncDeliveryPendingError:
                await _record_unsent_members(source_id, target_id, msg_ids)
                continue
            except Exception as exc:
                if target_mapping.get("source_topic_id") or target_mapping.get("target_topic_id"):
                    if delivery:
                        await delivery.unconfirmed(type(exc).__name__)
                    await db.add_msg_log("ERROR", f"话题相册发送失败 {source_id} -> {target_id}: {exc}")
                    continue
                await db.add_msg_log("WARN", f"目标频道:{target_id} | 媒体组整组复制失败，已改为逐条复制: {exc}")
                for index, item in enumerate(group):
                    try:
                        item_text = captions[index]

                        kwargs = {"chat_id": target_id, "from_chat_id": source_id, "message_id": item.message_id}
                        if item_text != (item.html_text if item.text or item.caption else ""):
                            kwargs["caption"] = item_text
                            kwargs["parse_mode"] = "HTML"
                        kwargs["reply_parameters"] = album_reply_parameters(reply_to_id, quote_data)
                        copied = await execute_with_network_retry(
                            lambda: state.aiogram_bot.copy_message(**kwargs, **thread_kwargs()),
                            action_label=f"实时媒体组回退逐条复制 {item.message_id}",
                            log_tag="REALTIME_NETWORK_RETRY",
                        )
                        await db.save_msg_mapping(source_id, item.message_id, target_id, copied.message_id,
                                                  sender_identity=sender_identity(state.aiogram_bot))
                        await asyncio.sleep(1)
                    except Exception as item_exc:
                        await db.add_msg_log(
                            "ERROR",
                            f"源频道:{source_id} | 目标频道:{target_id} | 消息ID:{item.message_id} | 媒体组回退逐条发送失败: {item_exc}",
                        )
            finally:
                await finish_saved_messages_operation(saved_operation)


@state.dp.channel_post()
async def handle_new_post(message: Message):
    if state.aiogram_bot is None:
        return

    source_id = message.chat.id
    if _debug_terminal_logs_enabled():
        logger.debug(
            "Bot 收到频道消息 | chat_id=%s chat=%s message_id=%s text=%s",
            source_id,
            get_chat_name(message.chat),
            message.message_id,
            _message_preview(message),
        )

    if any(getattr(message, field, None) for field in (
            "forum_topic_created", "forum_topic_closed", "forum_topic_reopened", "forum_topic_edited",
            "general_forum_topic_hidden", "general_forum_topic_unhidden")):
        return
    target_mappings = await db.get_target_channel_mappings(source_id, source_mode="bot")
    target_mappings = [rule for rule in target_mappings if matches_topic(message, rule.get("source_topic_id", 0))]
    if not target_mappings:
        return

    if get_rich_message(message) is not None:
        await sync_rich_post(message, target_mappings, state.aiogram_bot, state.pyro_user_app)
        return

    chat_name = get_chat_name(message.chat)
    msg_type = get_msg_type(message)

    if not await is_type_allowed(msg_type):
        await db.add_msg_log("DROP_TYPE", f"[{chat_name}] 消息ID:{message.message_id} | 类型:{msg_type} | 已被类型过滤拦截")
        return

    if message.media_group_id:
        await _queue_realtime_media_group(message, source_id, target_mappings, chat_name)
        return
    has_media = msg_type != "text"
    file_name = getattr(getattr(message, msg_type, None), "file_name", "") if msg_type in ["document", "video"] else ""
    text_html = message.html_text if message.text or message.caption else ""
    quote_data = get_quote_payload(message)

    await db.add_msg_log("RECV", f"[{chat_name}] 消息ID:{message.message_id} | 类型:{msg_type}")

    should_skip, new_html = await db.apply_message_filters(text_html, has_media, file_name)
    if should_skip or (not has_media and not new_html.strip()):
        await db.add_msg_log("DROP_REGEX", f"[{chat_name}] 消息ID:{message.message_id} | 已被正则过滤拦截")
        return

    include_external_source_header = _realtime_sync_options(target_mappings[0])["include_external_source_header"]

    for target_mapping in target_mappings:
        async with mapped_turn(target_mapping, source_id, [message.message_id]):
            target_id = target_mapping["target_id"]
            target_type = str(target_mapping.get("target_type", "") or "channel")
            saved_operation = await begin_saved_messages_operation(target_type, target_id)
            delivery = None
            try:
                # 收藏夹目标：chat_id 为当前辅助账号 own id（即时解析），target_id 仍是 DB 键（sentinel）。
                chat_id = await resolve_destination_chat_id(target_type, target_id, state.pyro_user_app)
                realtime_options = _realtime_sync_options(target_mapping)
                link_context = await build_link_rewrite_context(state.aiogram_bot, source_id, target_id)
                target_html, rewrite_count = await rewrite_message_links(new_html, source_id, link_context)

                # 添加外部来源前缀（如果启用）
                if include_external_source_header:
                    target_html = prepend_source_header_html(target_html, message, enabled=True)

                if rewrite_count:
                    await db.add_msg_log("LINK_REWRITE", f"源频道:{source_id} | 目标频道:{target_id} | 消息链接改写:{rewrite_count}处")
                reply_to_id = await resolve_reply_for_forward(source_id, target_id, message.message_id, get_reply_source_msg_id(message, "realtime"))

                delivery = submission(target_mapping, source_id, [message.message_id])
                with use_submission(delivery):
                    sent_id = None
                    actual_sender = sender_identity(state.aiogram_bot)
                    if not has_media and realtime_options["sender"] == "user":
                        sent = await _send_realtime_text_with_identity(chat_id, target_html, reply_to_id, quote_data, realtime_options)
                        sent_id, actual_sender = sent.value, sent.sender_identity
                    elif has_media and _realtime_needs_reupload(msg_type, realtime_options):
                        sent = await _send_realtime_media_upload(
                            source_id,
                            chat_id,
                            message,
                            msg_type,
                            target_html,
                            reply_to_id,
                            quote_data,
                            realtime_options,
                        )
                        if sent is not None:
                            sent_id, actual_sender = sent.value, sent.sender_identity
                    elif target_html != text_html:
                        kwargs = {"chat_id": target_id, "parse_mode": "HTML"}
                        if not has_media:
                            kwargs["text"] = target_html
                        else:
                            kwargs.update({"from_chat_id": source_id, "message_id": message.message_id, "caption": target_html})
                        kwargs["reply_parameters"] = album_reply_parameters(reply_to_id, quote_data)
                        copied = await realtime_sender(execute_with_network_retry)(
                            lambda: state.aiogram_bot.send_message(**kwargs, **thread_kwargs()) if not has_media else state.aiogram_bot.copy_message(**kwargs, **thread_kwargs()),
                            action_label=f"实时消息发送 {message.message_id}",
                            log_tag="REALTIME_NETWORK_RETRY",
                        )
                        sent_id = copied.message_id
                    else:
                        kwargs = {"chat_id": target_id, "from_chat_id": source_id, "message_id": message.message_id}
                        kwargs["reply_parameters"] = album_reply_parameters(reply_to_id, quote_data)
                        copied = await realtime_sender(execute_with_network_retry)(
                            lambda: state.aiogram_bot.copy_message(**kwargs, **thread_kwargs()),
                            action_label=f"实时消息复制 {message.message_id}",
                            log_tag="REALTIME_NETWORK_RETRY",
                        )
                        sent_id = copied.message_id

                if sent_id is None:
                    if delivery:
                        await delivery.unconfirmed("未收到回执")
                    continue
                await db.save_msg_mapping(source_id, message.message_id, target_id, sent_id,
                                          sender_identity=actual_sender)
                if quote_data and reply_to_id:
                    await db.add_msg_log("QUOTE_SEND", f"源频道:{source_id} | 目标频道:{target_id} | 消息ID:{message.message_id} | 已保留引用回复")
                await db.add_msg_log("SEND", f"源频道:{source_id} | 消息ID:{message.message_id} | 目标频道:{target_id} | 新消息ID:{sent_id} | 转发成功")
            except SyncDeliveryPendingError:
                continue
            except Exception as exc:
                if delivery:
                    await delivery.unconfirmed(type(exc).__name__)
                await db.add_msg_log("ERROR", f"消息ID:{message.message_id} | 目标频道:{target_id} | 发送失败: {exc}")
            finally:
                await finish_saved_messages_operation(saved_operation)


async def debug_log_bot_message(message: Message):
    if not _debug_terminal_logs_enabled():
        return

    chat = getattr(message, "chat", None)
    from_user = getattr(message, "from_user", None)
    logger.debug(
        "Bot 收到普通消息 | chat_id=%s chat_type=%s chat=%s from_user=%s message_id=%s text=%s",
        getattr(chat, "id", None),
        getattr(chat, "type", None),
        get_chat_name(chat) if chat is not None else "",
        getattr(from_user, "id", None),
        getattr(message, "message_id", None),
        _message_preview(message),
    )


@state.dp.message()
async def handle_bot_message(message: Message):
    # 群消息走普通 message 更新；私聊继续只记录调试信息。
    await debug_log_bot_message(message)
    if message.chat.type in {"group", "supergroup"}:
        await handle_new_post(message)


@state.dp.edited_message()
async def handle_group_edit(message: Message):
    if message.chat.type in {"group", "supergroup"}:
        await handle_edited_post(message)


@state.dp.edited_channel_post()
async def handle_edited_post(message: Message):
    if state.aiogram_bot is None:
        return

    source_id = message.chat.id
    msg_id = message.message_id
    with topic_scope(Topics(message_topic(message))):
        target_mappings = await db.get_all_target_msg_mappings(source_id, msg_id)
    if not target_mappings:
        return

    if get_rich_message(message) is not None:
        await sync_rich_edit(message, target_mappings, state.aiogram_bot, state.pyro_user_app)
        return

    has_media = get_msg_type(message) != "text"
    should_skip, new_html = await db.apply_message_filters(message.html_text if message.text or message.caption else "", has_media, "")
    if should_skip:
        return

    for row in target_mappings:
        target_id, target_msg_id, target_type, scope = edit_scope(row)
        with scope:
            saved_operation = await begin_saved_messages_operation(target_type, target_id)
            try:
                if saved_operation:
                    target_msg_id = await db.get_target_msg_id(source_id, msg_id, target_id)
                    if target_msg_id is None:
                        continue
                link_context = await build_link_rewrite_context(state.aiogram_bot, source_id, target_id)
                target_html, rewrite_count = await rewrite_message_links(new_html, source_id, link_context)
                chat_id = await resolve_destination_chat_id(target_type, target_id, state.pyro_user_app)
                editor, as_user = await resolve_message_editor(
                    source_id, msg_id, target_id, target_msg_id, target_type,
                    state.aiogram_bot, state.pyro_user_app,
                )
                await edit_realtime_message(
                    editor, chat_id, target_msg_id,
                    target_html, has_media, as_user=as_user,
                )
                if rewrite_count:
                    await db.add_msg_log("LINK_REWRITE", f"源频道:{source_id} | 目标频道:{target_id} | 消息链接改写:{rewrite_count}处")
                await db.add_msg_log("EDIT", f"源消息ID:{msg_id} | 目标频道:{target_id} | 目标消息ID:{target_msg_id} | 编辑成功")
            except Exception as exc:
                await db.add_msg_log(
                    "ERROR",
                    f"源消息ID:{msg_id} | 目标频道:{target_id} | 目标消息ID:{target_msg_id} | 编辑失败: {exc}",
                )
            finally:
                await finish_saved_messages_operation(saved_operation)
