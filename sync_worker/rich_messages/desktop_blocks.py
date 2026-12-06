"""按官方 SerializeRichBlock 字段转换块；不把未知块降级成正文。"""
from .desktop_media import convert_caption, convert_media
from .desktop_text import convert_button, convert_text


def _content_blocks(node, json_dir):
    if node["content"] == "blocks":
        return convert_blocks(node["blocks"], json_dir)
    if node["content"] == "text":
        return [{"type": "paragraph", "text": convert_text(node["text"])}]
    raise ValueError(f"Desktop 富消息内容类型无法导入: {node['content']}")


def _list(node, json_dir):
    ordered = node["kind"] == "ordered"
    if node["kind"] not in {"ordered", "bullet"}:
        raise ValueError(f"Desktop 富消息列表类型无法导入: {node['kind']}")
    step = -1 if node.get("reversed") else 1
    value = node.get("start", len(node["items"]) if step < 0 else 1)
    items = []
    for item in node["items"]:
        converted = {"blocks": _content_blocks(item, json_dir)}
        state = item.get("task_state", "none")
        if state != "none":
            converted.update(has_checkbox=True, is_checked=state == "checked")
        if ordered:
            # Old ordered-list items carry decimal `num`; new items carry value/type.
            label = item.get("value", item.get("num", value))
            try:
                value = int(label)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"Desktop 富消息列表的自定义序号无法保留: {label}") from exc
            converted.update(value=value, type=item.get("item_type", node.get("list_type", "1")))
            value += step
        items.append(converted)
    return {"type": "list", "items": items}


def _table(node):
    cells = []
    for row in node["rows"]:
        converted_row = []
        for cell in row["cells"]:
            result = {key: cell[key] for key in ("colspan", "rowspan", "align") if key in cell}
            result["valign"] = cell["vertical_align"]
            if "text" in cell:
                result["text"] = convert_text(cell["text"])
            if cell.get("header"):
                result["is_header"] = True
            converted_row.append(result)
        cells.append(converted_row)
    return {"type": "table", "cells": cells, "caption": convert_text(node["title"]),
            **{f"is_{key}": node[key] for key in ("bordered", "striped", "compact")}}


def convert_block(node, json_dir):
    kind = node["type"]
    if kind in {"paragraph", "footer", "heading", "code"}:
        result = {"type": "pre" if kind == "code" else kind, "text": convert_text(node["text"])}
        if kind == "heading":
            result["size"] = node["level"]
        if kind == "code":
            result["language"] = node["language"]
        return result
    if kind == "divider":
        return {"type": kind}
    if kind == "anchor":
        return {"type": kind, "name": node["name"]}
    if kind == "math":
        return {"type": "mathematical_expression", "expression": node["formula"]}
    if kind == "list":
        return _list(node, json_dir)
    if kind == "table":
        return _table(node)
    if kind == "details":
        return {"type": kind, "summary": convert_text(node["title"]), "is_open": node["open"],
                "blocks": convert_blocks(node["blocks"], json_dir)}
    if kind == "quote":
        result = {"type": "pullquote" if node["pullquote"] else "blockquote",
                  "credit": convert_text(node["caption"])}
        if node["pullquote"]:
            if node["content"] != "text":
                raise ValueError("Desktop 富消息居中引用含嵌套块，Bot API 无法保留")
            result["text"] = convert_text(node["text"])
        else:
            result["blocks"] = _content_blocks(node, json_dir)
        return result
    if kind in {"photo", "video", "audio", "file"}:
        return convert_media(node, json_dir)
    if kind in {"collage", "slideshow"}:
        return {"type": kind, "blocks": convert_blocks(node["items"], json_dir),
                "caption": convert_caption(node["caption"])}
    if kind in {"map", "input_map"}:
        geo = node["geo"]
        location = {key: geo[key] for key in ("latitude", "longitude")}
        if "accuracy_radius" in geo:
            location["horizontal_accuracy"] = geo["accuracy_radius"]
        return {"type": "map", "location": location,
                **{key: node[key] for key in ("zoom", "width", "height")},
                "caption": convert_caption(node["caption"])}
    if kind == "button_row":
        result = {"type": "buttons", "buttons": [convert_button(button) for button in node["buttons"]]}
        if node["alignment"] != "stretch":
            result["align"] = node["alignment"]
        return result
    raise ValueError(f"Desktop 富消息块类型暂不能保真导入: {kind}")


def convert_blocks(blocks, json_dir):
    return [convert_block(block, json_dir) for block in blocks]
