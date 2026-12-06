"""Desktop 富消息附件：解析已导出的本地文件，保留媒体种类与说明。"""
from services.export_paths import resolve_export_path

from .desktop_text import convert_text


def convert_caption(node):
    return {key: convert_text(node[key]) for key in ("text", "credit") if key in node}


def _exported_file(node, key, json_dir):
    value = node.get(key)
    if not value or not resolve_export_path(json_dir, value).is_file():
        reason = node.get(f"{key}_skip_reason", "本地文件不存在")
        raise ValueError(f"Desktop 富消息媒体未完整导出: {value or key} ({reason})")
    return value


def convert_media(node, json_dir):
    kind = node["type"]
    media_type = node.get("media_type")
    if kind == "photo":
        target = "photo"
    elif kind == "file":
        target = "document"
    elif kind == "video":
        target = "animation" if media_type == "animation" else "video"
    else:
        target = "voice_note" if media_type == "voice_message" else "audio"
    if kind != "file" and media_type in {"sticker", "video_message"}:
        raise ValueError(f"Desktop 富消息内嵌媒体类型暂不能保真导入: {media_type}")
    media = {"type": target, "media": _exported_file(node, "photo" if kind == "photo" else "file", json_dir)}
    if node.get("file_name"):
        media["file_name"] = node["file_name"]  # 原文件名用于过滤和上传；导出路径可能被 Desktop 重命名。
    if target in {"photo", "video", "animation"} and node.get("spoiler"):
        media["has_spoiler"] = True
    if target in {"video", "animation", "audio", "voice_note"} and "duration_seconds" in node:
        media["duration"] = node["duration_seconds"]
    if target in {"video", "animation"}:
        media.update({key: node[key] for key in ("width", "height") if key in node})
    if target == "audio":
        media.update({key: node[key] for key in ("title", "performer") if key in node})
    if target in {"video", "animation", "audio", "document"} and node.get("thumbnail"):
        media["thumbnail"] = _exported_file(node, "thumbnail", json_dir)
    # Telegram may otherwise detect a picture/video in a general-file block as another media kind.
    if target == "document":
        media["disable_content_type_detection"] = True
    result = {"type": target, target: media}
    if "caption" in node:
        result["caption"] = convert_caption(node["caption"])
    return result
