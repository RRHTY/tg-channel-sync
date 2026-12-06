"""MTProto RichText 的字段读取与转换，同时兼容 SDK 类型和最小协议类型。"""
from urllib.parse import unquote
from .desktop_text import plain_text, is_empty_text


def field(obj, name, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def kind_of(obj):
    name = field(obj, "_", field(obj, "QUALNAME", type(obj).__name__)).split(".")[-1]
    return name[:1].lower() + name[1:]


def raw_text(node):
    kind = kind_of(node)
    if kind == "textEmpty":
        return ""
    if kind == "textPlain":
        return field(node, "text")
    if kind == "textConcat":
        return [raw_text(item) for item in field(node, "texts")]
    if kind == "textCustomEmoji":
        return {"type": "custom_emoji", "custom_emoji_id": str(field(node, "document_id")), "alternative_text": field(node, "alt")}
    if kind == "textMath":
        return {"type": "mathematical_expression", "expression": field(node, "source")}
    if kind == "textButton":
        from .raw_buttons import raw_button
        return {"type": "button", "button": raw_button(node)}
    if kind in {"textImage", "textDiff"}:
        raise ValueError(f"富消息内联结构无法保真转换: {kind}")
    child = field(node, "text")
    if child is None:
        raise ValueError(f"富消息文字类型无法转换: {kind}")
    text = raw_text(child)
    styles = {"textBold": "bold", "textItalic": "italic", "textUnderline": "underline", "textStrike": "strikethrough",
              "textFixed": "code", "textSubscript": "subscript", "textSuperscript": "superscript", "textMarked": "marked", "textSpoiler": "spoiler"}
    if kind in styles:
        return {"type": styles[kind], "text": text}
    if kind == "textUrl":
        url = field(node, "url")
        return {"type": "anchor_link", "text": text, "anchor_name": unquote(url[1:])} if url.startswith("#") else {"type": "url", "text": text, "url": url}
    if kind == "textAnchor":
        return {"type": "anchor", "name": field(node, "name")} if is_empty_text(text) else {"type": "reference", "name": field(node, "name"), "text": text}
    if kind == "textMentionName":
        return {"type": "url", "text": text, "url": f"tg://user?id={field(node, 'user_id')}"}
    if kind == "textDate":
        fmt = "r" if field(node, "relative") else "".join(flag for key, flag in (
            ("day_of_week", "w"), ("short_date", "d"), ("long_date", "D"), ("short_time", "t"), ("long_time", "T"),
        ) if field(node, key))
        return {"type": "date_time", "text": text, "unix_time": field(node, "date"), "date_time_format": fmt}
    types = {"textEmail": ("email_address", "email_address", "email"), "textPhone": ("phone_number", "phone_number", "phone"),
             "textMention": ("mention", "username", None), "textHashtag": ("hashtag", "hashtag", None),
             "textBotCommand": ("bot_command", "bot_command", None), "textCashtag": ("cashtag", "cashtag", None),
             "textAutoUrl": ("url", "url", None), "textAutoEmail": ("email_address", "email_address", None),
             "textAutoPhone": ("phone_number", "phone_number", None), "textBankCard": ("bank_card_number", "bank_card_number", None),
             "textTonAddress": ("ton_address", "address", None)}
    if kind in types:
        target, key, source = types[kind]
        value = field(node, source) if source else plain_text(text)
        return {"type": target, "text": text, key: value.removeprefix("@") if kind == "textMention" else value}
    raise ValueError(f"富消息文字类型无法转换: {kind}")
