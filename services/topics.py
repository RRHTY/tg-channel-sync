"""话题归属与投递上下文。仅保存 ID，不把客户端或群名称传进数据库层。"""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass

GENERAL = 1
MAX_TOPIC_ID = 2**31 - 1


@dataclass(frozen=True, slots=True)
class Topics:
    """来源 0 匹配全部，1 只取主话题。目标 0 保留旧行为，1 明确投递到主话题。"""
    source: int = 0
    target: int = 0

    def __post_init__(self):
        if not all(type(i) is int and 0 <= i <= MAX_TOPIC_ID for i in (self.source, self.target)):
            raise ValueError("话题 ID 必须是有效的正整数")

    @property
    def destination(self) -> int:
        # 旧版发送到论坛的默认位置就是主话题，两者共用去重记录。
        return self.target if self.target > GENERAL else 0

    @property
    def fields(self):
        if not (self.source or self.target):
            return {}
        return {"source_topic_id": self.source, "target_topic_id": self.target}

    @classmethod
    def from_mapping(cls, row):
        return cls(row.get("source_topic_id", 0), row.get("target_topic_id", 0))

    def validate(self, source_type, target_type, same_chat):
        if (self.source and source_type != "channel") or (self.target and target_type != "channel"):
            raise ValueError("只有话题群可以指定话题")
        if same_chat and (not self.source or not self.target or self.source == self.target):
            raise ValueError("来源和接收方不能相同")


_current = ContextVar("delivery_topics", default=Topics())
current_topics = _current.get


@contextmanager
def topic_scope(topics: Topics):
    """在一次历史任务或一条映射内绑定话题。并发任务和上传子任务使用各自的上下文。"""
    token = _current.set(topics)
    try:
        yield
    finally:
        _current.reset(token)


def thread_kwargs():
    tid = current_topics().destination
    return {"message_thread_id": tid} if tid else {}


def raw_reply(reply_id):
    """MTProto 的话题根和回复对象是两个字段，普通回复不能替代话题根。"""
    from pyrogram import raw
    topic = current_topics().destination
    if not (topic or reply_id):
        return None
    return raw.types.InputReplyToMessage(
        reply_to_msg_id=reply_id or topic, top_msg_id=topic if topic and reply_id else None,
    )


def is_forum(chat):
    kind = getattr(chat, "type", None)
    return getattr(chat, "is_forum", None) is True or getattr(kind, "value", kind) == "forum"


def message_topic(message) -> int:
    """Bot API 的普通回复也可能有 thread_id。只有话题消息才使用该字段。"""
    if isinstance(message, dict):
        value = message.get("message_thread_id") or message.get("topic_id")
        return int(value) if str(value).isdecimal() else 0
    if getattr(message, "is_topic_message", None) is True:
        return getattr(message, "message_thread_id", None) or 0
    return GENERAL if is_forum(getattr(message, "chat", None)) else 0


def matches_topic(message, source_topic: int) -> bool:
    if not source_topic:
        return True
    return not getattr(message, "service", None) and message_topic(message) == source_topic


def review_scope(source, target, owner, topics=None):
    topics = topics or current_topics()
    base = (source, target, owner)
    return (*base, topics.source, topics.destination) if topics.source or topics.destination else base


def split_scope(scope):
    source, target, owner, *ids = scope
    return source, target, owner, Topics(*ids)


def mapping_scope(mapping):
    """自动同步逐目标绑定；普通映射不创建话题对象。"""
    if not (mapping.get("source_topic_id") or mapping.get("target_topic_id")):
        return nullcontext()
    return topic_scope(Topics.from_mapping(mapping))


def edit_scope(mapping):
    # 旧版编辑记录是三元组，话题副本在末尾附带接收话题。
    target, message, kind, *topic = mapping
    return target, message, kind, topic_scope(Topics(0, topic[0])) if topic else nullcontext()
