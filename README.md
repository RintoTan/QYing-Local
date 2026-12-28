# 清影 Qingying · 项目入口

> 当前版本 **v1.16**（2026-12-29）· 文档与项目整理到 2026-12-29

## 哪个文件是「已经打包好的成品」？

**`release/清影-Windows-免安装.zip`**（77.8 MB）—— 这就是打包好的 Windows 免安装版，直接解压后双击里面的 `QYingLocal.exe` 就能用，也可以直接发给别人。

```
release/清影-Windows-免安装.zip          ← 唯一对外成品（Windows，v1.16，QYingLocal.exe v1.5，内嵌 Python 3.11 + 全部依赖）
release/清影-产品片-v7-4K60.mp4          ← 介绍片成片（4K60）
release/清影-产品片-v7-1080p60.mp4       ← 介绍片成片（1080p60）
release/清影-产品片-v7-封面.png          ← 介绍片封面
release/清影-Cookie助手-v1.0.1.crx       ← 「清影 Cookie 助手」扩展单文件包（CRX3，内容同 app/extension）
```

> sha256 校验文件目前不生成、也不维护（需要时再单独生成）。

## 项目地图（唯一副本：`AccioWork/清影/`）

| 想找什么 | 在哪里 | 说明 |
|---|---|---|
| 打包好的成品 | `release/清影-Windows-免安装.zip` | 分发用；解压 → 双击 `QYingLocal.exe`（推荐，托盘守护；`start.bat` 保留兜底） |
| 桌面启动器 | `launcher/` | `QYingLocal.cs` + `app.ico` + `app.manifest`（DPI）+ `build.ps1`，编出 `app/QYingLocal.exe` v1.5（托盘守护、DPI 感知、托盘菜单深色 / 浅色跟随系统 + 安全边距留白、关于窗口含重启与开机自启；同一 exe 自动识别开发 / 免安装模式） |
| 正在开发的源码 | `app/` | 开发模式双击 `app/QYingLocal.exe` 或 `app/start.bat`（热重载）；源码改完要重新同步进 zip，方法见开发文档 §10 |
| 免登录 Cookie 扩展 | `app/extension/` | 「清影 Cookie 助手」v1.0.1：从已登录的日常浏览器一键发送 Cookie 给本机清影；在程序里「关于清影 → 浏览器扩展」安装/卸载 |
| 开发文档（唯一） | `清影-开发文档.md` | 架构、API、Cookie 获取器、扩展管理与 DPI、打包、测试、换机清单都在这里 |
| 给用户看的说明 | `app/使用说明.txt` | 与成品包内同版 |
| 界面验收截图 | `docs/screenshots-v1.16/`、`docs/screenshots-v1.15/`、`docs/screenshots-v1.14/`、`docs/screenshots-v1.13/`、`docs/screenshots-v1.12/`、`docs/screenshots-v1.11/`、`docs/screenshots-v1.10/`、`docs/screenshots-v1.9/`、`docs/screenshots-v1.8/` | v1.15 新工具栏 / cookies 格式说明 / B 站 1080P 结果卡；v1.14 登录态工具栏（刷新按钮 + 已刷新提示）；v1.13 托盘菜单安全边距版（常态 / 悬停）+ 关于窗口 v1.5；v1.12 关于窗口（深 / 浅，含重启与开机自启）；v1.11 新版向导弹窗 + 关于启动器窗口 + 紧凑托盘菜单；v1.10 托盘菜单深色 / 浅色各 2 张；v1.9 扩展设置页 9 张；v1.8 登录态面板 + Logo 10 张 |
| 介绍片源工程 | `video/` | `video/preview-v7/` 时间线 + 渲染脚本；成片在 `release/` |

## 常用操作

