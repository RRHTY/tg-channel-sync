"""频道映射接口；解析来源与保存映射的规则保持一致。"""
import asyncio
from typing import Annotated, Literal
from pydantic import BaseModel
from pydantic import Field
from fastapi import Form
import database as db
from services.forum_catalog import list_topics, validate_topics
from services.topics import Topics, is_forum
from services.channel_mapping_sources import resolve_mapping_source
from services.dialogs import dialog_owner, resolve_dialog
from services.sync_services import SAVED_MESSAGES_TARGET_ID
from services.sync_services import format_channel_check_error
from services.sync_services import resolve_chat_id
from fastapi import APIRouter
from web import runtime

router = APIRouter()
_rule_changes = asyncio.Lock()


@router.get("/api/forum_topics")
async def forum_topics(chat_id: int, q: str = "", offset_date: int = 0, offset_id: int = 0,
                       offset_topic: int = 0, refresh: bool = False):
    if not str(chat_id).startswith("-100") or len(q) > 128 or min(offset_date, offset_id, offset_topic) < 0:
        return {"status": "error", "message": "话题查询参数无效"}
    try:
        result = await list_topics(runtime._get_loaded_or_patched_bot_engine(), chat_id, q.strip(),
                                   offset_date, offset_id, offset_topic, refresh)
        return {"status": "success", **result}
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    except Exception as exc:
        return {"status": "error", "message": f"获取话题失败（{getattr(exc, 'ID', '') or type(exc).__name__}）"}



@router.get("/api/chat_title")
async def chat_title(ref: str, kind: Literal["channel", "private"] = "channel"):
    """只在面板输入后按需查名称。查不到时仍可照常填写和提交。"""
    engine = runtime._get_loaded_or_patched_bot_engine()
    user = getattr(engine, "pyro_user_app", None)
    bot = getattr(engine, "aiogram_bot", None)
    peer = ref.strip()
    if peer.lstrip("-").isdigit():
        peer = int(peer)
        if (kind == "private" and peer <= 0) or (kind == "channel" and peer >= -1):
            return {"title": ""}
    else:
        from services.sync_services import normalize_channel_username
        name = normalize_channel_username(peer)
        if not name:
            return {"title": ""}
        peer = "@" + name
    clients = [user] if kind == "private" else [bot, user]
    for client in clients:
        if client is None or (client is user and not getattr(user, "is_initialized", False)):
            continue
        try:
            chat = await asyncio.wait_for(client.get_chat(peer), 3)
            if (kind == "private") != (chat.id > 0):
                return {"title": ""}
            return {"title": chat.title or chat.first_name or chat.username or "", "id": str(chat.id), "is_forum": is_forum(chat),
                    "username": str(getattr(chat, "username", "") or "")}
        except Exception:
            continue
    return {"title": ""}


@router.get("/api/mappings")
async def get_mappings():
    mappings = [
        {
            "source_id": row[0],
            "source_type": ("saved" if row[0] == row[12] else "private") if row[12] and row[0] > 0 else "channel",
            "target_id": row[1],
            **({"rule_id": row[13], "source_topic_id": row[14], "target_topic_id": row[15],
                "source_topic_title": row[16], "target_topic_title": row[17]} if len(row) >= 18 else {}),
            "realtime_sender": row[2] or "bot",
            "realtime_fallback_to_user": bool(row[3]),
            "realtime_hash_perturb": bool(row[4]),
            "source_mode": row[5] or "bot",
            "source_ref": row[6] or "",
            "last_polled_message_id": int(row[7] or 0),
            "target_type": row[8] or "channel",
            "enabled": bool(row[9]),
            "source_title": row[10] or row[6] or str(row[0]),
            "target_title": row[11] or ("收藏夹" if row[8] == "saved" else str(row[1])),
        }
        for row in await db.get_all_channel_mappings()
        if not row[12] or row[12] == db.get_mapping_owner_id(-1)
    ]
    grouped = {}
    for item in mappings:
        target_id = item["target_id"]
        grouped.setdefault(target_id, []).append(item)
    grouped_mappings = [
        {"target_id": target_id, "sources": sorted(sources, key=lambda item: item["source_id"])}
        for target_id, sources in sorted(grouped.items(), key=lambda pair: pair[0])
    ]
    return {"mappings": mappings, "grouped_mappings": grouped_mappings}


