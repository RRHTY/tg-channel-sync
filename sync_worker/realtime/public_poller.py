from __future__ import annotations

import asyncio

import database as db
from app_config import get_config
from services.dialogs import dialog_session
from services.topics import Topics, matches_topic
from sync_worker.runtime.topic_delivery import mapped_turn
from services.sync_services import (
    begin_saved_messages_operation,
    finish_saved_messages_operation,
    resolve_destination_chat_id,
)

PROCESSED_SYNC_RESULTS = {"sent_mapped", "sent_unmapped", "skipped"}


def public_channel_peer(source_ref: str):
    clean_ref = str(source_ref or "").strip()
    if clean_ref.lstrip("-").isdigit():
        return int(clean_ref)
    return f"@{clean_ref.lstrip('@')}"


def public_channel_poll_interval() -> float:
    sync_cfg = get_config().get("sync", {})
    raw_value = sync_cfg.get("public_channel_poll_interval_seconds", sync_cfg.get("default_delay", 15))
    try:
        return max(5.0, float(raw_value or 15))
    except (TypeError, ValueError):
        return 15.0


async def get_public_channel_last_message_id(user_app, source_ref: str) -> int:
    if not getattr(user_app, "is_initialized", False):
        return 0
    async for message in user_app.get_chat_history(public_channel_peer(source_ref), limit=1):
        return int(getattr(message, "id", 0) or 0)
    return 0


async def load_public_channel_new_messages(user_app, source_ref: str, last_message_id: int):
    peer = public_channel_peer(source_ref)
    # 常规轮询仍从最新一条开始，命中断点立刻返回，避免空闲时读满一页。
    recent = []
    async for message in user_app.get_chat_history(peer, limit=100):
        if message.id <= last_message_id:
            break
        recent.append(message)
    if len(recent) < 100:
        return list(reversed(recent))

    # 仅积压超过一页时，从断点向前取最早的 100 条，避免把全部积压消息留在内存。
    page = {}
    async for message in user_app.get_chat_history(
        peer, offset_id=last_message_id + 1, offset=-100, limit=100, reverse=True,
    ):
        if message.id in page:
            break
        if message.id > last_message_id:
            page[message.id] = message
    return [page[key] for key in sorted(page)]


async def _process_public_target(
    bot,
    user_app,
    source_id: int,
    target_mapping: dict,
    message_group: list,
    include_external_source_header: bool,
    source_username_override: str,
):
    from sync_worker.clone.process import sync_media_group, sync_single_message

    target_id = int(target_mapping["target_id"])
    target_type = str(target_mapping.get("target_type", "") or "channel")
    saved_operation = await begin_saved_messages_operation(target_type, target_id)
    try:
        # 收藏夹目标：chat_id 为当前辅助账号 own id（即时解析），target_id 仍是 DB 键（sentinel）。
        chat_id = await resolve_destination_chat_id(target_type, target_id, user_app)
        common_kwargs = {
            "hash_perturb": bool(target_mapping.get("realtime_hash_perturb", False)),
            "clone_fallback_to_user": bool(target_mapping.get("realtime_fallback_to_user", True)),
            "include_external_source_header": include_external_source_header,
            "source_username_override": source_username_override,
        }
        if len(message_group) == 1:
            return await sync_single_message(
                "api", "user", user_app, bot, source_id, target_id, message_group[0], 0.5, False, **common_kwargs,
                chat_id=chat_id,
            )
        return await sync_media_group(
            "api", "user", user_app, bot, source_id, target_id, message_group, 0.5, False, **common_kwargs,
            chat_id=chat_id,
        )
    finally:
        await finish_saved_messages_operation(saved_operation)


async def process_public_channel_mapping_group(bot, user_app, group: dict):
    async with dialog_session(user_app, group.get("dialog_owner")):
        return await _poll_group(bot, user_app, group)


