"""JSON 的 rich_message.blocks 入口，保留结构并沿用发送去重与结果确认。"""
import re

from services.export_paths import resolve_export_path

from aiogram.types import FSInputFile
import database as db
from services.sync_services import execute_with_network_retry, resolve_reply_target, SyncNetworkRetryExhaustedError
from sync_worker.runtime import (
    DeliveryGuard, SyncDeliveryPendingError, SyncMappingPersistenceError,
    record_success, sync_state, update_state_and_check_skip,
)
from .bot_api import send_rich_message
from .content import (
    filter_rich_message, get_rich_message, rich_plain_text, rich_type_allowed,
    rewrite_rich_links, to_input_rich_message, walk_objects, rich_has_media,
)
from .source_header import prepend_rich_source_header
from .desktop_import import normalize_import_rich_message
from .user_sender import prepare_user_rich_message, send_user_rich_message
from .user_copy import UnconfirmedRichCopyError
from .bot_delivery import send_bot_once, UnconfirmedBotRichError, release_rejected_delivery
from services.message_senders import sender_identity as get_sender_identity


def _local_media_files(rich, json_dir):
    paths = {}
    # 检查实际出站形态：原生 file_id/图片尺寸数组会先转为 media，未使用的入站缩略图元数据会去掉。
    for obj in walk_objects(to_input_rich_message(rich)):
        for key in ("media", "thumbnail"):
            if key not in obj or (key == "thumbnail" and obj[key] is None):
                continue
            media = obj[key]
            if not isinstance(media, str) or not media:
                raise ValueError("富消息媒体引用必须为非空字符串")
            if not media.startswith(("https://", "http://")):
                path = resolve_export_path(json_dir, media)
                if path.is_file():
                    paths[media] = path
                elif not re.fullmatch(r'[A-Za-z0-9_-]+', media):
                    # 仅 file_id 可以直接交给 Telegram；不存在的本地路径不能转为服务端文件引用。
                    raise ValueError('富消息本地媒体不存在，请完整导出媒体后重试')
    return paths


async def import_rich_message(msg, *, bot, source_id, target_id, chat_id, sender,
                              force_send, settings, link_context, json_dir,
                              include_external_source_header=False, hash_perturb=False, user=None):
    msg_id = msg.get("id", 0)
    try:
        rich = normalize_import_rich_message(get_rich_message(msg), json_dir)
        if not rich_type_allowed(rich, settings):
            await db.add_msg_log("JSON_DROP_TYPE", f"消息ID:{msg_id} | 富消息内的内容类型已被禁用")
            return "skipped"
        local_files = _local_media_files(rich, json_dir)
        dropped, rich = filter_rich_message(rich, await db.get_all_filter_rules(),
                                            file_names=[path.name for path in local_files.values()])
        if dropped:
            await db.add_msg_log("JSON_DROP_REGEX", f"消息ID:{msg_id} | 富消息已被正则过滤拦截")
            return "skipped"
        if await update_state_and_check_skip(source_id, target_id, msg_id, rich_plain_text(rich)[:50] or "[富消息]", force_send=force_send):
            return "skipped"
        if hash_perturb and rich_has_media(rich):
            raise ValueError("富消息内嵌媒体暂不支持媒体扰动，请关闭媒体扰动后重试")
        rich, _ = await rewrite_rich_links(rich, source_id, link_context)
        rich = prepend_rich_source_header(rich, msg, include_external_source_header)
        outgoing = to_input_rich_message(rich)
        # 本地导出媒体按 JSON 所在目录解析；远端 URL 与已有 file_id 原样复用。
        for obj in walk_objects(outgoing):
            filename = obj.pop("file_name", None) if sender != "user" else obj.get("file_name")
            for key in ("media", "thumbnail"):
                media = obj.get(key)
                if isinstance(media, str) and media in local_files:
                    obj[key] = str(local_files[media]) if sender == "user" else FSInputFile(local_files[media], filename=filename if key == "media" else None)
                elif sender == "user" and isinstance(media, str):
                    if key == "thumbnail":
                        raise ValueError("辅助账号缩略图需要导出目录内的本地文件")
                    if not media.startswith(("https://", "http://")):
                        from pyrogram import utils
                        # 提前转换远端 ID，避免发送层把同名的工作目录文件误当附件上传。
                        obj[key] = utils.get_input_media_from_file_id(media).id
        reply_id = await resolve_reply_target(source_id, target_id, msg.get("reply_to_message_id"), "JSON", msg_id)
        if sender == "user":
            outgoing = await prepare_user_rich_message(user, chat_id, outgoing)
            random_id = user.rnd_id()
            send = lambda: send_user_rich_message(user, chat_id, outgoing, reply_id, random_id=random_id)
        else:
            send = lambda: send_rich_message(bot, chat_id, outgoing, reply_id)
        delivery = DeliveryGuard(source_id, target_id, [msg_id], force_send=force_send)
        try:
            sent = await delivery.send(lambda: send_bot_once(send)) if sender != "user" else await execute_with_network_retry(
                lambda: delivery.send(send), action_label=f"JSON 富消息发送 {msg_id}",
                sync_state=sync_state, log_tag="SYNC_NETWORK_RETRY",
            )
        except UnconfirmedBotRichError as exc:
            await delivery.mark_unconfirmed(str(exc))
            await db.add_msg_log("JSON_SEND_UNMAPPED", f"消息ID:{msg_id} | {exc}")
            raise SyncNetworkRetryExhaustedError(str(exc)) from exc
        except UnconfirmedRichCopyError as exc:
            await delivery.mark_unconfirmed(str(exc))
            await db.add_msg_log("JSON_SEND_UNMAPPED", f"消息ID:{msg_id} | 富消息发送结果待确认，请核对目标")
            return "sent_unmapped"
        except Exception as exc:
            await release_rejected_delivery(delivery, exc)
            raise
        await record_success(source_id, target_id, msg_id, sent.message_id, force_send=force_send,
                             owner_user_id=delivery.owner_user_id,
                             sender_identity=get_sender_identity(user if sender == "user" else bot))
        await db.add_msg_log("JSON_SEND", f"消息ID:{msg_id} | 目标:[{target_id}] 新ID:{sent.message_id} | 富消息发送成功")
        return "sent_mapped"
    except SyncDeliveryPendingError:
        await db.add_msg_log("JSON_SEND_UNMAPPED", f"消息ID:{msg_id} | 富消息发送结果待确认，请核对目标频道")
        return "sent_unmapped"
    except (SyncMappingPersistenceError, SyncNetworkRetryExhaustedError):
        raise
    except Exception as exc:
        await db.add_msg_log("ERROR", f"JSON 富消息发送失败 ID {msg_id}: {exc}")
        return "failed"
