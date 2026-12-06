"""从 HTML 的脚本清单读取前端功能模块，供源码契约测试使用。"""
from pathlib import Path
import re
ROOT = Path(__file__).resolve().parents[1]
def read_frontend_script(name):
    prefix = "static/components/" if name == "app.js" else "static/methods/"
    html = (ROOT / "static/index.html").read_text(encoding="utf-8")
    paths = [path for path in re.findall(r'<script src="/(static/[^"?]+)', html) if path.startswith(prefix)]
    return "\n".join((ROOT / path).read_text(encoding="utf-8") for path in [*paths, "static/" + name])
