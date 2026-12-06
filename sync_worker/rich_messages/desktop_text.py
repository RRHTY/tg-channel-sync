"""Desktop SerializeRichText 导出节点到 Bot API RichText 的结构化转换。"""
import base64
from urllib.parse import unquote


STYLES = {"bold", "italic", "underline", "strikethrough", "code", "subscript", "superscript", "marked", "spoiler"}


def plain_text(text):
    if isinstance(text, str):
        return text
    if isinstance(text, list):
        return "".join(map(plain_text, text))
    return plain_text(text.get("text", text.get("alternative_text", "")))


def is_empty_text(text):
    if isinstance(text, str):
        return not text
    if isinstance(text, list):
        return all(is_empty_text(item) for item in text)
    return is_empty_text(text["text"]) if "text" in text else text.get("type") == "anchor"


def convert_text(node):
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return [convert_text(child) for child in node]
    kind = node["type"]
    if kind == "empty":
        return ""
    if kind in {"plain", "concat"}:
        return convert_text(node["text"])
    if kind == "math":
        return {"type": "mathematical_expression", "expression": node["source"]}
    if kind == "custom_emoji":
        return {"type": kind, "custom_emoji_id": str(node["document_id"]), "alternative_text": node["text"]}
    if kind == "button":
        return {"type": "button", "button": convert_button(node)}
    if kind in {"inline_image", "diff"} or node.get("unsupported"):
        raise ValueError(f"Desktop 富消息文字类型暂不能保真导入: {kind}")
    if "text" not in node:
        raise ValueError(f"Desktop 富消息文字类型暂不能保真导入: {kind}")
    text = convert_text(node["text"])
    if kind in STYLES:
        return {"type": kind, "text": text}
    if kind == "anchor":
        return {"type": "anchor", "name": node["name"]} if is_empty_text(text) else {"type": "reference", "name": node["name"], "text": text}
    if kind == "text_link":
        href = node["href"]
        return {"type": "anchor_link", "text": text, "anchor_name": unquote(href[1:])} if href.startswith("#") else {"type": "url", "text": text, "url": href}
    if kind == "mention_name":
        return {"type": "url", "text": text, "url": f"tg://user?id={node['user_id']}"}
    if kind == "formatted_date":
        fmt = "r" if node.get("relative") else "".join(flag for key, flag in (
            ("day_of_week", "w"), ("short_date", "d"), ("long_date", "D"),
            ("short_time", "t"), ("long_time", "T"),
        ) if node.get(key))
        return {"type": "date_time", "text": text, "unix_time": int(node["date_unixtime"]), "date_time_format": fmt}
    automatic = {
        "link": ("url", "url"), "email": ("email_address", "email_address"),
        "phone": ("phone_number", "phone_number"), "mention": ("mention", "username"),
        "hashtag": ("hashtag", "hashtag"), "cashtag": ("cashtag", "cashtag"),
        "bot_command": ("bot_command", "bot_command"), "bank_card": ("bank_card_number", "bank_card_number"),
        "ton_address": ("ton_address", "address"),
    }
    if kind in automatic:
        target, field = automatic[kind]
        value = node.get(kind, plain_text(text))
        if kind == "mention":
            value = value.removeprefix("@")
        return {"type": target, "text": text, field: value}
    raise ValueError(f"Desktop 富消息文字类型暂不能保真导入: {kind}")


def convert_button(node):
    action = node["button"]
    kind = action["type"]
    result = {"text": convert_text(node["text"])}
    if node.get("style") not in (None, "default"):
        result["style"] = node["style"]
    if kind == "url":
        result["url"] = action["url"]
    elif kind == "copy_text":
        result["copy_text"] = {"text": action["copy_text"]}
    elif kind == "callback" and not action.get("requires_password"):
        encoded = action["dataBase64"]
        result["callback_data"] = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
    elif kind == "user_profile":
        result["url"] = f"tg://user?id={action['user_id']}"
    elif kind == "web_view":
        result["web_app"] = {"url": action["url"]}
    elif kind in {"switch_inline", "switch_inline_same"}:
        if action.get("same_peer") or kind == "switch_inline_same":
            result["switch_inline_query_current_chat"] = action["query"]
        elif "peer_types" not in action:
            result["switch_inline_query"] = action["query"]
        else:
            peers = set(action["peer_types"])
            if "same_bot_pm" in peers or bool("chat" in peers) != bool("megagroup" in peers):
                raise ValueError("Desktop 富消息按钮的会话类型限制无法由 Bot API 完整表达")
            result["switch_inline_query_chosen_chat"] = {
                "query": action["query"], "allow_user_chats": "pm" in peers,
                "allow_bot_chats": "bot_pm" in peers, "allow_group_chats": "chat" in peers,
                "allow_channel_chats": "broadcast" in peers,
            }
    elif kind == "disabled":
        result["disabled"] = {}
    else:
        raise ValueError(f"Desktop 富消息按钮操作暂不能保真导入: {kind}")
    return result
