# tg-channel-sync · Telegram Channel Sync & History Migration

[简体中文](README.md) · **English** · [Releases](https://github.com/RRHTY/tg-channel-sync/releases) · [Usage guide (Chinese)](docs/usage.md)

A self-hosted tool for moving Telegram messages between channels, groups, Saved Messages and private chats. Manage sync rules and migration jobs in your browser.

- **History migration** — Copy a range of message IDs or download and re-upload media. Resume an interrupted job or retry individual failures.
- **Automatic sync** — Send new messages to one or more chats. For two-way sync between private chats or Saved Messages, add a rule in each direction.
- **JSON import** — Restore a single chat from Telegram Desktop’s `result.json` and its media folders. This mode has known issues. Try a small export first.

You can filter by message type, replace text with regular expressions, and copy albums and rich messages. The app can restore replies and rewrite Telegram links when the referenced message has already reached the destination.

## Forum topics

For both history migration and automatic sync, choose **All topics**, **General** or one named topic as the source. Pick a single destination topic. To copy within one group, select two different topics.

Sign in with a Telegram account to browse topics, or enter an ID directly. In `https://t.me/c/1234567890/38/75`, the topic ID is `38` and the message ID is `75`. Filtering a JSON export by topic requires an explicit `topic_id` or `message_thread_id` field.

## Download and run

Extract the [Windows x64](https://github.com/RRHTY/tg-channel-sync/releases/download/v0.7.0/tg-channel-sync-v0.7.0-windows-x64.zip) or [Linux x64](https://github.com/RRHTY/tg-channel-sync/releases/download/v0.7.0/tg-channel-sync-v0.7.0-linux-x64.zip) archive. No Python installation is required. Before upgrading, back up `config.json` and `data/`.

**Windows** — Double-click the extracted `.exe`.

**Linux** — Use a distribution with glibc 2.35 or later. Run these commands after extraction.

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

Keep your existing configuration file if you already have one. The [Docker guide (Chinese)](docs/usage.md#docker-部署) covers PowerShell, volumes and remote access.

### First run

Open [the local dashboard](http://127.0.0.1:8011) and enter your bot token. For API copy or media re-upload, enter your API ID and API Hash, then sign in with your Telegram account. The interface follows your browser language. Use the language icon at the top to switch between English and Simplified Chinese.

> [!WARNING]
> The dashboard has no built-in authentication. For remote access, use a VPN or an authenticated reverse proxy. Keep the dashboard off the public internet.

## Python libraries

| Library | Role |
| --- | --- |
| [aiogram](https://docs.aiogram.dev/) | Telegram Bot API receiving and sending |
| [pyrofork](https://github.com/Mayuri-Chan/pyrofork), TgCrypto-pyrofork | User-account MTProto sessions, history access, and cryptographic acceleration |
| [FastAPI](https://fastapi.tiangolo.com/), [Uvicorn](https://uvicorn.dev/) | Web API and application server |
| [aiosqlite](https://aiosqlite.omnilib.dev/) | Async SQLite storage for rules, message mappings, and delivery records |
| python-multipart | Web form parsing |
| aiohttp-socks, PySocks | Telegram client proxy support |

See [requirements.txt](requirements.txt) for dependencies and the [development guide (Chinese)](docs/development.md) for Python 3.10+ source installation and native builds.

## Screenshots

| Dashboard: layout 1 | Dashboard: layout 2 | Settings |
| :---: | :---: | :---: |
| <img width="1370" height="2179" alt="image" src="https://github.com/user-attachments/assets/c44a2c18-761b-47c4-b5c4-b41d65046e45" /> | <img width="280" alt="Telegram channel sync dashboard, layout 2" src="https://github.com/user-attachments/assets/4d7efb37-f610-446f-90c9-57230bc07738" /> | <img width="280" alt="Telegram channel sync settings" src="https://github.com/user-attachments/assets/cc4bcb13-d747-4ba3-844b-c3a829be6e54" /> |

## License

[MIT](LICENSE)

Four-leaf clover artwork from [Google Noto Emoji](https://fonts.gstatic.com/s/e/notoemoji/latest/1f340/emoji.svg), [Apache 2.0](static/Noto-Emoji-LICENSE.txt).