- **开发运行**：双击 `app\QYingLocal.exe`（或 `app\start.bat`）；停止：右键托盘图标 →「停止并退出」（或双击 `app\stop.bat`）。地址 `http://127.0.0.1:8070`；启动器日志在 `app\launcher.log`。
- **使用成品包**：解压 `release/清影-Windows-免安装.zip` 后双击包内 `QYingLocal.exe`（不要直接在压缩包里点）；托盘右键可 打开清影 / 浏览器扩展… / 重启 / 停止并退出 / 查看日志。`start.bat` 保留作兜底。
- **重新编译启动器**：`pwsh -File launcher\build.ps1`（Windows 自带 .NET Framework 4.8 的 `csc.exe`，产物 `app\QYingLocal.exe` v1.5，约 120 KB；带 `app.manifest` Per-Monitor V2 DPI 感知，托盘菜单按 125% / 150% / 200% 缩放重排并跟随 Windows 深色 / 浅色、文字按整行上下居中、四周对称安全边距（文字离边框约 26 逻辑像素）、悬停胶囊内缩圆角、容器圆角 + 1px 描边；「关于启动器」是自绘设置窗口：Logo、版本、清影版本 / 运行模式 / 页面地址 / Python / 日志、开机自启开关（默认关）、关闭 / 重启 / 查看日志 / 打开清影）。
- **启动器设置（右键托盘 →「关于启动器」）**：「开机自启」开关默认关闭，开启后写当前用户的 `HKCU\…\Run`，登录后只起托盘不弹浏览器；「重启」按钮直接重启清影服务。（`qingying://` 协议已于 v1.12 按用户要求移除，启动器启动时会自动清掉旧注册。）
- **浏览器扩展（推荐）**：页面右上角「关于清影 → 浏览器扩展」（或托盘菜单「浏览器扩展…」）→ 点「安装到 Edge / Chrome」→ 弹窗先说明扩展会读什么 → 继续后清影打开新窗口并自动在地址栏进入 `edge://extensions/`，同时把 `extension` 目录复制到剪贴板 → 在扩展页打开「开发人员模式」→「加载解压缩的扩展」→ 地址栏 Ctrl+V 粘贴路径回车 → 清影自动检测到「装好了」。卸载在同一页点「卸载…」按提示在扩展页删除，自动检测。也可以手动：Edge 打开 `edge://extensions` → 开发人员模式 → 加载解压缩的扩展 → 选 `app/extension`；或拖入 `release/清影-Cookie助手-v1.0.1.crx`（Edge 需允许非商店来源，Chrome Windows 默认拦截，装不上就用文件夹方式）。
- **登录态（其他方式）**：页面右上角「关于清影 → 登录态」，可点「登录获取」在独立小窗登录后自动读取，也可粘贴 Cookie / 导入 cookies.txt、JSON；工具栏橙色按钮「安装扩展一键获取」直达扩展页，「导入 cookies.txt / JSON」为旁边的普通按钮（cookies.txt Netscape 7 列 / Cookie-Editor JSON / Cookie 头的格式与示例写在折叠说明里），右侧「刷新」随时重读各平台状态，点「清除」后会立刻重拉服务端状态对齐；工具栏「一键清除登录态」= 清掉登录浏览器数据 + 13 个平台已保存的 Cookie（先弹确认框）。登录态 / 浏览器扩展 / 更新与诊断三页点弹窗外空白需双击才关闭（防误触），其余页单击即可。
- **B 站清晰度**：没配 Cookie 时最高 720P；在「登录态」配好 B 站 Cookie 后自动改走 yt-dlp 的 DASH 流（1080P，H.264，音视频本机用 ffmpeg 合并成 MP4）；1080P+ / 1080P60 / 4K 属于大会员清晰度，需要大会员账号的 Cookie。
- **重新打包**：先把 `app/` 改动同步进 zip（见 `清影-开发文档.md` §10；当前不生成 sha256）。

## 唯一性与清理状态

- 根目录曾经有的 `AccioWork/清影.zip`（v1.7 整项目旧备份，236 MB）和 `app/.venv-mac.bak/`（旧 Mac 环境，159.5 MB）已于 2026-12-29 移入回收站；现在只保留 `清影/` 这一份项目。
- `release/`、`app/.venv/`、日志、缓存不入 git（见 `.gitignore`）；成品以 `release/` 里实际文件为准。
- `.gitattributes` 固定 `*.bat` 为 CRLF，避免 Windows 批处理再出现换行解析问题。
