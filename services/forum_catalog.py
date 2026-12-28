"""论坛查询只在选择器打开和提交指定话题时触发，投递循环不查话题列表。"""
import asyncio
from collections import OrderedDict
from datetime import datetime
from time import monotonic

from .topics import GENERAL, is_forum

_PAGE_SIZE = 30
_CACHE_TTL = 300
_pages = OrderedDict()


def _account(engine):
    user = getattr(engine, "pyro_user_app", None)
    if user and getattr(user, "is_initialized", False):
        return user
    return None


def _info(topic):
    return {"id": topic.id, "title": topic.title, "closed": bool(getattr(topic, "closed", False)),
            "hidden": bool(getattr(topic, "hidden", False))}


async def _query(user, chat_id, request, **params):
    # Pyrofork 2.3.69 高层方法仍传 channel，当前协议要求 peer。不要全局替换第三方方法。
    peer = await user.resolve_peer(chat_id)
    return await user.invoke(request(peer=peer, **params), sleep_threshold=0)


async def list_topics(engine, chat_id, query="", offset_date=0, offset_id=0, offset_topic=0, refresh=False):
    from pyrogram.raw.functions.messages import GetForumTopics
    user = _account(engine)
    if not user:
        raise ValueError("登录 Telegram 账号后可浏览话题，也可直接填写话题 ID")
    owner = int(user.me.id)
    key = (owner, chat_id, query, offset_date, offset_id, offset_topic)
    cached = _pages.get(key)
    if not refresh and cached and cached[0] > monotonic():
        return cached[1]
    page = await asyncio.wait_for(_query(
        user, chat_id, GetForumTopics, offset_date=offset_date, offset_id=offset_id,
        offset_topic=offset_topic, limit=_PAGE_SIZE, q=query or None,
    ), timeout=12)
    if _account(engine) is not user:
        raise ValueError("辅助账号已变更，请重新选择会话")
    topics = [t for t in page.topics if getattr(t, "title", None)]
    cursor = None
    if topics and (offset_topic or len(page.topics) < getattr(page, "count", _PAGE_SIZE + 1)):
        last = topics[-1]
        # Telegram 默认按最后活跃时间排列，只有 order_by_create_date 时才按创建时间翻页。
        dates = {m.id: m.date for m in page.messages if hasattr(m, "date")}
        stamp = last.date if getattr(page, "order_by_create_date", False) else dates.get(last.top_message, last.date)
        cursor = {"offset_date": int(stamp.timestamp() if isinstance(stamp, datetime) else stamp),
                  "offset_id": last.top_message, "offset_topic": last.id}
        if (cursor["offset_id"], cursor["offset_topic"]) == (offset_id, offset_topic):
            cursor = None
    result = {"topics": [_info(t) for t in topics], "next": cursor}
    _pages[key] = monotonic() + _CACHE_TTL, result
    _pages.move_to_end(key)
    while len(_pages) > 128:
        _pages.popitem(last=False)
    return result


async def validate_topics(engine, topics, source, target, *, bot_only=False, json_source=False):
    """同群跨话题合并为一次查询。返回可信标题，名称不参与查重和投递。"""
    if not (topics.source or topics.target):
        return {}
    from pyrogram.raw.functions.messages import GetForumTopicsByID

    user = _account(engine)
    groups = {}
    for side, chat, topic in (("source", source, topics.source), ("target", target, topics.target)):
        if not topic or (json_source and side == "source"):
            continue
        if not isinstance(chat, int) or not str(chat).startswith("-100"):
            raise ValueError("只有话题群可以指定话题")
        groups.setdefault(chat, []).append((side, topic))
    titles = {}
    for chat, positions in groups.items():
        if user:
            try:
                result = await asyncio.wait_for(_query(
                    user, chat, GetForumTopicsByID, topics=list({tid for _, tid in positions}),
                ), timeout=10)
                available = {t.id: t for t in result.topics if getattr(t, "title", None)}
            except Exception as exc:
                code = getattr(exc, "ID", "") or type(exc).__name__
                if not bot_only or code not in {"CHANNEL_PRIVATE", "PEER_ID_INVALID", "CHANNEL_INVALID"}:
                    raise ValueError(f"无法核实话题，请检查话题群和访问权限（{code}）") from exc
            else:
                for side, tid in positions:
                    item = available.get(tid)
                    if item is None:
                        raise ValueError(f"话题 #{tid} 不存在或已删除")
                    if side == "target" and (item.closed or getattr(item, "hidden", False)):
                        raise ValueError(f"接收话题 #{tid} 已关闭或隐藏")
                    titles[side + "_topic_title"] = item.title
                continue
        # 只有机器人时，Bot API 能检查群类型，但不能枚举话题；实际发送被拒绝时不得改投主话题。
        if not bot_only or not is_forum(await engine.aiogram_bot.get_chat(chat)):
            raise ValueError("请确认会话已启用话题，并检查账号权限")
        for side, tid in positions:
            titles[side + "_topic_title"] = "主话题" if tid == GENERAL else f"#{tid}"
    return titles
