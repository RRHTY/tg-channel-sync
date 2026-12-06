"""导出媒体只能使用导出目录内的相对路径；只检查路径，不读取文件内容。"""
from pathlib import Path, PureWindowsPath


def resolve_export_path(json_dir, reference: str) -> Path:
    # 同时识别 Windows 路径，避免导出包换到 Linux 后绕过盘符/UNC 检查。
    if not isinstance(reference, str) or not reference or '\x00' in reference:
        raise ValueError('导出媒体路径无效')
    windows = PureWindowsPath(reference)
    relative = Path(reference.replace('\\', '/'))
    if windows.drive or windows.root or relative.is_absolute() or ':' in reference:
        raise ValueError('导出媒体必须使用导出目录内的相对路径')
    root = Path(json_dir).resolve()
    path = (root / relative).resolve()
    # resolve 同时消除 ../ 并跟随符号链接/目录联接，不按字符串前缀判断。
    if not path.is_relative_to(root):
        raise ValueError('导出媒体路径超出导出目录')
    return path
