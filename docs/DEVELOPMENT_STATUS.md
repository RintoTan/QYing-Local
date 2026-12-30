# 清影 QYing Local · 开发状态总览

> 更新：2026-12-30 ｜ 当前开发分支 `dev/v1.28-review` ｜ 应用版本 `v1.28`（**开发版，未发布**）｜ 线上最新 `v1.27`
>
> 本页只做"当前状态"速览。稳定版的架构、API、发布流程、打包细节见 [`清影-开发文档.md`](../清影-开发文档.md)（v1.26/v1.27 口径）。
> 换机请直接看 [`DEVELOPMENT_HANDOFF.md`](DEVELOPMENT_HANDOFF.md)；环境安装看 [`DEVELOPMENT_SETUP.md`](DEVELOPMENT_SETUP.md)。

## 1. 项目定位

- 本机运行的个人工具：粘贴分享链接/分享文案 → 解析 → 拿到**无水印原片**（视频 / 图集 / 实况 / 封面 / 音频）。
- 覆盖 50+ 平台：内嵌解析引擎 `vendor-media-parser`（48 个具体解析器）+ yt-dlp 通道（YouTube / X / TikTok）。
- 全部请求只走 `127.0.0.1`；无账号体系、不上传文件、无广告。
- 分发形态：Windows 免安装 zip（`release/`，不入库）+ 两个平台各自的托盘/菜单栏启动器 + MV3 浏览器扩展。

## 2. 技术栈

| 层 | 技术 | 位置 |
|---|---|---|
| 页面后端 | Python 3.12 + Flask，单文件约 5200 行、56 个路由，监听 `127.0.0.1:8070` | `app/qingying_web.py` |
| 解析引擎 | 内嵌 `vendor-media-parser`（Flask，`API_ONLY=true`，48 解析器），`127.0.0.1:8051` | `app/vendor-media-parser/` |
| 下载/合并 | yt-dlp（yt 通道）+ `imageio-ffmpeg` 自带 ffmpeg（DASH 合并 / 抽音轨 / GIF）+ requests 流式代理 | 依赖见 `app/requirements.txt` |
| JS 运行时 | `mini-racer` + 自带 QuickJS 二进制 | `app/tools/qjs/qjs(.exe)` |
| 前端 | 原生 HTML/CSS/JS 单文件，无构建步骤 | `app/static/index.html`（4889 行）、`batch.html`（1083 行）、`records.html`（305 行） |
| Windows 启动器 | C# WinForms 托盘程序（v1.12） | `launcher/QYingLocal.cs`、`launcher/build.ps1` |
| macOS 启动器 | Swift 菜单栏程序（v1.8.4 源码） | `launcher/macos/QYingLocal.swift` |
| 浏览器扩展 | MV3「清影 Cookie 助手」1.3.0 | `app/extension/` |
| 本地数据 | 下载历史 JSON；vendor SQLite（登录态/配置） | `app/cache/`、`app/vendor-media-parser/data/`（均 gitignore） |

## 3. 目录结构（只列开发相关）

```
清影/
├─ app/
│  ├─ qingying_web.py      页面后端（解析编排 / 任务 / 代理下载 / 更新检查 / 诊断）
│  ├─ qingying_dev.py      开发热重载启动器（改后端自动重启、改前端自动刷新）
│  ├─ qingying_run.py      冷启动启动器（= 发布包行为），支持 --stop
│  ├─ start.bat / stop.bat / start.command
│  ├─ requirements.txt     Python 依赖
│  ├─ static/              index.html / batch.html / records.html
│  ├─ extension/           MV3 扩展
│  ├─ tools/qjs/           QuickJS 二进制
│  └─ vendor-media-parser/ 内嵌解析引擎（src/parsers 下 48 个解析器）
├─ launcher/               两个平台的启动器源码
├─ scripts/                publish_public.py（GitHub+Gitee 双推）、build_patch.py（增量补丁）
├─ docs/                   截图 + 项目地图 + 本交接文档组
├─ 清影-开发文档.md         稳定版唯一主文档（v1.26/v1.27 口径）
├─ version.json            发布清单（线上 v1.27）
└─ README.md
```

