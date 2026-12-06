"""识别 Desktop 官方 JSON 导出，统一为 Bot API 可过滤、可发送的结构。

字段来源：telegramdesktop/tdesktop 的 export_output_json.cpp 中
SerializeRichMessage / SerializeRichBlock / SerializeRichText。
Desktop 总会输出 rtl 和 part；Bot API 使用 is_rtl，不含 part。
"""
from copy import deepcopy

from .desktop_blocks import convert_blocks
from .content import resolve_rich_references


def normalize_import_rich_message(rich, json_dir):
    if not isinstance(rich.get("blocks"), list):
        raise ValueError("富消息需要 rich_message.blocks 结构")
    if "rtl" not in rich and "part" not in rich:
        return deepcopy(rich)
    if rich.get("part"):
        raise ValueError("Desktop 导出的是未完成的富消息片段，不能作为完整消息导入")
    try:
        return resolve_rich_references({"blocks": convert_blocks(rich["blocks"], json_dir), "is_rtl": rich["rtl"]})
    except KeyError as exc:
        raise ValueError(f"Desktop 富消息导出缺少字段: {exc.args[0]}") from exc
