"""实时消息的下载、重传与发送身份选择；不管理事件订阅。"""
import os
from aiogram.types import Message
from pyrogram.enums import ParseMode
import database as db
from app_config import get_config
from services.sync_services import execute_with_network_retry
from services.message_senders import SentResult, sender_identity
from sync_worker.core.media import has_media_spoiler
from sync_worker.core.progress import ProgressFSInputFile
from sync_worker.core.progress import UploadProgressTracker
from sync_worker.core.progress import build_pyro_progress_callback
from sync_worker.core.progress import format_upload_label
from sync_worker.media import prepare_media_for_send
from sync_worker.runtime import TEMP_DIR
from sync_worker.senders import build_bot_media_group
from sync_worker.senders import build_user_media_group
from sync_worker.senders import send_user_media_group
from sync_worker.senders import dynamic_send
from services.topics import thread_kwargs
from sync_worker.runtime.topic_delivery import may_switch_sender, realtime_sender
from sync_worker.senders import resolve_upload_target
from sync_worker.senders import should_fallback_to_user
from telegram_runtime import state
from telegram_runtime.bot_pool import (
    parse_retry_after_seconds,
    should_disable_upload_bot_for_error,
    note_upload_success,
    mark_upload_bot_cooldown,
    disable_upload_bot,
)


def get_chat_name(chat):
    return f"@{chat.username}" if chat.username else (chat.title or str(chat.id))


def get_msg_type(msg: Message) -> str:
    return next((msg_type for msg_type in state.MSG_TYPES if getattr(msg, msg_type, None)), "text")


def _realtime_sync_options(mapping: dict | None = None) -> dict:
    sync_config = get_config().get("sync", {})
    mapping = mapping or {}
    return {
        "sender": "user" if mapping.get("realtime_sender", sync_config.get("realtime_sender")) == "user" else "bot",
        "fallback_to_user": bool(mapping.get("realtime_fallback_to_user", sync_config.get("realtime_fallback_to_user", True))),
        "hash_perturb": bool(mapping.get("realtime_hash_perturb", sync_config.get("realtime_hash_perturb", False))),
        "include_external_source_header": bool(sync_config.get("add_external_source_header", False)),
    }


def _realtime_needs_reupload(msg_type: str, options: dict) -> bool:
    return msg_type in state.REALTIME_REUPLOAD_TYPES and (
        options["sender"] == "user" or (options["hash_perturb"] and msg_type in {"photo", "video"})
    )


def _get_aiogram_media_object(message: Message, msg_type: str):
    media_obj = getattr(message, msg_type, None)
    if msg_type == "photo" and media_obj:
        return media_obj[-1]
    return media_obj


def _build_realtime_download_path(message: Message, msg_type: str) -> str:
    media_obj = _get_aiogram_media_object(message, msg_type)
    original_name = str(getattr(media_obj, "file_name", "") or "").strip()
    base_name, ext = os.path.splitext(original_name)
    if not base_name:
        default_ext = {
            "photo": ".jpg",
            "video": ".mp4",
            "animation": ".mp4",
            "audio": ".mp3",
            "voice": ".ogg",
            "sticker": ".webp",
            "document": "",
        }
        ext = ext or default_ext.get(msg_type, "")
        base_name = f"{msg_type}_{message.message_id}"
    safe_name = "".join("_" if char in '<>:"/\\|?*' else char for char in f"{base_name}{ext}")
    return os.path.join(TEMP_DIR, f"rt_{message.message_id}_{safe_name}")


async def _download_realtime_media(message: Message, msg_type: str) -> str | None:
    media_obj = _get_aiogram_media_object(message, msg_type)
    if media_obj is None:
        return None
    target_path = _build_realtime_download_path(message, msg_type)
    await execute_with_network_retry(
        lambda: state.aiogram_bot.download(media_obj, destination=target_path, timeout=3600),
        action_label=f"实时下载媒体 {message.message_id}",
        log_tag="REALTIME_NETWORK_RETRY",
    )
    return target_path if os.path.exists(target_path) else None


async def _send_realtime_text_with_identity(chat_id, text_html, reply_to_id, quote_data, options):
    sender = options["sender"]
    client = state.aiogram_bot if sender == "bot" else state.pyro_user_app
    if sender == "user" and not getattr(client, "is_initialized", False):
        raise RuntimeError("实时同步使用辅助账号发送前，请先完成辅助账号登录")
    sent = await realtime_sender(execute_with_network_retry)(
        lambda: dynamic_send(
            client,
            "text",
            chat_id,
            None,
            text_html,
            "HTML" if sender == "bot" else ParseMode.HTML,
            reply_to_message_id=reply_to_id,
            quote_data=quote_data if reply_to_id else None,
        ),
        action_label=f"实时文本发送 {chat_id}",
        log_tag="REALTIME_NETWORK_RETRY",
    )
    return SentResult(sent.message_id if sender == "bot" else sent.id, sender_identity(client))