## 4. 核心模块

| 模块 | 关键位置 | 说明 |
|---|---|---|
| 解析编排 | `qingying_web.py` `POST /api/parse` | 平台判定 → B 站 / yt 通道（yt-dlp）/ vendor 通道 → 归一化成前端结构 |
| B 站多 P | `_bili_meta`、`_bili_attach_parts`、`POST /api/bili/options`、`_bili_streams`、`_bili_pick`、`_run_bili_batch_job`、`GET /api/bili/batch/<jid>`、`POST /api/bili/stream` | 一次解析统一配置批量执行：view 元数据 → 每 P 真实资源 → 严格选流 → 父任务 + 子任务 |
| 图集 / 实况 | `images[]`、`GET /api/gallery/zip`、`GET /api/live/livp` | 选择下载 / 打包 ZIP / LIVP 打包（JPG+MP4） |
| 任务系统 | `JOBS`（kind=`vendor` `images` `yt` `bili`）、`YT_TASKS`、`/api/jobs*`、`/api/yt/start`、`/api/yt/task/<tid>` | 详见 `SPRINT_HISTORY.md` 的"已知结构性问题" |
| 前端多 P 面板 | `index.html` `biliPlanBlock` / `wireBiliPlan` / `bpEnsureOpts` / `bpCfgPaint` | 全局配置由真实资源的公共交集生成，不可兑现项置灰 |
| 批量页 | `static/batch.html` | 多链接批量解析/下载（当前不识别多内容链接，见遗留问题） |
| 下载记录 | `/api/history`、`static/records.html` | 本地 JSON 历史 |
| 登录态 | `/api/cookie/*`、`/api/cookie/from_browser`、内置登录浏览器、扩展 | 面板保存到 vendor SQLite，即时生效，不写文件 |
| 更新 | `_update_fetch`（GitHub raw → GitHub API → Gitee raw → Gitee API）、启动器全量/补丁 | 发版流程见主文档 §9.3 |
| 诊断 | `GET /api/diag`、`GET /api/ping`、`8051/api/health` | 环境/依赖/代理/Cookie 状态 |

## 5. 当前分支和版本

| 分支 | HEAD | 说明 |
|---|---|---|
| `dev/v1.28-review` | 本 checkpoint 提交（`git rev-parse HEAD`） | v1.28 开发与审查分支，**当前工作分支** |
| `main`（本地） | `8519936` | 本地开发主线，落后 dev 分支一个 Sprint 1A 提交 |
| `public` / `origin/main` | `184feb5` | 线上稳定线 = v1.27（GitHub main 与 Gitee main 一致） |
| `backup/pre-sync-v1.26` | `dc7f243` | 同步 v1.27 前的备份 |

- 应用内 `VERSION = "1.28"`、`VERSION_DATE = "2026-12-30"`（开发版，`version.json` 仍是 1.27）。
- `README.md` 徽章、`version.json`、`清影-开发文档.md` 的版本号**未随 v1.28 更新**（属于发版动作，本轮不改）。

## 6. 当前已完成的开发内容

**线上 v1.27**（`184feb5`，已发布）：多平台解析、图集选择/打包、实况 LIVP、多 P/播放列表列表、批量页、记录页、登录态与扩展、更新规则 v3（补丁 + 全量）、Gitee 镜像回退、macOS 启动器 v1.8.4。

**v1.28 开发分支**（未发布）：

| 提交 | 内容 |
|---|---|
| `3aea629` `9dbfbfd` `a84d8b3` `95e1aa2` `8519936` | v1.28 前端/交互系列：分 P 与 YouTube 列表统一、实况 LIVP 与按住预览、图集选择式下载、每档视频预览、B 站多 P 重做（统一配置 + 父任务队列） |
| `a688ed0` | **Sprint 1A**：B 站解析链路优化（view 只取一次、yt 主通道统一、失败才 vendor 回退、`?p=N` 一致性） |
| 本 checkpoint 提交 | **Sprint 1B-1 + 1B-1-R**：B 站多 P 真实资源查询 `/api/bili/options`、严格画质/编码匹配（禁止静默降级）、动态全局配置、无效 CID 返回、失败页重试、诊断接口最近档位策略恢复、AAC/M4A 兼容性校验、durl 仅音频、父任务收尾归一化、403/410 单次刷新 + 本交接文档 |

