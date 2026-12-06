"""统一检查控制台的访问地址与浏览器来源，允许 CLI 不携带 Origin。"""
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

from app_config import get_config
from server_runtime import parse_server_authority as _authority, resolve_server_config


def _bind_authority(host: str, port: int) -> str:
    return f"[{host.strip('[]')}]:{port}" if ":" in host else f"{host}:{port}"


class RequestOriginMiddleware:
    def __init__(self, app, server_config: dict | None = None):
        self.app = app
        self.server_config = server_config
        self.allowed_hosts = None

    def _configure(self):
        config = resolve_server_config(get_config()["server"]) if self.server_config is None else self.server_config
        port = int(config["port"])
        hosts = {"127.0.0.1", "localhost", "::1"}
        bind_host = str(config["host"]).strip("[]")
        if bind_host not in {"0.0.0.0", "::"}:
            hosts.add(bind_host)
        self.allowed_hosts = {_authority(_bind_authority(host, port)) for host in hosts}
        self.allowed_hosts.update(_authority(value) for value in config.get("allowed_hosts", []))
        # 随监听地址一起固定到本次启动；保存新端口后仍能从旧页面发起重启。

    async def __call__(self, scope, receive, send):
        # 服务支持同进程重启，必须随每轮 lifespan 刷新；普通保存不改变当前监听配置。
        if scope["type"] == "lifespan" or self.allowed_hosts is None:
            self._configure()
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        scheme = scope["scheme"]
        default_port = {"http": 80, "https": 443}.get(scheme)
        hosts = [value.decode("latin-1") for key, value in scope["headers"] if key == b"host"]
        origins = [value.decode("latin-1") for key, value in scope["headers"] if key == b"origin"]
        try:
            if len(hosts) != 1 or default_port is None:
                raise ValueError("缺少唯一 Host")
            host, port = _authority(hosts[0])
            effective_port = port if port is not None else default_port
            allowed = (host, effective_port) in self.allowed_hosts or (
                effective_port == default_port and (host, None) in self.allowed_hosts
            )
            if not allowed:
                raise ValueError("未允许的 Host")
        except (ValueError, UnicodeError):
            return await JSONResponse({"detail": "访问地址未获允许"}, status_code=400)(scope, receive, send)

        if origins:
            try:
                if len(origins) != 1:
                    raise ValueError("多个 Origin")
                if any(char.isspace() for char in origins[0]):
                    raise ValueError("Origin 含空白字符")
                origin = urlsplit(origins[0])
                if origin.scheme != scheme or origin.path or origin.query or origin.fragment:
                    raise ValueError("来源不是当前站点")
                origin_host, origin_port = _authority(origin.netloc)
                if (origin_host, origin_port if origin_port is not None else default_port) != (host, effective_port):
                    raise ValueError("来源不是当前站点")
            except (ValueError, UnicodeError):
                return await JSONResponse({"detail": "请求来源与当前站点不一致"}, status_code=403)(scope, receive, send)

        # 只使用实际 Host/Origin；转发头不能为请求增加允许的访问地址或来源。
        await self.app(scope, receive, send)