async def _poll_group(bot, user_app, group):
    from sync_worker.clone.process import group_messages
    from sync_worker.runtime import sync_state

    if sync_state.get("is_syncing"):
        return
    source_id = int(group["source_id"])
    source_ref = str(group["source_ref"] or "").lstrip("@")
    last_message_id = int(group.get("last_polled_message_id", 0) or 0)
    messages = await load_public_channel_new_messages(user_app, source_ref, last_message_id)
    if not messages:
        return
    # 公开用户名可能转让。不能将新群的消息按旧规则投递或推进旧群游标。
    if any(getattr(getattr(m, "chat", None), "id", source_id) != source_id for m in messages):
        raise ValueError("轮询来源群 ID 已变更，请重新核对映射")

    # 每个来源轮流处理最多 20 组；页尾未读完的相册留给下一页。
    more = len(messages) == 100
    if more and getattr(messages[-1], "media_group_id", None):
        tail = messages[-1].media_group_id
        while messages and messages[-1].media_group_id == tail:
            messages.pop()
    if not messages:
        return False
    owner = group.get("dialog_owner")
    ignored = set()
    if owner:
        from sync_worker.clone.dialog_history import dialog_message_allowed
        settings = await db.get_all_settings()
        if source_id > 0:
            ignored = await db.get_dialog_output_ids(owner, source_id, messages[0].id, messages[-1].id)
        ignored.update(msg.id for msg in messages if not dialog_message_allowed(msg, source_id, settings))

    sync_cfg = get_config().get("sync", {})
    include_external_source_header = bool(sync_cfg.get("add_external_source_header", False))
    source_username_override = "" if source_ref.lstrip("-").isdigit() else source_ref
    previous_mode = sync_state.get("mode", "")
    sync_state["mode"] = "DIALOG" if owner else "PUBLIC"
    paused_targets = set()
    has_topic_rules = any(rule.get("rule_id") for rule in group["mappings"])
    failed = None
    try:
        for index, message_group in enumerate(group_messages(messages)):
            if index >= 20:
                if failed:
                    raise failed
                return True
            if sync_state.get("is_syncing") or not message_group:
                return
            group_max_id = max(int(getattr(item, "id", 0) or 0) for item in message_group)
            selected = [msg for msg in message_group if msg.id not in ignored] if owner else message_group
            for target_mapping in group["mappings"]:
                target_id = int(target_mapping["target_id"])
                rule_id = target_mapping.get("rule_id")
                position = (target_id, rule_id)
                key = {"rule_id": rule_id, **Topics.from_mapping(target_mapping).fields} if rule_id else {}
                if position in paused_targets:
                    continue
                saved_operation = await begin_saved_messages_operation(target_mapping.get("target_type"), target_id)
                try:
                    if saved_operation:
                        client_owner = int(getattr(getattr(user_app, "me", None), "id", 0) or 0)
                        mapping_owner = int(target_mapping.get("owner_user_id", 0) or 0)
                        current_owner = db.get_mapping_owner_id(target_id)
                        if (
                            not getattr(user_app, "is_initialized", False)
                            or client_owner <= 0
                            or client_owner != current_owner
                            or client_owner != mapping_owner
                        ):
                            raise ValueError("收藏夹轮询账号已变更或未完成登录，请重新获取当前账号的映射")
                    if not await db.is_channel_mapping_enabled(source_id, target_id, **key):
                        paused_targets.add(position)
                        continue
                    if group_max_id <= int(target_mapping.get("last_polled_message_id", last_message_id)):
                        continue
                    # 即使不匹配本话题也要推进本规则断点，否则会无限读取同一页。
                    result = "skipped"
                    topic = target_mapping.get("source_topic_id", 0)
                    if selected and matches_topic(selected[0], topic):
                        async with mapped_turn(target_mapping, source_id, (m.id for m in selected)):
                            result = await _process_public_target(
                                bot, user_app, source_id, target_mapping, selected,
                                include_external_source_header, source_username_override,
                            )
                    if result not in PROCESSED_SYNC_RESULTS:
                        raise RuntimeError(
                            f"轮询消息处理未完成: source={source_id} target={target_id} group_max_id={group_max_id} result={result}"
                        )
                    await db.update_public_user_poll_position(source_id, source_ref, group_max_id,
                                                              target_id=target_id, **key)
                except Exception as exc:
                    if not has_topic_rules:
                        raise
                    # 失败的话题保留原断点，允许其他目标继续消费本页。
                    paused_targets.add(position)
                    failed = failed or exc
                finally:
                    await finish_saved_messages_operation(saved_operation)
        if failed:
            raise failed
        return more and not paused_targets
    finally:
        sync_state["mode"] = previous_mode


async def poll_public_user_channel_mappings(bot_factory, user_factory):
    while True:
        interval = public_channel_poll_interval()
        try:
            user_app = user_factory()
            if not getattr(user_app, "is_initialized", False):
                await asyncio.sleep(interval)
                continue
            backlog = False
            for group in await db.get_public_user_mapping_groups():
                try:
                    if await process_public_channel_mapping_group(bot_factory(), user_app, group):
                        backlog = True
                except Exception as exc:
                    await db.add_sys_log("WARNING", f"会话轮询失败 {group.get('source_ref', '')}: {exc}")
            await asyncio.sleep(0 if backlog else interval)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await db.add_sys_log("WARNING", f"公开频道轮询任务异常: {exc}")
            await asyncio.sleep(interval)
