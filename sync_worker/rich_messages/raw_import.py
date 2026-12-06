"""原生 RichMessage 到公共块模型，供账号历史过滤、改写和结构化发送共用。"""
from .raw_text import field, kind_of, raw_text
from .raw_media import raw_caption, raw_media
from .raw_buttons import raw_button
from .content import resolve_rich_references


def _list(block, rich):
    ordered = kind_of(block) == "pageBlockOrderedList"
    value = field(block, "start") or (len(field(block, "items")) if field(block, "reversed") else 1)
    items = []
    for item in field(block, "items"):
        content = field(item, "blocks")
        result = {"blocks": _blocks(content, rich) if content is not None else [{"type": "paragraph", "text": raw_text(field(item, "text"))}]}
        if field(item, "checkbox"):
            result.update(has_checkbox=True, is_checked=bool(field(item, "checked")))
        if ordered:
            label = field(item, "value")
            value = int(label if label is not None else field(item, "num") or value)
            result.update(value=value, type=field(item, "type") or field(block, "type") or "1")
            value += -1 if field(block, "reversed") else 1
        items.append(result)
    return {"type": "list", "items": items}


def _table(block):
    rows = []
    for row in field(block, "rows"):
        cells = []
        for cell in field(row, "cells"):
            result = {"align": "right" if field(cell, "align_right") else "center" if field(cell, "align_center") else "left",
                      "valign": "bottom" if field(cell, "valign_bottom") else "middle" if field(cell, "valign_middle") else "top"}
            if field(cell, "text") is not None:
                result["text"] = raw_text(field(cell, "text"))
            for old, new in (("header", "is_header"), ("colspan", "colspan"), ("rowspan", "rowspan")):
                if field(cell, old) is not None:
                    result[new] = field(cell, old)
            cells.append(result)
        rows.append(cells)
    return {"type": "table", "cells": rows, "caption": raw_text(field(block, "title")),
            **{"is_" + key: bool(field(block, key)) for key in ("bordered", "striped", "compact")}}


def _block(block, rich):
    kind = kind_of(block)
    if kind.startswith("pageBlockHeading"):
        return {"type": "heading", "size": int(kind[-1]), "text": raw_text(field(block, "text"))}
    headings = {"pageBlockTitle": 1, "pageBlockHeader": 2, "pageBlockSubheader": 3, "pageBlockSubtitle": 4, "pageBlockKicker": 6}
    if kind in headings:
        return {"type": "heading", "size": headings[kind], "text": raw_text(field(block, "text"))}
    if kind in {"pageBlockParagraph", "pageBlockFooter", "pageBlockPreformatted"}:
        result = {"type": {"pageBlockParagraph": "paragraph", "pageBlockFooter": "footer", "pageBlockPreformatted": "pre"}[kind], "text": raw_text(field(block, "text"))}
        if kind == "pageBlockPreformatted":
            result["language"] = field(block, "language")
        return result
    if kind == "pageBlockDivider":
        return {"type": "divider"}
    if kind == "pageBlockAnchor":
        return {"type": "anchor", "name": field(block, "name")}
    if kind == "pageBlockMath":
        return {"type": "mathematical_expression", "expression": field(block, "source")}
    if kind in {"pageBlockList", "pageBlockOrderedList"}:
        return _list(block, rich)
    if kind == "pageBlockTable":
        return _table(block)
    if kind == "pageBlockDetails":
        return {"type": "details", "summary": raw_text(field(block, "title")), "is_open": bool(field(block, "open")), "blocks": _blocks(field(block, "blocks"), rich)}
    if kind in {"pageBlockBlockquote", "pageBlockBlockquoteBlocks", "pageBlockPullquote"}:
        result = {"type": "pullquote" if kind == "pageBlockPullquote" else "expandable_blockquote" if field(block, "collapsed") else "blockquote", "credit": raw_text(field(block, "caption"))}
        if kind == "pageBlockPullquote":
            result["text"] = raw_text(field(block, "text"))
        else:
            result["blocks"] = _blocks(field(block, "blocks"), rich) if kind.endswith("Blocks") else [{"type": "paragraph", "text": raw_text(field(block, "text"))}]
        return result
    if kind in {"pageBlockPhoto", "pageBlockVideo", "pageBlockAudio", "pageBlockDocument"}:
        return raw_media(block, rich)
    if kind in {"pageBlockCollage", "pageBlockSlideshow"}:
        return {"type": "collage" if kind == "pageBlockCollage" else "slideshow", "blocks": _blocks(field(block, "items"), rich), "caption": raw_caption(field(block, "caption"))}
    if kind in {"pageBlockMap", "inputPageBlockMap"}:
        geo = field(block, "geo")
        return {"type": "map", "location": {"latitude": field(geo, "lat"), "longitude": field(geo, "long")},
                "zoom": field(block, "zoom"), "width": field(block, "w"), "height": field(block, "h"), "caption": raw_caption(field(block, "caption"))}
    if kind == "pageBlockButtonRow":
        result = {"type": "buttons", "buttons": [raw_button(button) for button in field(block, "buttons")]}
        for align in ("left", "center", "right"):
            if field(block, "align_" + align):
                result["align"] = align
        return result
    raise ValueError(f"富消息块类型无法保真转换: {kind}")


def _blocks(blocks, rich):
    return [_block(block, rich) for block in blocks]


def raw_rich_message(rich):
    if field(rich, "part"):
        raise ValueError("取得的富消息仍是不完整片段，不能作为完整消息发送")
    return resolve_rich_references({"blocks": _blocks(field(rich, "blocks"), rich), "is_rtl": bool(field(rich, "rtl"))})
