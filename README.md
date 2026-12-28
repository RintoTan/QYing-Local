<div align="center">

# 清影 · QYing Local

**粘贴一条分享链接，拿到无水印原片。**

抖音 / 小红书 / 快手 / B 站 / 视频号 / 微博 / 知乎 等 50+ 平台，以及 YouTube / X（Twitter）/ TikTok —— 无水印视频、图集、实况、封面、音频一次拿全。

![version](https://img.shields.io/badge/version-v1.26-FF6A2B?style=flat-square)
![platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D6?style=flat-square)
![python](https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![license](https://img.shields.io/badge/license-MIT-2EA043?style=flat-square)

全部请求只经过 `127.0.0.1` · 不需要注册账号 · 不上传文件 · 没有广告 · 不限次数

[下载最新版](https://github.com/RintoTan/QYing-Local/releases/latest) · [更新说明](https://github.com/RintoTan/QYing-Local/releases) · [问题反馈](https://github.com/RintoTan/QYing-Local/issues)

</div>

![清影主页](docs/screenshots/home.png)

## 为什么是清影

| | |
|---|---|
| **原片直取** | 拿的是平台给出的原始文件：不转码、不二次压缩、不带水印。 |
| **清晰度自选** | 抖音多码率、B 站按档位、YouTube / X 多档（带真实体积），每档标注编码与大小。 |
| **B 站高画质** | 配好 B 站登录 Cookie 后改走 DASH 音视频分离流，本机 ffmpeg 合并 MP4：普通账号 1080P，大会员 1080P+ / 1080P60 / 4K。 |
| **音频 / GIF / 封面** | 只要声音 → MP3（192 kbps）或 M4A（AAC 直取）；X 推文动图本机转成真正的 `.gif`（四档画质）；封面按实测像素尺寸挑。 |
| **图集与实况** | 一条链接多个媒体逐条列卡片；小红书实况保留动态画面；图集可逐张、可选几张，也可一键打包 ZIP。 |
| **批量解析** | 独立的 `/batch` 页面：一长串链接排队解析（并发可调）、逐行选清晰度 / 类型 / 图集方式、后台下载队列、自选下载目录。 |
| **免登录拿 Cookie** | 浏览器扩展一键把日常浏览器里**已登录**平台的 Cookie 发给本机清影；没有扩展也可以用面板粘贴、内置登录小窗或 `cookies.txt` 导入。 |
| **纯粹本机** | 两个 Flask 进程只监听回环地址；登录态只存在本机 SQLite / `cookies.txt`；无遥测、无云端。 |
| **开源可改** | MIT 许可。前端是单个 HTML，后端是一个 Python 文件，内嵌 MIT 的解析引擎，改起来没有门槛。 |

## 界面一览

<div align="center">

| 主页 · 浅色 | 主页 · 深色 |
|---|---|
| ![主页浅色](docs/screenshots/home.png) | ![主页深色](docs/screenshots/home-dark.png) |

| 批量解析 `/batch` | 关于清影 · 更新日志 |
|---|---|
| ![批量解析](docs/screenshots/batch.png) | ![关于清影](docs/screenshots/about.png) |

</div>

### 登录态与提醒

| 登录态面板 | 解析结果里的登录态弱提醒 | 扩展弹窗（深色） |
|---|---|---|
| ![登录态面板](docs/screenshots/login-panel.png) | ![登录态提醒](docs/screenshots/cookie-tip.png) | ![扩展弹窗](docs/screenshots/extension-popup.png) |

## 下载与运行（Windows 免安装）

1. 打开 [Releases](https://github.com/RintoTan/QYing-Local/releases/latest)，下载最新的 `QYing-Local-vX.Y-windows-portable.zip`。
2. **解压后**双击里面的 `QYingLocal.exe`（不要直接在压缩包里点）。它会启动托盘程序并打开浏览器，页面地址固定是 <http://127.0.0.1:8070>。
3. 托盘图标右键：打开清影 / 查看日志 / 关于启动器 / 浏览器扩展… / 检查更新… / 批量解析… / 重启清影 / 停止并退出。不想用启动器时，包里的 `start.bat` 也能启动，`stop.bat` 停止。

免安装包自带 Python 3.11 运行时与全部依赖（`yt-dlp`、`ffmpeg`、`quickjs` 等），**不需要另外安装 Python 或 Node**。

- Windows 10 / 11 x64。
- 平时全程只走本机；只有解析 YouTube / X / TikTok 时才需要访问外网。需要代理时在包内 `vendor-media-parser/.env` 写 `QINGYING_PROXY=http://127.0.0.1:7890`，重启清影即可（`yt-dlp` 与 requests 共用）。
- 登录态只落在本机 `vendor-media-parser/data/media_parser.db` 与 `cookies.txt`，不会上传。

## 批量解析页 `/batch`

批量解析是一个**单独页面**（<http://127.0.0.1:8070/batch>），和主页互不影响：

- 入口：主页顶栏「批量解析 ↗」、托盘菜单「批量解析…」、扩展弹窗「打开批量解析」。
- 粘贴多行链接（整段分享文案也行，会自动抽取链接）→「开始解析」，解析并发默认 2、可调 1–5。
- 每行可选清晰度、类型（视频 / 音频）、图集取「全部图片（逐张）」还是「打包 ZIP」，也能只挑其中几张。
- 顶栏「统一清晰度」选一档后「应用到已勾选」批量设定；没有想要的档位就选「自定义…」输关键词（如 `1080`、`2K`、`原画`）。
- 下载进入后台队列，下载并发默认 3、可调 1–5，逐条显示速度 / 进度 / 失败原因。
- 下载目录点「更改目录」弹系统「选择文件夹」对话框，选完即生效并记住；默认是系统的「下载」文件夹。
- 浏览器扩展右键「加入清影批量列表」攒下来的链接，会在批量页提示一键导入。
- 「关于清影」在批量页是当前页弹出的层，内容与主页同步。

## 更新机制（v1.26 起 · 规则 A–F）

页面「关于清影 → 更新与诊断 → 检查更新」读取仓库根目录的 [`version.json`](version.json)（可用 `QINGYING_UPDATE_URL` 指向镜像）。免安装包 + 托盘启动器在跑时，更新由**启动器**完成：下载 → sha256 校验 → 停服务 → 备份 → 覆盖 → 启动自检（`/api/ping` 版本号）→ 失败自动回滚。

| 情况 | 页面按钮 | 实际动作 |
|---|---|---|
| 有「从你的版本到最新」的增量补丁 | 一键更新到 vX.Y（橙色） | 只下几十 KB 的补丁，停服务后覆盖改动文件；登录态 / cookies / 下载记录 / 缓存不动 |
| 没有匹配补丁 | 下载完整包并更新（约 78 MB） | 启动器下载完整包 → 校验 → 覆盖程序文件；`vendor-media-parser/data`、`cookies.txt`、`.env`、下载记录、缓存全部保留 |
| 不是免安装包 / 没有启动器 | 不支持增量更新（灰色） | 点「前往下载」下完整包，或用 `update\apply_update.cmd` 兜底 |

**出不出增量补丁由发版侧按规则决定**（全部满足才出补丁，否则只给完整包）：

| 规则 | 内容 |
|---|---|
| A | 同一个主版本（`1.x → 1.x`，跨大版本一律全量） |
| B | runtime 指纹一致（换了 Python / 依赖 / ffmpeg / quickjs 即自动全量） |
| C | 你当前那份包里的启动器 ≥ v1.8（更旧的启动器不会自更新，只能全量） |
| D | 在最近 5 个正式版窗口内（v1.26 给 1.21–1.25 出补丁，1.20 及更早走全量） |
| E | 补丁不臃肿：≤ 完整包的 20% 且 ≤ 5 MB |
| F | 本次发版没有被标记 `require_full`（数据结构迁移 / 扩展权限变化 / 目录大改） |

其他细节：

- **多基线补丁**：`patches[]` 同时列出多份补丁（各自带 `from` / `sha256` / `size`），客户端按自己的版本挑对应那份；顶层 `patch` 保留给旧客户端。
- **启动器自更新**：补丁里可以带新的 `QYingLocal.exe`；新版本自检通过后，启动器把正在运行的自己改名 `QYingLocal.old.exe` 让位、写入新 exe、延迟 2 秒拉起新启动器。
- **更新清单双通道**：`raw.githubusercontent.com` 有 CDN 缓存；它返回的版本不比当前新时，再查 GitHub API（`contents/version.json`，不走 raw 缓存）取更高的一份。
- **troubleshooting**：发版脚本会把每份基线「接受 / 拒绝 + 原因」写进 `release/patches/index-<版本>.json`，由发版脚本 `scripts/build_patch.py` 生成（该脚本随开发仓库维护，不随公开源码分发）。

## macOS

仓库里的 `app/` 就是全套跨平台源码（后端与前端没有 Windows 依赖），在 Mac 上：

```bash
cd app
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python qingying_run.py        # 或双击 app/start.command
```

打开 <http://127.0.0.1:8070>（批量页是 `/batch`）。Releases 里的 `QYing-Local-vX.Y-macos-source.zip` 就是同一份源码打包，方便不想 clone 的人。

与 Windows 版的差异只有一个：`QYingLocal.exe` 是 Windows 专用的托盘启动器（C# WinForms，用系统自带的 `csc.exe` 编译），macOS 上不运行它，因此没有「启动器一键更新 / 全量替换」这条链路——检查更新会显示新版本、更新说明与仓库链接，更新方式是拉最新源码覆盖（保留 `vendor-media-parser/data` 与 `cookies.txt` 即可保留登录态）。在 Mac 上可以直接基于这个仓库继续迭代 macOS 版本，功能代码（`app/`）是共用的。

## 浏览器扩展「清影 Cookie 助手」（可选）

扩展在 [`app/extension/`](app/extension)（免安装包里是 `extension/` 文件夹），Chromium 内核的 Edge / Chrome 通用，当前版本 1.2.1：

- 推荐安装：页面右上角「关于清影 → 浏览器扩展」→ 按提示点「安装到 Edge / Chrome」。清影只负责打开扩展管理页、把扩展目录复制到剪贴板、每 2 秒检测是否装好；最后一步「加载解压缩的扩展」由你亲自确认，清影不改你的浏览器配置。
- 固定安装目录：清影把扩展同步到 `%LOCALAPPDATA%\QYingLocal\extension`（macOS 为 `~/Library/Application Support/QYingLocal/extension`），以后更新清影或换解压目录都不会让扩展失效；更新扩展后浏览器里点一次「重新加载」即可。
- 能做什么：一键把已登录平台的 Cookie 发到本机（未登录的自动跳过、不覆盖已有配置）；弹窗显示本浏览器已登录哪些平台与清影已保存几个平台；右键菜单有「用清影解析此链接 / 当前页面」「加入清影批量列表（此链接 / 当前页·视频帖子）」；X / 微博会先找出当前页里的视频帖子链接再存，避免存进主页。
- 它只读受支持平台域名下的 Cookie，只发到 `127.0.0.1:8070`；不改网页、不连外网、不上传。
- 其他浏览器：Firefox 需另打包上 AMO 签名；Safari 只能 macOS + Xcode 转换。任何浏览器都可以走「导入 cookies.txt / JSON」这条通用路径。

## 从源码运行

需要 Python 3.10+（开发机是 3.12）。

```powershell
cd app
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe qingying_run.py            # 冷启动：解析服务 8051 + 页面 8070
.venv\Scripts\python.exe qingying_dev.py            # 开发热重载（改源码 / 页面自动重启、刷新）
.venv\Scripts\python.exe qingying_run.py --stop     # 停止
```

启动器源码在 [`launcher/`](launcher)，用 Windows 自带的 .NET Framework `csc.exe` 编译：`pwsh -File launcher\build.ps1`。

## 仓库结构

```
app/
  qingying_web.py            薄后端：解析入口、下载代理、批量任务表、登录态、扩展管理、诊断、更新检查
  qingying_run.py            跨平台启动器（停旧服务 → 起解析服务 → 起页面 → 开浏览器）
  qingying_dev.py            开发热重载守护（不进发布包）
  static/index.html          主页（CSS / JS / 模板全内联）
  static/batch.html          批量解析页（独立单文件）
  extension/                 「清影 Cookie 助手」MV3 扩展（1.2.1）
  vendor-media-parser/       内嵌解析引擎（MIT，见其 LICENSE）
  tools/qjs/                 quickjs-ng，给 yt-dlp 解 YouTube 的 JS 挑战
  requirements.txt            Python 依赖
  start.command / start.bat  macOS / Windows 兜底启动脚本
  使用说明.txt                面向用户的功能与排障说明
launcher/                    QYingLocal.exe 启动器源码（C# WinForms + DPI 清单 + 构建脚本）
docs/screenshots/            界面截图（README 用）
清影-开发文档.md              架构、API、打包、发布与历史记录（开发向）
version.json                 更新检查源 / 更新清单（见上文「更新机制」）
LICENSE                      MIT
```

> 仓库只放源码与文档：免安装包、逐版本验收截图、介绍片工程等大体积产物不在这里，成品统一从 Releases 下载。

## 发版流程（维护者）

1. 改 `app/qingying_web.py` 顶部 `VERSION` / `VERSION_DATE`，更新 `index.html` 关于面板的版本徽标与更新日志、`使用说明.txt`、README。
2. 需要改启动器时改 `launcher/QYingLocal.cs` 的 `LauncherVersion` 并重新编译 `app/QYingLocal.exe`。
3. 重打包 `release/清影-Windows-免安装.zip`；`python scripts/build_patch.py snapshot <版本>` 记录基线；`python scripts/build_patch.py make <版本> --recent 5` 按规则 A–F 生成补丁与 `index-<版本>.json`。
4. 用 `index-<版本>.json` 写 `version.json`（`zip` 放最后，含 `size` / `sha256`）。
5. 新建 tag 与 Release，上传完整包 `QYing-Local-vX.Y-windows-portable.zip`、各补丁 `QYing-Local-vX.Y-from-A.B-patch.zip`、macOS 源码包 `QYing-Local-vX.Y-macos-source.zip`；旧 Release 说明顶部标注「已被 vX.Y 取代」。
6. 提交 `version.json` 到 `main`。客户端下次「检查更新」即可看到。

## 免责声明

- 清影是本地解析与格式转换工具，不存储、不分发、不代理任何平台的内容；视频、图片、音频的版权归原作者与平台所有。
- 请只下载你拥有版权、已获授权，或平台明确允许保存的内容，并遵守对应平台的服务条款；不得用于商业转载、二次分发或规避付费与权限限制。
- 本工具不破解加密、不绕过付费墙和 DRM；部分内容因平台策略、地区或登录限制无法解析属于正常情况。平台接口随时可能变化，解析失败时欢迎反馈。
- 本工具按「现状」提供，不附带任何明示或暗示的担保。

## 许可与第三方组件

本项目代码以 [MIT License](LICENSE) 开源。内嵌的解析引擎 [media-parser](app/vendor-media-parser) 同样为 MIT；`yt-dlp`（Unlicense）、`ffmpeg`、`quickjs-ng`（MIT）等组件版权归各自作者，本项目仅做本机集成，不代表它们认可本工具的使用方式。
