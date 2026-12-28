# tg-channel-sync · 杏铃同步台

**简体中文** · [English](README_EN.md) · [使用指南](docs/usage.md) · [开发与构建](docs/development.md) · [版本记录](https://github.com/RRHTY/tg-channel-sync/releases)

自托管的 Telegram 消息迁移工具。用浏览器管理频道、群组、收藏夹和私聊之间的同步任务。

- **迁移历史**　按消息 ID 范围复制，或下载媒体后重新上传。中断后可以续传，失败的消息可单独补发。
- **自动同步**　按规则把新消息发到一个或多个会话。[私聊和收藏夹](docs/usage.md#收藏夹与私聊)可设置双向同步。
- **[话题群](docs/usage.md#话题群)**　历史同步和自动同步都能选来源和接收话题。例如，把一个群的「公告」同步到另一个群的「通知」，也可以在同一群的两个话题间复制。
- **[JSON 导入](docs/usage.md#json-导入)**　用 Telegram Desktop 导出的单个聊天记录（`result.json` 和媒体目录）恢复消息。导入仍有已知问题，建议先用少量消息试一次。

支持按消息类型筛选、正则替换、相册和[富消息](docs/usage.md#富消息)。如果被引用的消息已同步到接收方，程序会尝试还原回复并改写消息链接。

## 下载与运行

下载 [Windows x64](https://github.com/RRHTY/tg-channel-sync/releases/download/v0.7.0/tg-channel-sync-v0.7.0-windows-x64.zip) 或 [Linux x64](https://github.com/RRHTY/tg-channel-sync/releases/download/v0.7.0/tg-channel-sync-v0.7.0-linux-x64.zip) 压缩包，解压即可使用，无需安装 Python。升级前请先备份 `config.json` 和 `data/`。

**Windows** 双击解压目录中的 `.exe`。

**Linux** 需要 glibc 2.35 或更高版本。解压后运行以下命令。

```bash
cd tg-channel-sync-v0.7.0-linux-x64
chmod +x tg-channel-sync-v0.7.0-linux-x64
./tg-channel-sync-v0.7.0-linux-x64
```

### Docker Compose

```bash
git clone https://github.com/RRHTY/tg-channel-sync.git
cd tg-channel-sync
touch config.json
mkdir -p data temp
docker compose up -d --build
```

Windows 命令、目录挂载和远程访问设置见 [Docker 部署](docs/usage.md#docker-部署)。

### 首次配置

打开 [本机控制台](http://127.0.0.1:8011)，按向导填写 Bot Token。使用 API 复制或下载重传时，还需填写 API ID 和 API Hash，再登录 Telegram 账号。界面默认跟随浏览器语言，点击顶部语言图标可切换中英文。

> [!WARNING]
> 控制台没有内置登录验证。远程访问请使用 VPN 或带身份验证的反向代理，切勿直接开放到公网。

## 核心 Python 依赖

| 库 | 职责 |
| --- | --- |
| [aiogram](https://docs.aiogram.dev/) | Bot API 消息接收与发送 |
| [pyrofork](https://github.com/Mayuri-Chan/pyrofork)（Pyrogram 分支）、TgCrypto-pyrofork | 用户账号 MTProto 会话、历史读取与加密加速 |
| [FastAPI](https://fastapi.tiangolo.com/)、[Uvicorn](https://uvicorn.dev/) | Web API 与服务运行 |
| [aiosqlite](https://aiosqlite.omnilib.dev/) | 异步 SQLite，保存规则、消息映射与发送记录 |
| python-multipart | Web 表单解析 |
| aiohttp-socks、PySocks | Telegram 客户端代理支持 |

完整依赖见 [requirements.txt](requirements.txt)。

## 界面

| 首页样式 1 | 首页样式 2 | 设置 |
| :---: | :---: | :---: |
| <img width="1462" height="2155" alt="首页样式 1 / tg-channel-sync Web dashboard layout 1" src="https://github.com/user-attachments/assets/0a326892-f753-4794-95bd-5870ca2c4f92" /> | <img width="1462" height="1054" alt="首页样式 2 / tg-channel-sync Web dashboard layout 2" src="https://github.com/user-attachments/assets/4d7efb37-f610-446f-90c9-57230bc07738" /> | <img width="1462" height="2548" alt="设置 / tg-channel-sync settings" src="https://github.com/user-attachments/assets/cc4bcb13-d747-4ba3-844b-c3a829be6e54" /> |

### 频道内容示例

![频道内容预览 1 / Telegram channel content preview 1](https://github.com/user-attachments/assets/7d25932c-2cce-4dea-9879-fde967e2fc21)
<img width="1322" height="776" alt="频道内容预览 2 / Telegram channel content preview 2" src="https://github.com/user-attachments/assets/31141f35-8756-4b69-98e1-7264a5ded53b" />

## 协议

[MIT License](LICENSE)

四叶草图标来自 [Google Noto Emoji](https://fonts.gstatic.com/s/e/notoemoji/latest/1f340/emoji.svg)，使用 [Apache 2.0 许可](static/Noto-Emoji-LICENSE.txt)。