@router.post("/api/mappings")
async def add_mapping(
    source_id: str = Form(""),
    target_id: str = Form(""),
    realtime_sender: str = Form("bot"),
    realtime_fallback_to_user: str = Form("1"),
    realtime_hash_perturb: str = Form("0"),
    target_type: str = Form("channel"),
    source_type: Annotated[Literal["channel", "saved", "private"], Form()] = "channel",
    source_topic_id: Annotated[int, Form()] = 0,
    target_topic_id: Annotated[int, Form()] = 0,
):
    try:
        if target_type not in ("channel", "private", "saved"):
            raise ValueError("发送身份或目标类型无效")
        loaded_bot_engine = runtime._get_loaded_or_patched_bot_engine()
        if loaded_bot_engine is None:
            if runtime._bot_is_initializing():
                return {"status": "error", "message": "Bot 初始化中，请稍后重试"}
            loaded_bot_engine = await runtime._ensure_bot_engine_loaded()
        if loaded_bot_engine.aiogram_bot is None and runtime._bot_is_initializing():
            return {"status": "error", "message": "Bot 初始化中，请稍后重试"}
        is_saved_target = str(target_type or "").strip() == "saved"
        allow_public_user_fallback = realtime_fallback_to_user == "1"
        user_app = getattr(loaded_bot_engine, "pyro_user_app", None)
        owner = 0
        source_name = target_name = ""
        if source_type != "channel" or target_type == "private":
            owner = dialog_owner(user_app)
            if source_type == "channel":
                src = await resolve_chat_id(user_app, source_id)
            else:
                src, source_name = await resolve_dialog(user_app, source_type, source_id)
            source_mode, source_ref = "public_user", str(src)
        else:
            src, source_mode, source_ref = await resolve_mapping_source(
                loaded_bot_engine, source_id, allow_public_user_fallback=allow_public_user_fallback,
            )
        if source_type == "channel" and src >= -1:
            raise ValueError("请在来源类型中选择私聊或收藏夹")
        if is_saved_target:
            # 收藏夹目标：Bot 无法发送到 Saved Messages，恒定由辅助账号(user)发送。
            # target_id 存 sentinel 占位值（账号无关、跨重登录稳定），发送时再即时解析当前 own id。
            user_app = getattr(loaded_bot_engine, "pyro_user_app", None)
            if user_app is None or not getattr(user_app, "is_initialized", False):
                message = "收藏夹目标需要先完成辅助账号登录"
                await db.add_sys_log("WARNING", f"添加频道映射失败: {message} ({src} -> 收藏夹)")
                return {"status": "error", "message": message}
            tgt = SAVED_MESSAGES_TARGET_ID
            mapping_sender = "user"
        elif target_type == "private":
            tgt, target_name = await resolve_dialog(user_app, target_type, target_id)
            mapping_sender = "user"
        else:
            tgt = await resolve_chat_id(loaded_bot_engine.aiogram_bot, target_id)
            if tgt >= -1:
                raise ValueError("请在接收类型中选择私聊或收藏夹")
            mapping_sender = "user" if source_mode == "public_user" else realtime_sender
        topics = Topics(source_topic_id, target_topic_id)
        topics.validate(source_type, target_type, src == tgt or (source_type == "saved" and is_saved_target))
        titles = await validate_topics(loaded_bot_engine, topics, src, tgt, bot_only=source_mode == "bot")
        last_polled_message_id = 0
        if source_mode == "public_user":
            last_polled_message_id = await loaded_bot_engine.get_public_channel_last_message_id(source_ref)
        if owner and (user_app is not loaded_bot_engine.pyro_user_app or dialog_owner(user_app) != owner):
            raise ValueError("辅助账号已变更，请重新选择会话")
        async def title_for(client, chat_id):
            try:
                chat = await asyncio.wait_for(client.get_chat(chat_id), 3)
                return str(getattr(chat, "title", None) or getattr(chat, "first_name", None) or "")
            except Exception:
                return ""
        source_title, target_title = await asyncio.gather(
            asyncio.sleep(0, result=source_name) if source_name else title_for(
                user_app if source_mode == "public_user" else loaded_bot_engine.aiogram_bot, src),
            asyncio.sleep(0, result=target_name or "收藏夹") if target_name or is_saved_target
            else title_for(loaded_bot_engine.aiogram_bot, tgt),
        )
        # 频道解析和网络查询在锁外，检查和保存放在同一临界区，防止并发新增形成环路。
        async with _rule_changes:
            if await db.has_channel_mapping(src, tgt, **topics.fields):
                return {"status": "error", "message": "该频道映射已存在，请先删除后重新添加"}
            if await db.would_create_channel_mapping_cycle(src, tgt, dialog_owner=owner, **topics.fields):
                return {"status": "error", "message": "该映射会形成循环同步，已拒绝保存"}
            saved_id = await db.add_channel_mapping(
                src,
                tgt,
                realtime_sender=mapping_sender,
                realtime_fallback_to_user=realtime_fallback_to_user == "1",
                realtime_hash_perturb=realtime_hash_perturb == "1" and not owner,
                source_mode=source_mode,
                source_ref=source_ref,
                last_polled_message_id=last_polled_message_id,
                target_type=target_type, dialog_owner=owner, **topics.fields, **titles,
            )
            await db.update_channel_mapping(src, tgt, source_title=source_title, target_title=target_title,
                                            **({"rule_id": saved_id} if topics.fields else {}))
        if source_mode == "public_user":
            runtime._ensure_public_channel_polling(loaded_bot_engine)
        mode_label = source_name or (f"public:@{source_ref}" if source_mode == "public_user" and not owner else str(src))
        target_label = "收藏夹" if is_saved_target else str(tgt)
        await db.add_sys_log("INFO", f"添加频道映射: {mode_label} -> {target_label}")
        return {"status": "success", "message": "映射规则添加成功"}
    except Exception as exc:
        message = format_channel_check_error(exc)
        await db.add_sys_log("WARNING", f"添加频道映射失败: {message}")
        return {"status": "error", "message": message}


