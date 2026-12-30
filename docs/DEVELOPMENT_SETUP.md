# 清影 QYing Local · 开发环境恢复（Windows / macOS）

> 本文所有命令都对照仓库里实际存在的脚本（`app/start.bat`、`app/stop.bat`、`app/start.command`、`app/qingying_dev.py`、`app/qingying_run.py`、`app/requirements.txt`）核对过。
> 文中用 `<...>` 表示需要你自己填的值；**不要把任何本机绝对路径写死进代码或文档**。

## 1. 前置条件

| 项 | 要求 | 备注 |
|---|---|---|
| Git | 任意近期版本 | Windows 建议 Git for Windows |
| Python | **3.12**（Windows 实测 3.12.2；macOS 3.12） | `app/requirements.txt` 的包都支持 3.10+，但只在 3.12 上验证过 |
| FFmpeg | **不用单独装** | `pip install` 会装 `imageio-ffmpeg`，它自带 ffmpeg 二进制；系统 ffmpeg 仅在调试时可选 |
| QuickJS | 不用装 | `app/tools/qjs/qjs.exe`（Windows）/ `qjs`（macOS）已在仓库里 |
| Node.js | 可选 | 仅用于 `node --check` 校验前端内联 JS；不装也能开发 |
| PowerShell 7（Windows） | 可选 | 只有重编 Windows 启动器 `launcher\build.ps1` 时才需要（需要系统自带 .NET Framework 的 `csc`） |
| 代理 | 可选 | 访问 YouTube / Google / X 才需要，见 §6 |

## 2. Windows 环境（源码开发）

```powershell
git clone https://github.com/RintoTan/QYing-Local.git
cd QYing-Local
git checkout dev/v1.28-review

cd app
python -m venv .venv
.venv\Scripts\python.exe -m pip install -U pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

启动（二选一）：

```powershell
.venv\Scripts\python.exe qingying_dev.py     # 开发热重载（推荐）；等价于双击 start.bat
.venv\Scripts\python.exe qingying_run.py     # 冷启动（= 发布包行为，不注入热重载探针）
```

- 不自动开浏览器：先 `$env:QINGYING_NO_BROWSER="1"` 再执行上面的命令。
- 打开：<http://127.0.0.1:8070>（批量页 `/batch`，下载记录 `/records`）。
- 停止：`app\stop.bat`，或 `.venv\Scripts\python.exe qingying_run.py --stop`（会连同热重载守护进程一起结束）。
- 端口可改：`$env:WEB_PORT="8071"`、`$env:PARSER_PORT="8052"`（两个启动器都读，页面后端读 `WEB_PORT` / `PARSER_BASE`）。

> 注意：`start.bat` 只负责调用 `qingying_dev.py`，它自己也会检查 `.venv\Scripts\python.exe` 是否存在，不存在会提示先建 venv。

## 3. macOS 环境

```bash
git clone https://github.com/RintoTan/QYing-Local.git
cd QYing-Local
git checkout dev/v1.28-review

