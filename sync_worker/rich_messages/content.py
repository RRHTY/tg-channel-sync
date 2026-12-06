"""保留富消息 block 树，只在可见文字上执行规则，不改动文件 ID 或结构字段。"""
from copy import deepcopy

from services.filter_rules import compile_filter_regex


MEDIA_TYPES = {
    "photo": "sync_photo", "video": "sync_video", "animation": "sync_gif",
    "audio": "sync_audio", "voice_note": "sync_voice", "document": "sync_document",
}
TEXT_FIELDS = {"text", "summary", "credit", "expression", "alternative_text"}
CONTENT_FIELDS = {"blocks", "items", "cells", "caption", "buttons", "button"}


def get_rich_message(message):
    value = message.get("rich_message") if isinstance(message, dict) else getattr(message, "rich_message", None)
    if value is None:
        return None
    return value.model_dump(mode="json", exclude_none=True) if hasattr(value, "model_dump") else value


def walk_objects(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_objects(child)


def resolve_rich_references(rich):
    """TL/导出格式共用 #name 链接；完整块树就绪后区分脚注与普通锚点。"""
    names = {obj["name"] for obj in walk_objects(rich) if obj.get("type") == "reference"}
    for obj in walk_objects(rich):
        if obj.get("type") == "anchor_link" and obj["anchor_name"] in names:
            obj["type"] = "reference_link"
            obj["reference_name"] = obj.pop("anchor_name")
    return rich


def _text_leaves(parent, key):
    value = parent[key]
    if isinstance(value, str):
        yield parent, key
    elif isinstance(value, list):
        for index in range(len(value)):
            yield from _text_leaves(value, index)
    elif isinstance(value, dict):
        if value.get("type") == "button":
            yield from _text_leaves(value["button"], "text")
            return
        for field in TEXT_FIELDS:
            if field in value:
                yield from _text_leaves(value, field)


def _text_roots(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in TEXT_FIELDS or (key == "caption" and isinstance(child, (str, list))):
                yield list(_text_leaves(value, key))
            elif key in CONTENT_FIELDS:
                yield from _text_roots(child)
    elif isinstance(value, list):
        for child in value:
            yield from _text_roots(child)


def text_layout(rich):
    """同一段落的嵌套样式拼接；不同段落/单元格以换行分隔。"""
    parts, slots, offset = [], [], 0
    for leaves in _text_roots(rich):
        if parts:
            parts.append("\n")
            offset += 1
        for parent, key in leaves:
            text = parent[key]
            slots.append((parent, key, offset, offset + len(text)))
            parts.append(text)
            offset += len(text)
    return "".join(parts), slots


def rich_plain_text(rich):
    return text_layout(rich)[0]


def rich_type_allowed(rich, settings):
    # 一条富消息是一个原子发送单元；任一内嵌类型被禁用时整条跳过。
    keys = {MEDIA_TYPES[obj["type"]] for obj in walk_objects(rich) if obj.get("type") in MEDIA_TYPES}
    if rich_plain_text(rich).strip() or not keys:
        keys.add("sync_text")
    return all(settings.get(key, "1") != "0" for key in keys)


def rich_has_media(rich):
    return any(obj.get("type") in MEDIA_TYPES for obj in walk_objects(rich))


def _replace_visible_text(rich, regex, replacement):
    text, slots = text_layout(rich)
    # 倒序替换保持原始偏移可用。跨样式匹配把替换文字放在首个命中片段。
    for match in reversed(list(regex.finditer(text))):
        start, end = match.span()
        touched = [slot for slot in slots if slot[2] < end and slot[3] > start]
        if start == end:
            touched = [slot for slot in slots if slot[2] <= start <= slot[3]][:1]
        if not touched:
            continue
        for index, (parent, key, left, right) in enumerate(touched):
            a, b = max(0, start - left), min(right - left, end - left)
            parent[key] = parent[key][:a] + (match.expand(replacement) if index == 0 else "") + parent[key][b:]


def filter_rich_message(rich, rules, *, file_names=()):
    result = deepcopy(rich)
    names = "\n".join([*(str(obj["file_name"]) for obj in walk_objects(result) if obj.get("file_name")), *file_names])
    for _, kind, pattern, replacement, sensitive, enabled, _ in rules:
        if not enabled:
            continue
        regex = compile_filter_regex(pattern, sensitive)
        if kind in {"drop", "skip_media"}:
            if regex.search(rich_plain_text(result)) or (names and regex.search(names)):
                return True, result
        elif kind in {"replace", "replace_text"}:
            _replace_visible_text(result, regex, replacement or "")
    return False, result


async def rewrite_rich_links(rich, source_id, context):
    from services.sync_services import rewrite_message_links
    result = deepcopy(rich)
    count = 0
    for obj in walk_objects(result):
        for key, value in list(obj.items()):
            if key == "url" and isinstance(value, str):
                obj[key], changed = await rewrite_message_links(value, source_id, context)
                count += changed
    for leaves in _text_roots(result):
        for parent, key in leaves:
            parent[key], changed = await rewrite_message_links(parent[key], source_id, context)
            count += changed
    return result, count


def to_input_rich_message(rich):
    """入站媒体是完整对象，出站媒体引用使用同一个 bot 的 file_id。"""
    if not isinstance(rich.get("blocks"), list):
        raise ValueError("富消息需要 rich_message.blocks 结构")
    result = deepcopy(rich)
    for obj in walk_objects(result):
        kind = obj.get("type")
        # MTProto 的视频时长是 double，Bot API 的 InputMedia 使用整数秒。
        if kind in MEDIA_TYPES and isinstance(obj.get("duration"), float):
            obj["duration"] = int(obj["duration"])
        if kind not in MEDIA_TYPES or kind not in obj:
            continue
        media = obj[kind]
        if isinstance(media, list):
            media = media[-1]
        if isinstance(media, dict) and "file_id" in media:
            outgoing = {"type": kind, "media": media["file_id"]}
            for key in ("duration", "width", "height", "title", "performer"):
                if key in media:
                    outgoing[key] = media[key]
            if "has_spoiler" in obj:
                outgoing["has_spoiler"] = obj.pop("has_spoiler")
            obj[kind] = outgoing
    return {key: result[key] for key in ("blocks", "is_rtl", "skip_entity_detection") if key in result}