## 7. 当前开发阶段

- 阶段：**Sprint 1（B 站多 P 解析/下载链路）第一轮完成，等待代码审查**（人工或外部审查意见）。
- 暂停点：**Sprint 1B-2 未开始**（公共任务缺陷修复；且"视频/音频配置 UI 的最终交互方案"尚未确定）。
- 后续计划（详见 `DEVELOPMENT_HANDOFF.md` §9）：
  1. Sprint 1B-2 公共任务缺陷（取消即时性、yt 任务端口硬编码、任务面板信息、列表截断提示等）
  2. Sprint 1B-3 `/batch` 多内容链接展开为多条独立下载项
  3. Sprint 2 统一多内容适配层（先 YouTube）
  4. Sprint 3 统一父子任务管理
  5. Sprint 4 扩展平台能力（X、抖音合集、AI 多产物）

## 8. 已知问题（截至本 checkpoint）

| 级别 | 问题 | 位置/说明 |
|---|---|---|
| P0 | `/batch` 页对多内容链接**静默只下第一条**（YouTube 播放列表 / X 多条目 / B 站多 P 回退） | `batch.html` `buildJobs`；已决定方案（展开成多条），未实施 → Sprint 1B-3 |
| P1 | `_run_yt_job` 硬编码 `http://127.0.0.1:8070` | 改端口/被占即失败 |
| P1 | 取消不即时：`_stop_dl` 从未置 True，YT 任务无取消入口 | 已观测：取消后仍在跑完当前流 |
| P1 | 任务系统三套（`JOBS` / `YT_TASKS` / bili 子任务），状态字段不统一、无全局并发闸、仅内存不落盘 | 见 `SPRINT_HISTORY.md` |
| P1 | `YT_SESSIONS` 30 分钟过期；`yt_parse` 条目 `entries[:12]` 静默截断（与 `/api/yt/playlist` 的 50 不一致） | — |
| P2 | vendor `video_list` 语义混用（清晰度变体被当成"视频 1..N"） | `parse.py` + 部分解析器 |
| P2 | 首页 vendor 主下载不进任务/历史；B 站子任务失败无单条重试；`_job_pub` 不返回 items | — |
| P2 | 首页旧「合集 / 分 P」面板与多 P 面板重复，且 B 站条目无标题 | 已决定保留，暂不下线 |
| P2 | 文档版本漂移：`README.md` 徽章 v1.27、`清影-开发文档.md` 顶部 v1.26、Swift 启动器 `appVersion` 写死 `1.26`、`app/使用说明.txt` 第 253 行仍提 `.venv`（实际发布包内是 `runtime/`） | 发版时一并处理 |
| P3 | B 站行「⋯」菜单会被底部悬浮条遮挡（触屏/鼠标点击被挡） | 既有布局问题 |
| — | 未验证：完全无 Cookie 的 vendor 回退全流程、真实 403 签名过期、真实 durl 视频、macOS 侧任何改动 | 见 `SPRINT_HISTORY.md` |

## 9. 下一步建议

1. 在审查分支上先看 `git diff a688ed0`（即 1B-1 + 1B-1-R 全部改动），确认无越界改动。
2. 决定 Sprint 1B-2 是否开工：建议先做 P1 中的 `_run_yt_job` 端口、取消即时性、`_job_pub` 补 items。
3. `/batch` 多内容展开（Sprint 1B-3）按已定方案 A 实施，需产品确认交互细节。
4. 发版时再动 `version.json` / README 徽章 / 主文档版本 / 打包补丁（流程见主文档 §9.3）。
