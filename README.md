# 清影 Qingying · Local

**粘贴一条分享链接，拿到无水印原片。** 抖音、小红书、快手、B 站、视频号、微博、知乎等 50+ 平台，以及 YouTube / X（Twitter）/ TikTok —— 无水印视频、图集、实况、封面、音频一次拿全。全部请求只经过 `127.0.0.1`：不需要注册账号，不上传文件，没有广告，也不限次数。

当前版本：**v1.17**（2026-12-29）· Windows 10 / 11 x64

![清影首页](docs/screenshots/home.png)

## 主要特性

- **原片直取**：拿的是平台给出的原始文件，不转码、不二次压缩、不带水印。
- **清晰度自选**：抖音多码率、B 站按档位、YouTube 多档（带真实体积），每档标注编码与大小。
- **B 站高画质**：配好 B 站登录 Cookie 后改走 DASH 音视频分离流，由内置 ffmpeg 在本机合并成 MP4，普通账号到 1080P，大会员账号可拿到 1080P+ / 1080P60 / 4K。
- **登录态提醒**：某平台还没配置登录态时，解析结果里会有一行轻提示，说明这个平台登录后能拿到什么（B 站 720P → 1080P、大会员 4K；抖音实况 / 短剧；小红书与视频号的内容权限等），不会把「登录」说成「必然更高画质」。
- **音频提取**：只要声音 → MP3（192 kbps）或 M4A（AAC 直取，体积更小）。
- **封面多尺寸**：探测封面候选的真实像素尺寸，按需挑最大或最小的一张。
- **多图 / 实况 / GIF**：一条链接里的多个媒体逐条列卡片；小红书实况保留动态画面；X 推文的 GIF 可在本机转成真正的 `.gif`（四档画质）。
- **登录态面板**：按平台粘贴浏览器 Cookie 即时生效；也可以点「登录获取」在独立小窗登录后自动读取；支持导入 `cookies.txt` / Cookie-Editor 导出的 JSON，自动按域名分发。全部只保存在本机。
- **浏览器扩展「清影 Cookie 助手」**：读取日常浏览器里已登录平台的 Cookie，一键发送给本机清影，不用重新登录。默认只读 Cookie、不碰网页，装不装都可以正常使用其它功能。
- **桌面启动器 `QYingLocal.exe`**：托盘守护、双击无黑窗启动，菜单可打开页面 / 浏览器扩展 / 重启 / 停止，托盘菜单跟随系统深色与浅色、按系统缩放适配高分屏；设置窗口里有开机自启开关（默认关闭）。
- **解析队列**：输入框里粘多条链接（≥2 条时出现「批量加入队列」）逐条串行解析；失败保留原因、可单条重试或移除；完成项点「查看」直接载入结果卡，队列存在本地，关页不丢。
- **下载记录**：视频 / GIF / 音频 / 图集 ZIP 下载完成后留档（文件名、平台、大小、时间），可重新下载、打开所在文件夹、删除；被 24 小时缓存清理的会标「文件已清理」。
- **合集 / 播放列表**：结果卡「合集 / 分P」用 yt-dlp 只读列表，可选前 10 / 20 / 50 条，逐条解析或全部加入队列。
- **图集打包与直链**：多图结果一键「打包下载 ZIP」；视频卡「复制直链」给出本机代理的绝对地址，可直接贴给 IDM / aria2 / 迅雷。
- **诊断与维护**：缓存占用可视并一键清空；「诊断情况」弹窗用条目卡片展示版本、系统、端口、服务状态、代理、ffmpeg / yt-dlp、登录态、扩展与缓存，下方可复制脱敏后的原始文本；检查更新直接读取本仓库的 [`version.json`](version.json)。
- **深色模式**：页面与托盘菜单跟随系统，也可以手动切换。

### 登录态与提醒

![登录态面板](docs/screenshots/login-panel.png)

### 解析结果里的登录态提示

![解析结果里的登录态提示](docs/screenshots/cookie-tip.png)

## 下载与运行（Windows 免安装）

