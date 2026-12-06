# 开发与构建

[项目首页](../README.md) · [使用指南](usage.md)

## 从源码运行

需要 Python 3.10 或更高版本，使用虚拟环境安装依赖。

### Windows PowerShell

```powershell
git clone https://github.com/RRHTY/tg-channel-sync.git
cd tg-channel-sync
python -m venv venv
.\venv\Scripts\activate
python -m pip install -r requirements.txt
python main.py
```

### Linux

```bash
git clone https://github.com/RRHTY/tg-channel-sync.git
cd tg-channel-sync
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

启动后访问 `http://127.0.0.1:8011`，按[配置说明](usage.md#首次配置)完成 Telegram 凭据与辅助账号登录。

## 代码结构

入口文件只负责装配；新增功能优先放入对应模块，避免重新集中到入口中。

| 位置 | 职责 |
| --- | --- |
| `main.py` | 创建应用、注册路由与静态资源、启动服务 |
| `web/runtime.py` | 服务启动、停止、重启与后台任务生命周期 |
| `web/routes/` | 按系统、登录、日志、映射、过滤、同步划分 HTTP 接口 |
| `database.py` → `storage/` | 保留数据访问入口；连接、建表迁移、账号归属、映射、发送回执、日志、过滤设置各自维护 |
| `bot_engine.py` → `telegram_runtime/` | 装配 Telegram 服务；兼容补丁、连接配置、Bot 上传池和账号登录各自维护 |
| `sync_worker/` | 按同步方式与发送职责拆分的工作器；`realtime/bot_events.py` 处理实时事件与相册聚合，`bot_media.py` 处理实时媒体发送 |
| `static/components/` | 按页面功能划分的 Vue 组件；通用控件仍在 `ui-components.js` |
| `static/methods/` | 导航、配置、连接日志、映射过滤、同步、登录等页面方法 |
| `static/app.js`、`app-methods.js` | 根组件状态与生命周期、方法装配；脚本依赖顺序由 `index.html` 声明 |

数据库连接、锁与缓存统一由 `storage/state.py` 持有；Telegram 客户端、上传池与相册缓存统一由 `telegram_runtime/state.py` 持有。使用这些可替换的对象时通过状态模块读取，避免登录、重连或切换事件循环后仍持有旧引用。底层模块直接引用所需的状态或服务，不反向依赖装配入口。

测试替换依赖时，应替换实际使用该依赖的模块中的名称；前端测试通过 `tests/frontend_assets.*` 按页面中的顺序加载功能脚本。`tests/test_module_assembly.py` 检查独立导入、事件注册以及完整页面脚本装配，防止拆分后出现循环导入、重复注册或缺少资源。

## 构建原生版本

必须在目标平台构建：Windows 生成 Windows x64，Linux 生成 Linux x64。先按上方步骤安装依赖，并在已启用的虚拟环境中安装 PyInstaller：

```bash
python -m pip install pyinstaller
```

Windows PowerShell：

```powershell
.\build-release.ps1
```

Linux：

```bash
python scripts/build_release.py
```

产物位于 `dist-release/`。每个 ZIP 包含一个同名目录和一个自包含可执行文件；构建会解压最终 ZIP 执行 bundle smoke，验证动态模块、页面资源、版本与运行目录。

## 发布流程

[GitHub Actions](../.github/workflows/release.yml) 在推送版本标签后执行 Windows / Linux 测试、构建、冒烟验证和 Release 发布。版本号、标签与[发布说明](releases/)应保持一致。