def _realtime_should_fallback_to_user(options: dict) -> bool:
    return should_fallback_to_user(options["sender"], options["fallback_to_user"])


async def _resolve_realtime_upload_target(options: dict, file_sizes: list[int]):
    return await resolve_upload_target(
        options["sender"],
        state.pyro_user_app,
        file_sizes,
        allow_user_fallback=_realtime_should_fallback_to_user(options),
        wait_for_available_bot=not _realtime_should_fallback_to_user(options),
    )


async def _send_realtime_media_via_user(chat_id, msg_type, file_path, text_html, reply_to_id, quote_data, label_prefix, source_item=None):
    if not getattr(state.pyro_user_app, "is_initialized", False):
        raise RuntimeError("实时同步使用辅助账号发送前，请先完成辅助账号登录")
    file_size = os.path.getsize(file_path)
    file_label = format_upload_label(msg_type, file_path)
    tracker = UploadProgressTracker(label_prefix, file_size)
    sent = await realtime_sender(execute_with_network_retry)(
        lambda: dynamic_send(
            state.pyro_user_app,
            msg_type,
            chat_id,
            file_path,
            text_html,
            ParseMode.HTML,
            reply_to_message_id=reply_to_id,
            quote_data=quote_data if reply_to_id else None,
            progress=build_pyro_progress_callback(tracker, file_label, total_bytes=file_size, client=state.pyro_user_app),
            source_item=source_item,
        ),
        action_label=label_prefix,
        log_tag="REALTIME_NETWORK_RETRY",
    )
    return SentResult(sent.id, sender_identity(state.pyro_user_app))


async def _send_realtime_media_group_via_user(chat_id, downloaded_files, captions, reply_to_id, quote_data, action_label, spoiler_flags=None):
    if not getattr(state.pyro_user_app, "is_initialized", False):
        raise RuntimeError("实时同步使用辅助账号发送前，请先完成辅助账号登录")
    total_size = sum(os.path.getsize(path) for _, path, _ in downloaded_files)
    tracker = UploadProgressTracker("实时上传媒体组 [改用辅助账号]", total_size)
    media = build_user_media_group(downloaded_files, captions, {}, spoiler_flags=spoiler_flags)
    kwargs = {"chat_id": chat_id, "media": media}
    if reply_to_id:
        kwargs["reply_to_message_id"] = reply_to_id
    if quote_data and reply_to_id:
        kwargs["quote_text"] = quote_data["text"]
        if quote_data.get("entities"):
            kwargs["quote_entities"] = quote_data["entities"]
    kwargs["progress"] = build_pyro_progress_callback(
        tracker,
        f"实时上传媒体组: {len(downloaded_files)} 项",
        total_bytes=total_size,
        client=state.pyro_user_app,
    )
    sent_msgs = await realtime_sender(execute_with_network_retry)(
        lambda: send_user_media_group(state.pyro_user_app, **kwargs),
        action_label=action_label,
        log_tag="REALTIME_NETWORK_RETRY",
    )
    return SentResult([sent.id for sent in sent_msgs], sender_identity(state.pyro_user_app))


async def _send_realtime_media_upload(source_id, chat_id, message, msg_type, text_html, reply_to_id, quote_data, options):
    file_path = await _download_realtime_media(message, msg_type)
    if not file_path:
        return None
    try:
        file_path = await prepare_media_for_send(file_path, msg_type, message.message_id, options["hash_perturb"])
        file_size = os.path.getsize(file_path)
        upload_target = await _resolve_realtime_upload_target(options, [file_size])
        while True:
            actual_sender = upload_target["sender"]
            client = upload_target["client"]
            if actual_sender == "user":
                return await _send_realtime_media_via_user(
                    chat_id,
                    msg_type,
                    file_path,
                    text_html,
                    reply_to_id,
                    quote_data,
                    f"实时媒体辅助回退 {message.message_id}",
                    source_item=message,
                )

            file_label = format_upload_label(msg_type, file_path)
            tracker = UploadProgressTracker(f"实时上传 [{upload_target['label']}]", file_size)
            media_arg = ProgressFSInputFile(file_path, tracker, file_label)
            try:
                sent = await realtime_sender(execute_with_network_retry)(
                    lambda: dynamic_send(
                        client,
                        msg_type,
                        chat_id,
                        media_arg,
                        text_html,
                        upload_target["parse_mode"],
                        reply_to_message_id=reply_to_id,
                        quote_data=quote_data if reply_to_id else None,
                        source_item=message,
                    ),
                    action_label=f"实时媒体发送 {message.message_id}",
                    log_tag="REALTIME_NETWORK_RETRY",
                )
                await note_upload_success(client, file_size)
                return SentResult(sent.message_id, sender_identity(client))
            except Exception as exc:
                if not may_switch_sender(exc):
                    raise
                retry_after = parse_retry_after_seconds(exc)
                if retry_after is not None:
                    await mark_upload_bot_cooldown(client, retry_after + 1, f"REALTIME 消息ID:{message.message_id}")
                    upload_target = await _resolve_realtime_upload_target(options, [file_size])
                    if upload_target["sender"] == "user":
                        await db.add_msg_log("BOT_FALLBACK", f"实时同步 消息ID:{message.message_id} | Bot 频控，已切换辅助账号重传")
                    continue
                if should_disable_upload_bot_for_error(exc):
                    await disable_upload_bot(client, str(exc))
                    upload_target = await _resolve_realtime_upload_target(options, [file_size])
                    if upload_target["sender"] == "user":
                        await db.add_msg_log("BOT_FALLBACK", f"实时同步 消息ID:{message.message_id} | 当前 Bot 已失效，已切换辅助账号重传")
                    continue
                if _realtime_should_fallback_to_user(options) and getattr(state.pyro_user_app, "is_initialized", False):
                    await db.add_msg_log("BOT_FALLBACK", f"实时同步 消息ID:{message.message_id} | Bot 上传失败，已改用辅助账号重传")
                    return await _send_realtime_media_via_user(
                        chat_id,
                        msg_type,
                        file_path,
                        text_html,
                        reply_to_id,
                        quote_data,
                        f"实时媒体辅助回退 {message.message_id}",
                        source_item=message,
                    )
                raise
    finally:
        try:
            os.remove(file_path)
        except Exception:
            pass