cd app
python3 -m venv .venv
.venv/bin/python -m pip install -U pip
.venv/bin/python -m pip install -r requirements.txt
./start.command                                # 冷启动：停旧端口 → 起 8051 → 起 8070 → 开浏览器
# 热重载（可选）：
QINGYING_NO_BROWSER=1 .venv/bin/python qingying_dev.py
```

**与 Windows 的差异**

| 项 | Windows | macOS |
|---|---|---|
| 依赖 | `requirements.txt` 多了 `tzdata`（系统没有时区库，vendor 的 `ZoneInfo("Asia/Shanghai")` 需要它） | 同一份 `requirements.txt` 可直接装，`tzdata` 冗余但无害 |
| 启动脚本 | `start.bat`（热重载）/`stop.bat` | `start.command`（冷启动，自带 `lsof` 杀旧端口）；热重载需手动跑 `qingying_dev.py` |
| venv 可执行文件 | `.venv\Scripts\python.exe` | `.venv/bin/python` |
| QuickJS 二进制 | `app/tools/qjs/qjs.exe` | `app/tools/qjs/qjs` |
| 启动器 | `launcher\QYingLocal.cs`（C#，可用 `csc` 重编） | `launcher/macos/QYingLocal.swift`（需在 macOS 上用 Xcode 命令行工具构建，仓库里的 `app/QYingLocal.app` 是已编译产物） |
| 缓存目录（冻结版） | `%LOCALAPPDATA%\QingYing\Cache` | `~/Library/Caches/QingYing` |
| 代理 | 同左 | 同左 |
| 说明 | — | **macOS 侧近期改动（v1.28 全部 UI 改动、1B 系列）未在 macOS 上验证过**，新机第一次跑要自己过一遍 |

## 4. 依赖说明（`app/requirements.txt`）

| 包 | 用途 |
|---|---|
| `Flask==3.1.3`、`flask-cors==6.0.5` | 页面后端 8070（以及被内嵌的解析引擎） |
| `requests==2.33.0` | 调用 8051、代理下载、B 站 API |
| `beautifulsoup4`、`lxml` | vendor 解析器解析页面 |
| `mini-racer==0.12.4` | vendor 执行站点 JS；另有自带 QuickJS 兜底 |
| `pycryptodome` | 部分站点签名（vendor/utils/signer） |
| `python-dotenv` | 读 `vendor-media-parser/.env`（代理、更新地址、Cookie 等） |
| `websocket-client` | 内置登录浏览器（DevTools Protocol 读 Cookie） |
| `yt-dlp>=2026.12.12` | YouTube / X / TikTok 通道；**经常需要升级**：`.venv\Scripts\python.exe -m pip install -U yt-dlp` |
| `imageio-ffmpeg>=0.8.2` | 自带 ffmpeg（DASH 合并、抽音轨、GIF） |
| `tzdata>=2026.1` | 仅 Windows 需要（见上） |

解析引擎自己还有 `app/vendor-media-parser/requirements.txt`（Flask / Flask-Cors / gunicorn / requests / bs4 / lxml / mini-racer / pycryptodome / python-dotenv），是上面这份的子集 + `gunicorn`（本地开发用不到），**一般不用单独装**。

## 5. 两个服务与启动器关系

- 8070 = `app/qingying_web.py`（`VERSION`、`/api/ping`、`/api/diag`、页面与 API）
- 8051 = `app/vendor-media-parser/app.py`（`API_ONLY=true`，只暴露 `/api/*`）
- 正常由 `qingying_dev.py` / `qingying_run.py` 一起拉起，无需分别启动。单独调试解析引擎：

  ```powershell
  cd app\vendor-media-parser
  $env:API_ONLY="true"; $env:WEB_PORT="8051"
  ..\.venv\Scripts\python.exe app.py
  ```

  macOS 把 `..\.venv\Scripts\python.exe` 换成 `../.venv/bin/python`。
- 日志：`app/web.log`、`app/parser.log`（`qingying_run.py` 追加写）；开发热重载还会把提示打到终端。
- 热重载守护进程 PID 写在 `app/.qingying-dev.pid`（已 gitignore）。

## 6. 需要用户自行准备的配置（占位说明）

| 配置 | 放哪儿 | 说明 |
|---|---|---|
| 代理 | 环境变量，或 `app/vendor-media-parser/.env` 里 `QINGYING_PROXY=http://127.0.0.1:<port>` | 不填=直连；`/api/diag` 会显示是否生效。旧机当时用的是 `http://127.0.0.1:7890`，新机按自己的代理端口填 |
| 登录态 Cookie | 界面「关于清影 → 登录态」粘贴，或用扩展「清影 Cookie 助手」采集；也读 `vendor-media-parser/.env` 的 `XIAOHONGSHU_COOKIE` / `KUAISHOU_COOKIE` / `BILIBILI_COOKIE` / `DOUYIN_COOKIE` / `WEIBO_COOKIE` 等 | 面板保存的写进 vendor SQLite（`data/media_parser.db`），改完即时生效；**不入库，换机要重新配** |
| yt 平台 cookiefile | `app/vendor-media-parser/cookies.txt`（Netscape 格式） | 由登录态面板按平台合并维护；**不入库** |
| 更新源覆盖 | 环境变量或 `.env` 的 `QINGYING_UPDATE_URL` | 默认走公开仓库 `version.json`，一般不用配 |
| 发版凭据 | `gh auth login`；Gitee 令牌存本机凭据管理器 `git:https://gitee.com` | 不进仓库、不进文档 |

`app/vendor-media-parser/.env.example` 是模板；把需要的键复制到 `.env`（`.env` 已被 `.gitignore` 忽略）。

## 7. 常用调试方式

| 目的 | 做法 |
|---|---|
| 看服务是否活着 | `curl http://127.0.0.1:8070/api/ping`（`{"ok":true,"version":"1.28"}`）、`curl http://127.0.0.1:8051/api/health` |
| 看依赖/代理/Cookie 状态 | `curl http://127.0.0.1:8070/api/diag`（或界面「关于清影 → 诊断」） |
| 热重载行为 | 改 `app/qingying_web.py` 等顶层后端 `.py` → 自动重启 8070；改 `static/index.html` → 页面约 1s 内自动刷新；改 `vendor-media-parser/**` → 自动重启 8051；改出语法错误 → 右下角胶囊变橙「服务重启中」，修好保存即恢复 |
| 单测某段逻辑 | 直接 `import qingying_web` 后调函数（如 `_bili_pick`、`_bili_page_options`），无需起服务；注意 `import` 会执行模块级初始化（读配置/清缓存），不要在有任务的线上进程里这么做 |
| 调 B 站多 P 接口 | 先 `POST /api/parse {"text":"<B站链接>"}` 拿 `bvid` + `parts[].cid`，再 `POST /api/bili/options {"bvid":..,"pages":[{"i":0,"cid":..}]}` |
| 看运行中的任务 | `GET /api/jobs`、`GET /api/bili/batch/<jid>`、`GET /api/yt/task/<tid>` |
| 不想被浏览器缓存干扰 | 开发页每次刷新带 `Cache-Control: no-store`；静态文件正常缓存，改完用 Ctrl+F5 |

## 8. 测试方法

仓库**没有**顶层自动化测试套件（`app/qingying_web.py` 的验证一直是脚本 + 手工 API 冒烟）。可用的：

1. **冒烟**：上面 §7 的 `ping` / `health` / `diag` 三条。
2. **前端内联 JS 语法**（不需要浏览器）：

   ```bash
   # 提取 index.html 里的 <script> 到临时文件再交给 node 校验（示意）
   node --check <提取出来的.js>
   ```

   项目内没有现成脚本，历史上是用一次性 Python 片段提取；只要保证 `node --check` 退出码 0 即可。
3. **解析引擎自带测试**（pytest，72 个测试文件）：

   ```bash
   cd app/vendor-media-parser
   ..\.venv\Scripts\python.exe -m pip install pytest      # pytest 不在 requirements 里
   ..\.venv\Scripts\python.exe -m pytest tests -q
   ```

   注意：部分测试会发真实网络请求，且 vendor 目录是内嵌副本——**修 vendor 解析器前先确认是否要同步上游**。
4. **B 站多 P 回归清单**：见 `SPRINT_HISTORY.md` 每节的"验证"与 `FEATURE_PROTECTION.md` 的核对表。
5. 用户明确要求过：**不要用无头 Chrome 做前端验证**；用 `node --check`、`curl`/`Invoke-RestMethod`、真实浏览器手点。

## 9. 常见问题

| 现象 | 处理 |
|---|---|
| 起步报 `No module named 'tzdata'` 或 `ZoneInfo` 错 | Windows 少 `tzdata`：`.venv\Scripts\python.exe -m pip install -r requirements.txt` 补齐 |
| 8051 起不来 | 端口被占：`netstat -ano | findstr :8051`，或换 `PARSER_PORT`；看 `app/parser.log` 最后几行 |
| 新机解析 B 站只看到 480P/360P、默认 1080P 提示不可用 | 正常：没有登录态时 playurl 只给低档，选项严格按真实资源生成。到「关于清影 → 登录态」粘贴 B 站 Cookie 后重新解析即可（实测新克隆 + 无 Cookie：`max_qn=32`，只有 480P/360P） |
| B 站 1080P 拿不到 / 412 | 需要登录态 Cookie（面板粘贴），或换代理网络；`/api/bili/options` 返回的档位以真实 playurl 为准 |
| YouTube 解析失败 | 先确认代理（`/api/diag`），再升级 yt-dlp：`.venv\Scripts\python.exe -m pip install -U yt-dlp` |
| ffmpeg 相关报错 | `imageio-ffmpeg` 是否装上：`python -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"` |
| 改了 `vendor-media-parser/.env` 不生效 | `.env` 只在进程启动时读；用热重载重启 8051，或重新启动 |
| 页面提示「服务重启中」 | 后端语法错：看终端 / `app/web.log`，修好保存即自动恢复 |

## 10. 一键自检（新机装完建议跑一遍）

```powershell
cd app
.venv\Scripts\python.exe -c "import flask, requests, yt_dlp, imageio_ffmpeg, py_mini_racer; print('deps ok', yt_dlp.version.__version__, imageio_ffmpeg.__version__)"
.venv\Scripts\python.exe qingying_dev.py
# 另开一个终端：
curl http://127.0.0.1:8070/api/ping
curl http://127.0.0.1:8051/api/health
curl http://127.0.0.1:8070/api/diag
```
