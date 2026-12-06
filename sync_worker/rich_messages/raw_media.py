"""把富消息附带的服务器文件引用映射为账号可复用的 InputPhoto/InputDocument。"""
from pyrogram import raw
from .raw_text import field, kind_of, raw_text


def raw_caption(caption):
    return {key: raw_text(field(caption, key)) for key in ("text", "credit") if field(caption, key) is not None}


def raw_media(block, rich):
    kind = kind_of(block)
    photo = kind == "pageBlockPhoto"
    key = "photo_id" if photo else {"pageBlockVideo": "video_id", "pageBlockAudio": "audio_id", "pageBlockDocument": "document_id"}[kind]
    identifier = field(block, key)
    source = next((item for item in field(rich, "photos" if photo else "documents", []) if field(item, "id") == identifier), None)
    if source is None:
        raise ValueError(f"富消息缺少媒体引用: {identifier}")
    attrs = {kind_of(item): item for item in field(source, "attributes", [])}
    target = "photo" if photo else "document"
    if kind == "pageBlockVideo":
        target = "animation" if "documentAttributeAnimated" in attrs else "video"
    if kind == "pageBlockAudio":
        target = "voice_note" if field(attrs.get("documentAttributeAudio"), "voice") else "audio"
    constructor = raw.types.InputPhoto if photo else raw.types.InputDocument
    ref = constructor(**{name: field(source, name) for name in ("id", "access_hash", "file_reference")})
    media = {"type": target, "media": ref}
    if field(block, "spoiler"):
        media["has_spoiler"] = True
    filename = field(attrs.get("documentAttributeFilename"), "file_name")
    if filename:
        media["file_name"] = filename
    av = attrs.get("documentAttributeAudio") or attrs.get("documentAttributeVideo")
    if av:
        for source_name, target_name in (("duration", "duration"), ("w", "width"), ("h", "height"), ("title", "title"), ("performer", "performer")):
            value = field(av, source_name)
            if value is not None:
                media[target_name] = value
    return {"type": target, target: media, "caption": raw_caption(field(block, "caption"))}
