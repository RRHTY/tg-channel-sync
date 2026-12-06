"""结构化富消息转 Rich HTML，媒体以官方 tg:// 引用和独立附件传给 MTProto。"""
from .content import MEDIA_TYPES, to_input_rich_message
from .html_text import render_text, render_button, tag


def _caption(caption, name="figcaption"):
    if not caption:
        return ""
    content = render_text(caption.get("text", ""))
    if caption.get("credit"):
        content += tag("cite", render_text(caption["credit"]))
    return tag(name, content)


def _list(block, attachments):
    ordered = any("value" in item for item in block["items"])
    items = []
    for item in block["items"]:
        content = '<input type="checkbox"' + (" checked>" if item.get("is_checked") else ">") if item.get("has_checkbox") else ""
        content += _blocks(item["blocks"], attachments)
        items.append(tag("li", content, value=item.get("value"), type=item.get("type")))
    return tag("ol" if ordered else "ul", "".join(items))


def _table(block):
    rows = []
    for row in block["cells"]:
        cells = []
        for cell in row:
            if "text" not in cell:
                continue  # Invisible cells are covered by a preceding rowspan/colspan.
            attrs = {key: cell[key] for key in ("colspan", "rowspan", "align", "valign") if key in cell}
            cells.append(tag("th" if cell.get("is_header") else "td", render_text(cell["text"]), **attrs))
        rows.append(tag("tr", "".join(cells)))
    caption = tag("caption", render_text(block["caption"])) if block.get("caption") else ""
    return tag("table", caption + "".join(rows), **{key: block.get("is_" + key) for key in ("bordered", "striped", "compact")})


def _block(block, attachments):
    kind = block["type"]
    if kind in {"paragraph", "heading", "footer", "pre"}:
        name = {"paragraph": "p", "heading": f"h{block.get('size', 1)}"}.get(kind, kind)
        content = render_text(block["text"], pre=kind == "pre")
        if kind == "pre" and block.get("language"):
            content = tag("code", content, **{"class": "language-" + block["language"]})
        return tag(name, content)
    if kind == "divider":
        return "<hr>"
    if kind == "anchor":
        return tag("a", name=block["name"])
    if kind == "mathematical_expression":
        return tag("tg-math-block", render_text(block["expression"], pre=True))
    if kind == "list":
        return _list(block, attachments)
    if kind == "table":
        return _table(block)
    if kind in {"blockquote", "expandable_blockquote", "pullquote"}:
        content = render_text(block["text"]) if kind == "pullquote" else _blocks(block["blocks"], attachments)
        if block.get("credit"):
            content += tag("cite", render_text(block["credit"]))
        return tag("aside" if kind == "pullquote" else "blockquote", content, expandable=kind == "expandable_blockquote")
    if kind == "details":
        return tag("details", tag("summary", render_text(block["summary"])) + _blocks(block["blocks"], attachments), open=block.get("is_open"))
    if kind in {"collage", "slideshow"}:
        return tag("tg-" + kind, _blocks(block["blocks"], attachments) + _caption(block.get("caption")))
    if kind == "map":
        content = tag("tg-map", lat=block["location"]["latitude"], long=block["location"]["longitude"],
                      **{key: block[key] for key in ("zoom", "width", "height") if key in block})
        return tag("figure", content + _caption(block.get("caption")))
    if kind == "buttons":
        return tag("tg-button-row", "".join(render_button(button) for button in block["buttons"]), align=block.get("align"))
    if kind in MEDIA_TYPES:
        media = block[kind]
        reference = f"media_{len(attachments)}"
        attachments.append({**media, "id": reference, "type": kind})
        scheme = {"animation": "video", "voice_note": "audio"}.get(kind, kind)
        name = {"photo": "img", "document": "tg-document"}.get(scheme, scheme)
        content = tag(name, src=f"tg://{scheme}?id={reference}", tg_spoiler=media.get("has_spoiler"))
        return tag("figure", content + _caption(block.get("caption")))
    raise ValueError(f"富消息块类型无法转为 Rich HTML: {kind}")


def _blocks(blocks, attachments):
    return "".join(_block(block, attachments) for block in blocks)


def render_rich_html(rich):
    """返回 HTML 与 InputMedia 描述列表；调用方负责转换／上传附件。"""
    attachments = []
    html = _blocks(to_input_rich_message(rich)["blocks"], attachments)
    return html, attachments
