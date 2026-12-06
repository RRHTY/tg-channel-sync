"""Bot API RichText 到 Telegram 官方 Rich HTML；统一转义内容与属性。"""
from html import escape


def tag(tag_name, content="", **attributes):
    attrs = "".join(f' {key.replace("_", "-")}="{escape(str(value), quote=True)}"'
                    for key, value in attributes.items() if value is not None and value is not False)
    return f"<{tag_name}{attrs}>{content}</{tag_name}>"


def render_text(node, *, pre=False):
    if isinstance(node, str):
        escaped = escape(node, quote=False)
        return escaped if pre else escaped.replace("\n", "<br>")
    if isinstance(node, list):
        return "".join(render_text(child, pre=pre) for child in node)
    kind = node["type"]
    if kind == "button":
        return render_button(node["button"])
    if kind == "anchor":
        return tag("a", name=node["name"])
    if kind == "mathematical_expression":
        return tag("tg-math", escape(node["expression"], quote=False))
    if kind == "custom_emoji":
        return tag("tg-emoji", render_text(node.get("alternative_text", ""), pre=pre), emoji_id=node["custom_emoji_id"])
    text = render_text(node["text"], pre=pre)
    styles = {"bold": "b", "italic": "i", "underline": "u", "strikethrough": "s", "spoiler": "tg-spoiler",
              "code": "code", "subscript": "sub", "superscript": "sup", "marked": "mark"}
    if kind in styles:
        return tag(styles[kind], text)
    if kind == "date_time":
        return tag("tg-time", text, unix=node["unix_time"], format=node["date_time_format"])
    if kind == "url":
        return tag("a", text, href=node["url"])
    if kind == "anchor_link":
        return tag("a", text, href="#" + node["anchor_name"])
    if kind == "reference":
        return tag("tg-reference", text, name=node["name"])
    if kind == "reference_link":
        return tag("a", text, href="#" + node["reference_name"])
    if kind == "text_mention":
        return tag("a", text, href=f"tg://user?id={node['user']['id']}")
    entities = {
        "email_address": ("mailto:", "email_address"), "phone_number": ("tel:", "phone_number"),
        "mention": ("https://t.me/", "username"), "ton_address": ("ton://transfer/", "address"),
    }
    if kind in entities:
        prefix, key = entities[kind]
        return tag("a", text, href=prefix + node[key])
    if kind in {"hashtag", "cashtag", "bot_command", "bank_card_number"}:
        # Telegram's parser detects these text entities; no equivalent explicit HTML tag exists.
        return text
    raise ValueError(f"富消息文字类型无法转为 Rich HTML: {kind}")


def render_button(button):
    attrs = {"style": button.get("style")}
    actions = [key for key in button if key not in {"text", "style"}]
    if len(actions) != 1:
        raise ValueError("富消息按钮需要唯一操作")
    kind = actions[0]
    value = button[kind]
    attrs["type"] = kind
    if kind in {"url", "callback_data", "switch_inline_query", "switch_inline_query_current_chat"}:
        attrs[{"url": "url", "callback_data": "data"}.get(kind, "query")] = value
    elif kind in {"web_app", "login_url"}:
        attrs.update(value)
    elif kind == "copy_text":
        attrs["text"] = value["text"]
    elif kind == "switch_inline_query_chosen_chat":
        attrs.update(value)
    elif kind != "disabled":
        raise ValueError(f"富消息按钮操作无法转为 Rich HTML: {kind}")
    return tag("tg-button", render_text(button["text"]), **attrs)
