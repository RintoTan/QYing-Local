# 清影 Qingying · 项目入口

> 当前版本 **v1.8**（2026-12-28）· 文档与项目整理到 2026-12-29

## 哪个文件是「已经打包好的成品」？

**`release/清影-Windows-免安装.zip`**（77.8 MB）—— 这就是打包好的 Windows 免安装版，直接解压后双击里面的 `start.bat` 就能用，也可以直接发给别人。

```
release/清影-Windows-免安装.zip          ← 唯一对外成品（Windows，v1.8，内嵌 Python 3.11 + 全部依赖）
release/清影-产品片-v7-4K60.mp4          ← 介绍片成片（4K60）
release/清影-产品片-v7-1080p60.mp4       ← 介绍片成片（1080p60）
release/清影-产品片-v7-封面.png          ← 介绍片封面
release/清影-Cookie助手-v1.0.0.crx       ← 「清影 Cookie 助手」扩展单文件包（CRX3，内容同 app/extension）
```

> sha256 校验文件目前不生成、也不维护（需要时再单独生成）。

## 项目地图（唯一副本：`AccioWork/清影/`）

| 想找什么 | 在哪里 | 说明 |
|---|---|---|
| 打包好的成品 | `release/清影-Windows-免安装.zip` | 分发用；解压 → 双击 `QYingLocal.exe`（推荐，托盘守护；`start.bat` 保留兜底） |
| 桌面启动器 | `launcher/` | `QYingLocal.cs` + `app.ico` + `build.ps1`，编出 `app/QYingLocal.exe`（同一 exe 自动识别开发 / 免安装模式） |
| 正在开发的源码 | `app/` | 开发模式双击 `app/QYingLocal.exe` 或 `app/start.bat`（热重载）；源码改完要重新同步进 zip，方法见开发文档 §10 |
| 免登录 Cookie 扩展 | `app/extension/` | 「清影 Cookie 助手」：从已登录的日常浏览器一键发送 Cookie 给本机清影；加载方法见下 |
| 开发文档（唯一） | `清影-开发文档.md` | 架构、API、Cookie 获取器、打包、测试、换机清单都在这里 |
| 给用户看的说明 | `app/使用说明.txt` | 与成品包内同版 |
| 界面验收截图 | `docs/screenshots-v1.8/` | v1.8 验收截图 10 张（登录态面板 + 闪屏修复 + Logo 浅色/深色） |
| 介绍片源工程 | `video/` | `video/preview-v7/` 时间线 + 渲染脚本；成片在 `release/` |

## 常用操作

- **开发运行**：双击 `app\QYingLocal.exe`（或 `app\start.bat`）；停止：右键托盘图标 →「停止并退出」（或双击 `app\stop.bat`）。地址 `http://127.0.0.1:8070`；启动器日志在 `app\launcher.log`。
- **使用成品包**：解压 `release/清影-Windows-免安装.zip` 后双击包内 `QYingLocal.exe`（不要直接在压缩包里点）；托盘右键可打开 / 重启 / 停止并退出 / 查看日志。`start.bat` 保留作兜底。
- **重新编译启动器**：`pwsh -File launcher\build.ps1`（用 Windows 自带 .NET Framework 4.8 的 `csc.exe`，产物 `app\QYingLocal.exe`，约 97 KB）。
- **登录态（跳过登录）**：推荐装浏览器扩展「清影 Cookie 助手」（源码在 `app/extension/`，免安装包里是 `extension/`）：Edge 打开 `edge://extensions`（Chrome 用 `chrome://extensions`）→ 开「开发人员模式」→「加载解压缩的扩展」→ 选 `app/extension` → 点扩展图标「一键获取并发送到清影」，直接读取日常浏览器里已登录的 Cookie。也可以直接拖入单文件包 `release/清影-Cookie助手-v1.0.0.crx` 安装（Edge 需允许非商店来源，Chrome Windows 默认会拦截；装不上就用上面的文件夹方式）。
- **登录态（其他方式）**：页面右上角「关于清影 → 登录态」，可点「登录获取」在独立小窗登录后自动读取，也可粘贴 Cookie / 导入 cookies.txt、JSON。
- **重新打包**：先把 `app/` 改动同步进 zip（需要时再按需生成 sha256），步骤见 `清影-开发文档.md` §10。

## 唯一性与清理状态

- 根目录曾经有的 `AccioWork/清影.zip`（v1.7 整项目旧备份，236 MB）和 `app/.venv-mac.bak/`（旧 Mac 环境，159.5 MB）已于 2026-12-29 移入回收站；现在只保留 `清影/` 这一份项目。
- `release/`、`app/.venv/`、日志、缓存不入 git（见 `.gitignore`）；成品以 `release/` 里实际文件为准。
- `.gitattributes` 固定 `*.bat` 为 CRLF，避免 Windows 批处理再出现换行解析问题。