@router.delete("/api/mappings/{source_id}")
async def delete_mapping(source_id: int, target_id: int | None = None, rule_id: int | None = None):
    if rule_id is not None and target_id is None:
        return {"status": "error", "message": "请指定接收方"}
    await db.delete_channel_mapping(source_id, target_id=target_id, **({"rule_id": rule_id} if rule_id else {}))
    return {"status": "success", "message": "规则已删除"}


class MappingUpdate(BaseModel):
    model_config = {"extra": "forbid"}
    source_topic_id: int | None = Field(None, ge=0, le=2147483647)
    target_topic_id: int | None = Field(None, ge=0, le=2147483647)
    enabled: bool | None = None
    realtime_sender: Literal["bot", "user"] | None = None
    realtime_fallback_to_user: bool | None = None
    realtime_hash_perturb: bool | None = None
    source_title: str | None = Field(None, max_length=100)
    target_title: str | None = Field(None, max_length=100)


@router.patch("/api/mappings/{source_id}/{target_id}")
async def update_mapping(source_id: int, target_id: int, payload: MappingUpdate, rule_id: int | None = None):
    row = next((r for r in await db.get_all_channel_mappings()
                if r[0] == source_id and r[1] == target_id
                and (not r[12] or r[12] == db.get_mapping_owner_id(-1))
                and (r[13] == rule_id if rule_id is not None else not any(r[14:16]))), None)
    if row is None:
        return {"status": "error", "message": "映射不存在，请刷新列表"}
    changes = payload.model_dump(exclude_none=True)
    if row[5] == "public_user" or row[8] == "saved":
        changes["realtime_sender"] = "user"
    previous = Topics(*row[14:16])
    topics = Topics(changes.pop("source_topic_id", previous.source), changes.pop("target_topic_id", previous.target))
    try:
        if topics == previous:
            await db.update_channel_mapping(source_id, target_id, rule_id=rule_id, **changes)
        else:
            if not rule_id or (previous.target and not topics.target):
                raise ValueError("请选择接收话题")
            topics.validate("channel" if source_id < -1 else "private", row[8], source_id == target_id)
            engine = runtime._get_loaded_or_patched_bot_engine()
            titles = await validate_topics(engine, topics, source_id, target_id, bot_only=row[5] == "bot")
            cursor = None
            if row[5] == "public_user":
                cursor = await engine.get_public_channel_last_message_id(row[6])
            async with _rule_changes:
                check = dict(exclude_id=rule_id, **topics.fields)
                if await db.has_channel_mapping(source_id, target_id, **check):
                    raise ValueError("该频道映射已存在，请先删除后重新添加")
                if await db.would_create_channel_mapping_cycle(source_id, target_id, dialog_owner=row[12], **check):
                    raise ValueError("该映射会形成循环同步，已拒绝保存")
                await db.update_channel_mapping(
                    source_id, target_id, rule_id=rule_id, topics=topics, new_cursor=cursor,
                    source_topic_title=titles.get("source_topic_title", ""),
                    target_topic_title=titles.get("target_topic_title", ""), **changes,
                )
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    except Exception as exc:
        return {"status": "error", "message": format_channel_check_error(exc)}
    return {"status": "success", "message": "映射已更新"}
