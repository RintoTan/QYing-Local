<div align="center">

# 清影 · QYing Local

**粘贴一条分享链接，拿到无水印原片。**

抖音 / 小红书 / 快手 / B 站 / 视频号 / 微博 / 知乎 等 50+ 平台，以及 YouTube / X（Twitter）/ TikTok —— 无水印视频、图集、实况、封面、音频一次拿全。

![version](https://img.shields.io/badge/version-v1.31-FF6A2B?style=flat-square)
![platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D6?style=flat-square)
![python](https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![license](https://img.shields.io/badge/license-MIT-2EA043?style=flat-square)

全部请求只经过 `127.0.0.1` · 不需要注册账号 · 不上传文件 · 没有广告 · 不限次数

[下载最新版](https://github.com/RintoTan/QYing-Local/releases/latest) · [v1.30 版本介绍](docs/v1.30-release.md) · [更新说明](https://github.com/RintoTan/QYing-Local/releases) · [问题反馈](https://github.com/RintoTan/QYing-Local/issues)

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

macOS 与 Windows 是同一个产品（清影 LOCAL）的两个平台，共用同一份界面与后端源码（`app/`，没有 Windows 专属依赖）和同一个 `version.json`；启动器与更新实现各自原生。

**安装（v1.30 起的新包）**：**自带 Python 3.12 与全部运行依赖**（包内 `app/python/`），无需自行安装 Python、无需创建虚拟环境。从 [Releases](https://github.com/RintoTan/QYing-Local/releases/latest) 下载 `QYing-Local-vX.Y-macos.zip`，解压后得到 `清影-macOS/`（`README-macOS.txt` + `app/`，其中 `app/QYingLocal.app` 是菜单栏启动器）。双击 `app/QYingLocal.app`（首次若被 Gatekeeper 拦，右键 → 打开）。启动器直接使用包内自带的 Python 拉起 8051 + 8070 并在就绪后打开 <http://127.0.0.1:8070>；不再需要联网安装依赖，也不需要本机 Python。

1. 启动器只驻菜单栏、不占 Dock（点 Dock 图标会打开清影；启动器自身有标准 macOS 应用菜单）；菜单项与 Windows `QYingLocal.exe` 同一套顺序与文案：状态行 / **打开清影** / 查看日志 / 关于启动器 / **浏览器扩展…**（直达 `/#ext`）/ **检查更新…** / **批量解析…**（`/batch`）/ 重启清影 / 停止并退出 。「查看日志」直接打开日志窗口（可切 启动器 / 页面 web.log / 解析 parser.log，1.5 秒自动刷新，只读末尾 200 KB）。启动器与 Python 服务**生命周期互相绑定**（`qingying_run.py --parent-pid`）。
2. **检查更新…** 读同一个 `version.json`：命中 `patches_macos` 里 `from == 当前版本` 的条目就下**增量补丁**（几百 KB），否则下 `macos` 完整包（约 3–4 MB）。流程：校验 size + SHA-256 → 解压到暂存 → 逐文件校验 + 路径白名单 → 备份当前程序文件 → 申请更新锁（与下载/转码任务互斥）→ 停服务 → 写入 → 重启 → `/api/ping` 版本核对（60 秒）→ 成功提交；失败自动回滚并重启旧版。
3. **更新不会碰用户数据**：`app/cache/`（下载记录 `downloads.json`、设置 `settings.json`）、`app/vendor-media-parser/data/`、`cookies.txt`、`.env`、`app/.venv/`、`app/QYingLocal.app` 都在白名单之外；回滚用 `rsync --delete` 还原程序文件，被排除的数据目录不受影响。
4. **启动器自更新**：`version.json` 的 `macos_launcher` 指向新启动器包时，启动器下载并校验后放到 `QYingLocal.new.app`，由助手脚本在旧进程退出后原子替换并重新打开；新启动器 20 秒内没写「启动成功」标记就自动回到旧包。更新失败或中途退出，下次启动会按 `state.json` 自动恢复。
5. 不想用启动器：`app/start.command` 仍可用；`qingying_run.py --stop` 停服务。想自己编译启动器：`bash launcher/macos/build.sh` → 生成 `app/QYingLocal.app`（ad-hoc 签名，Apple Silicon + macOS 12+）。改了 `QYingLocal.swift` 顶部 `kLauncherVersion` 后重编即可。

> macOS 上的「浏览器扩展」页：Chrome/Edge 会忽略命令行里的 chrome:// / edge:// 地址（Windows 与 macOS 都是），所以清影统一改用 AppleScript 在现有窗口新建标签并激活（Windows 端仍用「新窗口 + 模拟输入地址栏」）；扩展目录会同时写入 macOS 剪贴板（`pbcopy`），在「加载解压缩的扩展」选择框里 ⌘V 即可。
>
> 自动检测已装扩展要读浏览器的配置目录（`~/Library/Application Support/Google/Chrome`、`Microsoft Edge`）：macOS 的隐私保护默认不允许别的程序读，可在「系统设置 → 隐私与安全性 → 完全磁盘访问权限」里给终端 / QYingLocal 授权；没授权时扩展页会显示提示（不影响走引导安装）。
>
> 说明：`QYingLocal.exe` 与 `QYingLocal.app` 是两个平台各自的启动器实现，界面代码（`app/`）共用。Windows 的增量补丁用 `patches[]` + `scripts/build_patch.py`；macOS 的增量补丁用 `patches_macos[]` + `scripts/mac_patch.py`，两者互不影响。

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

启动器源码在 [`launcher/`](launcher)：Windows 版 `launcher/QYingLocal.cs` 用系统自带的 .NET Framework `csc.exe` 编译（`pwsh -File launcher\build.ps1`）；macOS 版 `launcher/macos/QYingLocal.swift` 用 `bash launcher/macos/build.sh` 编译成 `app/QYingLocal.app`。

## 仓库结构

```
app/
  qingying_web.py            薄后端：解析入口、下载代理、批量任务表、登录态、扩展管理、诊断、更新检查
  qingying_run.py            跨平台启动器（停旧服务 → 起解析服务 → 起页面 → 开浏览器）
  qingying_dev.py            开发热重载守护（不进发布包）
  static/index.html          主页（CSS / JS / 模板全内联）
  static/batch.html          批量解析页（独立单文件）
  extension/                 「清影 Cookie 助手」MV3 扩展（1.3.0）
  vendor-media-parser/       内嵌解析引擎（MIT，见其 LICENSE）
  tools/qjs/                 quickjs-ng，给 yt-dlp 解 YouTube 的 JS 挑战
  requirements.txt            Python 依赖
  start.command / start.bat  macOS / Windows 兜底启动脚本
  QYingLocal.exe             Windows 托盘启动器 v1.12
  QYingLocal.app             macOS 菜单栏启动器 v1.9.0（Swift；含完整包 / 增量补丁 / 自更新）
  使用说明.txt                面向用户的功能与排障说明
launcher/                    QYingLocal.exe 启动器源码（C# WinForms + DPI 清单 + 构建脚本）
  macos/                     QYingLocal.app 源码（QYingLocal.swift + QyUpdateCore.swift + main.swift + cli/ + Info.plist + build.sh）
docs/screenshots/            界面截图（README 用）
version.json                 更新检查源 / 更新清单（Windows 与 macOS 共用；见上文「更新机制」与「macOS」）
scripts/mac_patch.py         macOS 增量补丁构建 / 校验（patches_macos）
LICENSE                      MIT
```

> 仓库只放源码与文档：免安装包、逐版本验收截图、介绍片工程等大体积产物不在这里，成品统一从 Releases 下载。

## 发版流程（维护者）

1. 改 `app/qingying_web.py` 顶部 `VERSION` / `VERSION_DATE`，更新 `index.html` 关于面板的版本徽标与更新日志、`使用说明.txt`、README。
2. 需要改启动器时改 `launcher/QYingLocal.cs` 的 `LauncherVersion` 并重新编译 `app/QYingLocal.exe`；macOS 改 `launcher/macos/QYingLocal.swift` 的 `kLauncherVersion` 并跑 `bash launcher/macos/build.sh`。
3. 重打包 `release/清影-Windows-免安装.zip`；`python scripts/build_patch.py snapshot <版本>` 记录基线；`python scripts/build_patch.py make <版本> --recent 5` 按规则 A–F 生成补丁与 `index-<版本>.json`。
4. 用 `index-<版本>.json` 写 `version.json`（`zip` 放最后，含 `size` / `sha256`）。
5. macOS：`bash launcher/macos/build.sh` 重编 `app/QYingLocal.app`，按 `清影-macOS-源码/`（含 `README-macOS.txt`）打 `QYing-Local-vX.Y-macos.zip`，`python3 scripts/macos_meta.py release/<zip> --version X.Y --json` 得到 `macos{size,sha256}`；有上一版时 `python3 scripts/mac_patch.py build --old <上一版macOS包> --new <本版macOS包> --to X.Y --out QYing-Local-vX.Y-macos-from-<上一版>-patch.zip` 生成 `patches_macos` 条目；启动器自身有改动时另打 `QYing-Local-vX.Y-macos-launcher.zip` 写进 `macos_launcher`；`python3 scripts/manifest_check.py check version.json --expect-version X.Y` 必须 0 错。
6. 新建 tag 与 Release，上传完整包 `QYing-Local-vX.Y-windows-portable.zip`、各补丁 `QYing-Local-vX.Y-from-A.B-patch.zip`、macOS 完整包 `QYing-Local-vX.Y-macos.zip`、macOS 补丁 `QYing-Local-vX.Y-macos-from-A.B-patch.zip`（如有）、启动器 `QYing-Local-vX.Y-macos-launcher.zip`（如有）；旧 Release 说明顶部标注「已被 vX.Y 取代」。
7. 提交 `version.json` 到 `main`。客户端下次「检查更新」即可看到。

## 免责声明

- 清影是本地解析与格式转换工具，不存储、不分发、不代理任何平台的内容；视频、图片、音频的版权归原作者与平台所有。
- 请只下载你拥有版权、已获授权，或平台明确允许保存的内容，并遵守对应平台的服务条款；不得用于商业转载、二次分发或规避付费与权限限制。
- 本工具不破解加密、不绕过付费墙和 DRM；部分内容因平台策略、地区或登录限制无法解析属于正常情况。平台接口随时可能变化，解析失败时欢迎反馈。
- 本工具按「现状」提供，不附带任何明示或暗示的担保。

## 许可与第三方组件

本项目代码以 [MIT License](LICENSE) 开源。内嵌的解析引擎 [media-parser](app/vendor-media-parser) 同样为 MIT；`yt-dlp`（Unlicense）、`ffmpeg`、`quickjs-ng`（MIT）等组件版权归各自作者，本项目仅做本机集成，不代表它们认可本工具的使用方式。


## 最近一次改动要点（v1.31）

- **解析结果排版**：多图工具条与上方标题 / 描述之间补足间距，选择下载条、缩略图网格允许换行，窄窗口下不再挤压或贴边；所有平台共用同一套解析结果卡片与图片预览层。
- **扩展右键菜单精简为一级**：原来「父菜单 → 子菜单」两层，现在链接上直接是「用清影解析这个链接 / 把这个链接加入清影批量列表」，页面上直接是「用清影解析当前页面 / 把当前页面加入清影批量列表」，菜单项 id 与点击逻辑不变。
- **图片预览新增「复制图片」**：底栏「下载这张」旁边新增按钮，把当前预览图片按 PNG 写入系统剪贴板（读本机代理的同源图片字节，不是复制链接）；成功 / 失败都有明确提示，剪贴板权限被拒、系统剪贴板不可用时显示原因。
- **批量解析页新增「最近解析记录」**：保留最近 8 次批量任务的链接组与结果概况（成功 / 失败条数、时间），点一条即可把链接回填并重新解析；支持单条删除与清空全部。与主页「最近解析」分开存放（`qingying.batch.history.v1`）。
- **下载记录新增资源缩略图**：记录写入时带上缩略图来源（任务封面或图片原始链接），列表左侧显示 52px 缩略图；没有外链时用本机已下载图片（`/api/history/thumb`，只读下载目录 / 缓存内的图片），加载失败自动回落到类型角标；旧记录没有 `thumb` 字段仍可正常显示。
- **三个页面页头统一**：同一容器宽度（780）、同一内边距与 `gap:12px / margin-bottom:34px`，右侧按钮结构一致（胶囊 · 主题 · 下载记录 · 批量解析 · 关于清影），开启 `scrollbar-gutter: stable`，切换页面不再出现位置跳动；≤640px 断点三页一致。
- 浏览器扩展 `1.4.0`（仅右键菜单结构调整）；Windows 增量补丁支持 v1.26 / v1.27 / v1.30 → v1.31，macOS 仍为完整包更新（`patches_macos: []`）。

## 最近一次改动要点（v1.30）

- **浏览器扩展独立成页（v1.26.5）**：「关于清影」里「登录态」与「浏览器扩展」拆回两个页签（`#ext` 直达扩展页）；扩展安装指引还原了窗口标签栏、工具条（导航箭头 / 地址栏 / 固定图标在拼图左侧 / 头像 / ⋮）、Edge 独立版式（大标题「扩展」、搜索框、我的扩展、开发人员选项、已安装的扩展、Edge 菜单提示与「获取 Microsoft Edge 扩展」）。

- **关于面板新增「Q&A」页（v1.26.4）**：16 条折叠问答，分使用 / 隐私与登录态 / 下载与文件 / 故障与更新四组；页脚与标签栏都有入口，批量页「关于清影」同步可见。安装指引里的 Chrome / Edge 图标换成官方 SVG（Edge 文案同步为「扩展 / 我的扩展 / 管理扩展」）。

- **扩展安装指引 v1.26.3**：按真实界面重排（拼图/固定图标在地址栏右侧、Chrome 开发者模式在右上、Edge 在左上、Edge 加载按钮文案、拼图下拉与扩展卡片、选择文件夹弹窗），改为 8 步并新增「上一步 / 下一步 ›」与进度点手动翻看；文件夹路径仍实时读 `/api/extension/status.path`。

- 登录态与浏览器扩展合并为一个「登录态 · 扩展」页：扩展安装收进页内折叠卡片；页内可按扩展 ID `hfafbgpmiekmcbiedfneedlmlfhnofep` 一键唤醒（`externally_connectable` + 扩展 1.3.0 自开 popup `?auto=1` 自动发送）；没装扩展时给 3 步引导。`#ext` 直达该页并展开。
- 页面/批量页新增离线横幅：每 3 秒 ping，断线显示「清影服务未在运行 · 请重新打开启动器」，按钮「重新启动清影」走 `qying://start`（mac 启动器已注册该协议并会拉起服务；Windows 端待接入注册表注册）。
- 启动器：退出前确认「退出会停止清影服务…保持运行（默认）」；首次就绪提示（Windows 托盘气泡「清影已在托盘运行，关掉网页不影响，别退出这个图标」，macOS 弹窗「清影已就绪，菜单栏小图标就是它的后台」），只出现一次；菜单项改名「退出（会停止服务）」；`start.bat` 增加「运行期间请不要关闭这个窗口」提示；开机自启保持默认关闭（可在关于里打开）。

- **生命周期绑定（macOS launcher v1.8 / qingying_run.py）**：启动器以 `qingying_run.py --parent-pid <launcher pid>` 启动服务，`qingying_run.py` 每 0.6 秒检查父进程（`getppid` 变成 1 或 pid 不存在）→ 立即停掉解析/页面两个子服务并退出；反过来启动器监听服务进程退出（非自身主动停止时）→ 启动器也退出。实测：`kill -9` 启动器 4 秒内 8070/8051 释放、无残留进程；`pkill qingying_run.py` 后启动器自动退出。

- **服务恢复后的刷新策略（v1.8.3）**：网页点「重新启动清影」→ 启动器只拉起服务、**不再新开标签页**；页面自己 ping 到恢复后：若页面空闲（`#result` 无内容、输入框空、无弹层 / 批量页无解析行 / 无下载队列）则 `location.reload()` 原地刷新；若已有结果或任务在跑，则只隐藏横幅并刷新登录态/历史/队列数据，不打断当前页。

## 历史版本升级到 v1.30

| 当前版本 | 升级方式 |
|---|---|
| v1.20 | 原装启动器只支持增量补丁（且不会通过补丁替换自身启动器）、没有「无补丁自动回退完整包」。请手动下载 v1.30 Windows 完整包（QYing-Local-v1.30-windows-portable.zip）覆盖安装；按安装逻辑覆盖不会清理 vendor-media-parser/data、cookies.txt、.env、下载记录与缓存（该版本覆盖路径未单独做数据哨兵实测）。 |
| v1.21–v1.26 | 原装启动器可在「检查更新」中直接升级到 v1.30：命中对应版本的直达增量补丁（逐版本隔离实机升级验证，含 data/cookies/.env 哨兵核对）。 |
| v1.27 | 原装启动器可在「检查更新」中直接升级到 v1.30（命中 v1.27→v1.30 增量补丁）。 |

> 说明：v1.30 Windows 完整包用于首次安装、重装与手动修复；`-from-1.2x-patch.zip` 是给应用内更新用的增量补丁，不能当安装包用。**macOS 只支持以 v1.30 为起点**：v1.30 之前的 macOS 包没有更新器，不提供应用内升级；旧用户请先自行备份个人数据，再安装 v1.30 的 macOS 完整包，并按包内 `README-macOS.txt` 的数据保留说明恢复必要数据（`.venv` 由新包重建，不要复制）。清单中的 SHA256 仅用于文件完整性核对，不是代码签名或发布者身份认证。更完整的版本说明见 [docs/v1.30-release.md](docs/v1.30-release.md)。
> 已知限制：旧启动器（v1.20–v1.27 原装）在「补丁内 exe 损坏」等极端情况下没有新启动器握手回滚能力（属旧架构限制）；Windows 与 macOS 均未做代码签名（macOS 为 ad-hoc 签名，首次打开需右键「打开」；该首次打开流程尚未在干净用户环境实测），SmartScreen / Gatekeeper 可能提示未知发布者。macOS 启动器**仅 arm64**（Apple Silicon），Intel 暂不支持；macOS 包自带 Python 与依赖，无需安装 Python。
