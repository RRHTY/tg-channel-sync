"""原生富消息按钮转换；按钮标题与回调数据分别处理。"""
from .raw_text import field, kind_of, raw_text


def raw_button(button):
    result = {"text": raw_text(field(button, "text"))}
    style = field(button, "style")
    for flag, name in (("bg_primary", "primary"), ("bg_danger", "danger"), ("bg_success", "success"), ("link", "link")):
        if field(style, flag):
            result["style"] = name
    action = field(button, "type")
    kind = kind_of(action)
    if kind == "inlineButtonTypeUrl":
        result["url"] = field(action, "url")
    elif kind == "inlineButtonTypeUserProfile":
        result["url"] = f"tg://user?id={field(action, 'user_id')}"
    elif kind == "inlineButtonTypeWebView":
        result["web_app"] = {"url": field(action, "url")}
    elif kind == "inlineButtonTypeCopy":
        result["copy_text"] = {"text": field(action, "copy_text")}
    elif kind == "inlineButtonTypeDisabled":
        result["disabled"] = {}
    elif kind == "inlineButtonTypeCallback" and not field(action, "requires_password"):
        result["callback_data"] = field(action, "data").decode("utf-8")
    elif kind == "inlineButtonTypeSwitchInline":
        if field(action, "same_peer"):
            result["switch_inline_query_current_chat"] = field(action, "query")
        elif field(action, "peer_types") is None:
            result["switch_inline_query"] = field(action, "query")
        else:
            peers = {kind_of(peer).removeprefix("inlineQueryPeerType") for peer in field(action, "peer_types")}
            if "SameBotPM" in peers or bool("Chat" in peers) != bool("Megagroup" in peers):
                raise ValueError("富消息按钮会话限制无法完整转换")
            result["switch_inline_query_chosen_chat"] = {
                "query": field(action, "query"), "allow_user_chats": "PM" in peers,
                "allow_bot_chats": "BotPM" in peers, "allow_group_chats": "Chat" in peers,
                "allow_channel_chats": "Broadcast" in peers,
            }
    else:
        raise ValueError(f"富消息按钮操作无法保真转换: {kind}")
    return result