1. 打开 [Releases](https://github.com/RintoTan/QYing-Local/releases/latest)，下载最新的 `QYing-Local-v1.17-windows-portable.zip`（解压后是「清影-Windows-免安装」文件夹，里面的 `QYingLocal.exe` 就是启动器）。
2. **解压后**双击里面的 `QYingLocal.exe`（不要直接在压缩包里点）。它会启动托盘程序、打开浏览器，页面地址固定是 <http://127.0.0.1:8070>。
3. 右上角托盘图标右键可以 打开清影 / 浏览器扩展… / 重启清影 / 停止并退出 / 查看日志 / 关于启动器；不想用启动器时，包里的 `start.bat` 也能启动，`stop.bat` 停止。

免安装包自带 Python 3.11 运行时与全部依赖（`yt-dlp`、`ffmpeg`、`quickjs` 等），**不需要另外安装 Python 或 Node**。

**要求与说明**

- Windows 10 / 11 x64。
- 正常情况下全程直连本机，不需要联网；只有解析 YouTube / X / TikTok 时才需要访问外网。需要代理时，在 `app/vendor-media-parser/.env`（免安装包内是 `vendor-media-parser/.env`）写 `QINGYING_PROXY=http://127.0.0.1:7890`，重启清影即可，`yt-dlp` 与 requests 共用。
- 登录态只存在本机的 `vendor-media-parser/data/media_parser.db`、`cookies.txt`，不会上传到任何地方。

## 浏览器扩展（可选）

扩展在 [`app/extension/`](app/extension)（免安装包里是 `extension/` 文件夹），Chromium 内核的 Edge / Chrome 通用：

- 推荐方式：页面右上角「关于清影 → 浏览器扩展」→ 按提示点「安装到 Edge / Chrome」。清影只负责打开浏览器扩展管理页、把扩展目录复制到剪贴板、每 2 秒检测是否装好；最后一步「加载解压缩的扩展」由你在浏览器里亲自确认，清影不会改动你的浏览器配置。
- 手动方式：Edge 打开 `edge://extensions`（Chrome 是 `chrome://extensions`）→ 打开「开发人员模式」→「加载解压缩的扩展」→ 选择 `app/extension` 目录 → 固定到工具栏，点图标即可「一键获取并发送到清影」。
- 它会读什么：只读受支持平台域名在当前浏览器里的 Cookie，只发到 `127.0.0.1:8070`；不改网页、不连外网、不上传。未登录的平台自动跳过，不会覆盖已经保存的配置。
- 其他浏览器：Firefox 需要单独打包并在 addons.mozilla.org 签名；Safari 只能在 macOS 上用 Xcode 转换。任何浏览器都可以用「导入 cookies.txt / JSON」这条通用路径。

## 从源码运行

需要 Python 3.10+（开发机用的是 3.12）。

```powershell
cd app
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe qingying_run.py            # 冷启动：解析服务 8051 + 页面 8070
.venv\Scripts\python.exe qingying_dev.py            # 开发热重载（改源码 / 页面自动重启、刷新）
.venv\Scripts\python.exe qingying_run.py --stop     # 停止
```

macOS 上建好 `.venv` 后双击 `app/start.command`。启动器 `QYingLocal.exe` 的源码在 [`launcher/`](launcher)，用 Windows 自带的 .NET Framework `csc.exe` 编译：`pwsh -File launcher\build.ps1`。

## 仓库结构

```
app/                       程序本体（薄后端 + 单文件前端 + 内嵌解析引擎）
  qingying_web.py            页面外壳：解析入口、下载代理、登录态、扩展管理、诊断、更新检查
  qingying_run.py            跨平台启动器（停旧服务 → 起解析服务 → 起页面 → 开浏览器）
  qingying_dev.py            开发热重载守护（不进发布包）
  static/index.html          全部界面（CSS / JS / 模板内联）
  extension/                 「清影 Cookie 助手」MV3 扩展
  vendor-media-parser/       内嵌解析引擎（MIT，见其 LICENSE）
  tools/qjs/                 quickjs-ng，给 yt-dlp 解 YouTube 的 JS 挑战
launcher/                  QYingLocal.exe 启动器源码（C# WinForms + DPI 清单 + 构建脚本）
docs/                      文档与截图
清影-开发文档.md            架构、API、打包、测试与历史记录（开发向，含本机打包路径说明）
version.json               更新检查源（见下文）
LICENSE                    MIT
```

> 仓库是精简后的发布源码：发布用的免安装包、逐版本验收截图、介绍片工程等大体积产物不放在仓库里，成品统一从 Releases 下载。

## 更新机制

- 仓库根目录的 [`version.json`](version.json) 是唯一的更新源，格式：

  ```json
  {
    "version": "1.17",
    "date": "2026-12-29",
    "notes": "这一版改了什么",
    "url": "https://github.com/RintoTan/QYing-Local/releases/latest"
  }
  ```

- 客户端「关于清影 → 更新与诊断 → 检查更新」会请求
  `https://raw.githubusercontent.com/RintoTan/QYing-Local/main/version.json`（可用环境变量或 `.env` 里的 `QINGYING_UPDATE_URL` 覆盖成镜像），把 `version` 与当前版本按数字比较：有新版本就显示版本号、更新说明和「前往下载 →」；已是最新则直接说明。
- 为什么不自动替换文件：Windows 上正在运行的程序无法覆盖自己，强行自更新容易把安装目录弄坏；所以只做「提示 + 打开 Releases」，由你解压覆盖。

- 增量补丁（v1.18 起）：`version.json` 的 `patch` 指向只含改动文件的补丁包（`from` 是本机当前版本时可用），`zip` 指向完整包。免安装包用户检查更新后会看到「一键更新到 vX.Y」：客户端下载补丁、校验 sha256、解包，再由托盘启动器在停服务后备份并覆盖（登录态、cookies.txt、缓存不动），失败自动回滚；不是免安装包运行或目录不可写时退回完整包 / 升级脚本。v1.19 起改为**由托盘启动器自己完成更新**（启动器 v1.7：读 version.json → 下载补丁并显示进度窗 → sha256 校验 → 停服务 → 备份 → 安装 → 重启 → 失败自动回滚）；网页只保留红点与「一键更新」按钮，点击后叫醒启动器并通过 `update/state.json` 显示同一步进度。启动器会在 `update/launcher.json` 写能力标记，旧启动器（v1.6）与没有启动器（start.bat）的情况自动走上面的旧流程。
- **多基线补丁（v1.21 起）**：`version.json` 的 `patches[]` 同时列出多份「从某个版本到最新」的补丁（各带 sha256），客户端按自己的版本挑对应那份；顶层 `patch` 保留给旧客户端。
- **启动器自更新（v1.21 起，启动器 v1.8+）**：补丁可以带新的 `QYingLocal.exe`——新版本自检通过后，启动器把正在运行的自己改名 `QYingLocal.old.exe` 让位、写入新 exe、延迟 2 秒拉起新启动器；改名失败会保留旧启动器并提示，不影响其它文件。
- **更新清单双通道（v1.22 起）**：`raw.githubusercontent.com` 的 CDN 有缓存；当它返回的版本不比当前新时会再查 GitHub API（`/repos/RintoTan/QYing-Local/contents/version.json`，不走 raw 缓存），取更高的一份。自定义 `QINGYING_UPDATE_URL` 时只用自己的源。

**发版步骤（维护者）**

0. 打包前先记上一版基线：`python scripts/build_patch.py snapshot <上一版>`；新包打好后 `python scripts/build_patch.py make <新版> --from <上一版>` 生成补丁并打印 sha256 / 大小，写进 `version.json` 的 `patch` 与 `zip`，补丁 zip 与完整包一起上传 Release。

1. 改 `app/qingying_web.py` 顶部的 `VERSION` / `VERSION_DATE`，更新界面「关于清影」里的版本徽标与更新日志。
2. 重新打包免安装 zip（见 `清影-开发文档.md` 的打包章节），在 GitHub 上新建 tag 与 Release，上传 zip。
3. 把 `version.json` 的 `version` / `date` / `notes` 改成新版本并提交到 `main`。客户端下次点「检查更新」即可看到。

## 免责声明

- 清影是本地解析与格式转换工具，不存储、不分发、不代理任何平台的内容；视频、图片、音频的版权归原作者与平台所有。
- 请只下载你拥有版权、已获授权，或平台明确允许保存的内容，并遵守对应平台的服务条款；不得用于商业转载、二次分发或规避付费与权限限制。
- 本工具不破解加密、不绕过付费墙和 DRM；部分内容因平台策略、地区或登录限制无法解析属于正常情况。平台接口随时可能变化，解析失败时欢迎反馈。
- 本工具按「现状」提供，不附带任何明示或暗示的担保。

## 许可与第三方组件

本项目代码以 [MIT License](LICENSE) 开源。内嵌的解析引擎 [media-parser](app/vendor-media-parser) 同样为 MIT；`yt-dlp`（Unlicense）、`ffmpeg`、`quickjs-ng`（MIT）等组件版权归各自作者，本项目仅做本机集成，不代表它们认可本工具的使用方式。