async def _send_realtime_media_group_upload(source_id, chat_id, group, captions, reply_to_id, quote_data, options):
    downloaded_files = []
    try:
        for item in group:
            item_type = get_msg_type(item)
            path = await _download_realtime_media(item, item_type)
            if not path:
                return None
            path = await prepare_media_for_send(path, item_type, item.message_id, options["hash_perturb"])
            downloaded_files.append((item, path, "video" if item_type == "animation" else item_type))
        file_sizes = [os.path.getsize(path) for _, path, _ in downloaded_files]
        upload_target = await _resolve_realtime_upload_target(options, file_sizes)
        while True:
            actual_sender = upload_target["sender"]
            client = upload_target["client"]
            if actual_sender == "user":
                return await _send_realtime_media_group_via_user(
                    chat_id,
                    downloaded_files,
                    captions,
                    reply_to_id,
                    quote_data,
                    f"实时媒体组辅助回退 {group[0].message_id}",
                    spoiler_flags=[has_realtime_media_spoiler(item, get_msg_type(item)) for item in group],
                )

            _, media = build_bot_media_group(downloaded_files, captions, {}, sum(file_sizes), upload_target["label"])
            kwargs = {"chat_id": chat_id, "media": media}
            if reply_to_id:
                kwargs["reply_to_message_id"] = reply_to_id
            try:
                sent_msgs = await realtime_sender(execute_with_network_retry)(
                    lambda: client.send_media_group(**kwargs, **thread_kwargs()),
                    action_label=f"实时媒体组发送 {group[0].message_id}",
                    log_tag="REALTIME_NETWORK_RETRY",
                )
                await note_upload_success(client, sum(file_sizes))
                return SentResult([sent.message_id for sent in sent_msgs], sender_identity(client))
            except Exception as exc:
                if not may_switch_sender(exc):
                    raise
                retry_after = parse_retry_after_seconds(exc)
                if retry_after is not None:
                    await mark_upload_bot_cooldown(client, retry_after + 1, f"REALTIME 组首ID:{group[0].message_id}")
                    upload_target = await _resolve_realtime_upload_target(options, file_sizes)
                    if upload_target["sender"] == "user":
                        await db.add_msg_log("BOT_FALLBACK", f"实时同步 组首ID:{group[0].message_id} | Bot 频控，已切换辅助账号重传")
                    continue
                if should_disable_upload_bot_for_error(exc):
                    await disable_upload_bot(client, str(exc))
                    upload_target = await _resolve_realtime_upload_target(options, file_sizes)
                    if upload_target["sender"] == "user":
                        await db.add_msg_log("BOT_FALLBACK", f"实时同步 组首ID:{group[0].message_id} | 当前 Bot 已失效，已切换辅助账号重传")
                    continue
                if _realtime_should_fallback_to_user(options) and getattr(state.pyro_user_app, "is_initialized", False):
                    await db.add_msg_log("BOT_FALLBACK", f"实时同步 组首ID:{group[0].message_id} | Bot 上传失败，已改用辅助账号重传")
                    return await _send_realtime_media_group_via_user(
                        chat_id,
                        downloaded_files,
                        captions,
                        reply_to_id,
                        quote_data,
                        f"实时媒体组辅助回退 {group[0].message_id}",
                        spoiler_flags=[has_realtime_media_spoiler(item, get_msg_type(item)) for item in group],
                    )
                raise
    finally:
        for _, path, _ in downloaded_files:
            try:
                os.remove(path)
            except Exception:
                pass


def has_realtime_media_spoiler(message, msg_type):
    return has_media_spoiler(message, msg_type, "api")
