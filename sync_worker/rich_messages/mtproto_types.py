"""富消息的最小 TL 读写器，复用 Pyrofork 的原始类型与基础序列化。

只给全局构造表补充新 ID。Photo/Video 等同 ID 新标志仅在富消息内部解析，
不替换现有 SDK 类型，也不修改当前连接的 API layer。
"""
from io import BytesIO
import re

from pyrogram.raw.all import objects
from pyrogram.raw.core import TLObject, Int, Long, String, Bytes, Double

from .mtproto_schema import RICH_SCHEMA


_PRIMITIVES = {"#": Int, "int": Int, "long": Long, "string": String, "bytes": Bytes, "double": Double}
_BY_ID = {}
_BY_NAME = {}
_VECTOR_ID = 0x1CB5C415


def _read_value(stream, kind):
    if kind.startswith("Vector<"):
        if Int.read(stream, signed=False) != _VECTOR_ID:
            raise ValueError("富消息向量格式不正确")
        return [_read_value(stream, kind[7:-1]) for _ in range(Int.read(stream))]
    if kind in _PRIMITIVES:
        return _PRIMITIVES[kind].read(stream)
    position = stream.tell()
    constructor = Int.read(stream, signed=False)
    if constructor in _BY_ID:
        return _BY_ID[constructor].read(stream)
    stream.seek(position)
    return TLObject.read(stream)


def _write_value(value, kind):
    if kind.startswith("Vector<"):
        return Int(_VECTOR_ID, signed=False) + Int(len(value)) + b"".join(
            _write_value(item, kind[7:-1]) for item in value
        )
    if kind in _PRIMITIVES:
        return _PRIMITIVES[kind](value)
    return value.write()


class RichTLObject(TLObject):
    _fields = ()

    def __init__(self, **values):
        for name, _kind in self._fields:
            setattr(self, name, values.pop(name, None))
        if values:
            raise TypeError(f"未知富消息字段: {', '.join(values)}")

    @classmethod
    def read(cls, stream, *args):
        values = {}
        for name, kind in cls._fields:
            if "?" in kind:
                condition, kind = kind.split("?", 1)
                flags, bit = condition.split(".")
                present = bool(values[flags] & (1 << int(bit)))
                values[name] = present if kind == "true" else _read_value(stream, kind) if present else None
            else:
                values[name] = _read_value(stream, kind)
        return cls(**values)

    def write(self, *args):
        flags = {name: 0 for name, kind in self._fields if kind == "#"}
        for name, kind in self._fields:
            if "?" not in kind:
                continue
            condition, kind = kind.split("?", 1)
            flag_name, bit = condition.split(".")
            value = getattr(self, name)
            if bool(value) if kind == "true" else value is not None:
                flags[flag_name] |= 1 << int(bit)
        parts = [Int(self.ID, signed=False)]
        for name, kind in self._fields:
            value = flags[name] if kind == "#" else getattr(self, name)
            if "?" in kind:
                condition, kind = kind.split("?", 1)
                flag_name, bit = condition.split(".")
                if kind == "true" or not flags[flag_name] & (1 << int(bit)):
                    continue
            parts.append(_write_value(value, kind))
        return b"".join(parts)


def make_rich_type(name, **fields):
    return _BY_NAME[name](**fields)


def read_rich_type(data):
    """用于本地结构读回与测试，实际网络回包仍由 Pyrofork TLObject 分发。"""
    return _read_value(BytesIO(data), "Object")


for _line in RICH_SCHEMA.splitlines():
    if not _line.strip():
        continue
    _match = re.fullmatch(r"([\w.]+)#([a-f\d]+)(?: (.*?))? = [\w.]+;", _line)
    _name, _constructor, _parameters = _match.groups()
    _fields = tuple(tuple(field.split(":", 1)) for field in (_parameters or "").split())
    _type = type(_name, (RichTLObject,), {
        "ID": int(_constructor, 16), "QUALNAME": _name,
        "__slots__": tuple(name for name, _ in _fields), "_fields": _fields,
    })
    _BY_NAME[_name] = _type
    _BY_ID[_type.ID] = _type
    objects.setdefault(_type.ID, _type)
