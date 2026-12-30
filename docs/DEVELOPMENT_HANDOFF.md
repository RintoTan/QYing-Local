# 清影 QYing Local · 开发交接（换机主入口）

> 这份文件是"换一台设备继续开发"的第一入口。看完本节 + `DEVELOPMENT_SETUP.md`，就能在新机器上把项目跑起来。
> 稳定版架构/API/发布流程仍以 [`清影-开发文档.md`](../清影-开发文档.md) 为准（v1.26/v1.27 口径）。

## 1. 仓库与分支

| 项 | 值 |
|---|---|
| GitHub 仓库 | https://github.com/RintoTan/QYing-Local |
| Gitee 镜像（只有 `main`） | https://gitee.com/rinto-tan/qying-local |
| **继续开发用分支** | `dev/v1.28-review` |
| 本分支基准提交（Sprint 1A） | `a688ed01091dd45452bfe8c26b43c3beab1cef0b` |
| 本分支最新提交（checkpoint） | `24c3c351d250212c0a6c68afeca98fd0560e043e` — `chore: checkpoint v1.28 development handoff`（Sprint 1B-1 + 1B-1-R 代码 + 这组交接文档初版） |
| 当前 HEAD | 在上面这个 checkpoint 之后还有一次**仅文档**的提交（就是把你正在读的这一行与上面的 hash 写进来）；确切 HEAD 用 `git rev-parse HEAD` / `git log -1` 查看 |
| 线上稳定线 | GitHub `main` = 本地 `public` = `184feb5`（v1.27，已发 Release） |
| 本地其余分支 | `main`=`8519936`（开发主线，落后 dev 分支 1 个 Sprint 1A 提交）；`backup/pre-sync-v1.26`=`dc7f243`（同步前备份，只在旧机本地，未推远端） |

远端核对（推完应满足）：

```bash
git ls-remote origin refs/heads/dev/v1.28-review   # 应等于本地 git rev-parse HEAD
```

## 2. 当前开发状态

- 应用版本：`v1.28`（`app/qingying_web.py` 顶部 `VERSION`/`VERSION_DATE`），**开发版，未发布**；`version.json` 与 GitHub Release 仍是 v1.27。
- 工作区：干净（本 checkpoint 已提交全部 Sprint 1B-1 / 1B-1-R 改动与交接文档）。
- 阶段：Sprint 1（B 站多 P 链路）第一轮完成，**等待代码审查**；Sprint 1B-2 未开始。
- 运行中的服务、缓存、下载产物、`.venv`、Cookie 数据库、`release/` 打包物都**不入库**（见 §11）。

## 3. 最近几个 Sprint 的工作内容（摘要，细节见 `SPRINT_HISTORY.md`）

- **Sprint 1A**（`a688ed0`）：B 站解析链路优化。`_bili_meta` 一次 view 取全（含 owner/cover/desc）；`_bili_attach_parts` 新签名并在 yt 优先/vendor 回退两条路统一收尾；修复 `?p=N` 主 P 不一致；新增 `bvid/owner/total/current/p_requested/parts_fallback`。只改 `app/qingying_web.py`。
- **Sprint 1B-1**：B 站多 P 真实资源配置与严格匹配。新增 `POST /api/bili/options`（playurl 实查 + 240s 缓存 + 4 并发）；`_bili_pick(strict=True)` 不命中直接失败（`QUALITY_MISMATCH`/`CODEC_MISMATCH`）；前端配置面板改为"已选 P 的公共交集"动态生成、不可兑现项置灰、默认 1080P/H.264/M4A 保持不变；任务子项回传 `actual/codec_label/audio_mode`；仅音频不显示画质；打开面板不再逐 P 调 `/api/bili/stream`。
- **Sprint 1B-1-R**：边界修正。无效 CID 每页必回 `INVALID_CID`（不再永久 loading）；提示区「重新读取」只补失败/缺失页；`strict=False` 恢复原"最近档位"诊断策略；M4A 仅当存在 AAC(`mp4a.*`) 音轨时才声明并在下载端兜底校验；durl 单文件流的仅音频 MP3 真转码、M4A 明确 `AUDIO_UNAVAILABLE`；父任务收尾归一化异常线程；直链 `HTTP 403/410` 最多强制刷新一次 playurl 后重试（重跑严格匹配）。

## 4. 已确定的产品决策（不得擅自改变）

1. **现有功能优先于架构优化**；现有用户操作逻辑默认要保护。
2. 全局配置（清晰度 / 编码 / 音频）应用于**所有已选 P**；不做逐 P 独立配置。
3. 画质与编码**严格匹配**；不支持的配置必须**明确失败**，不得静默降级。
4. 默认仍为 **1080P / H.264 / M4A**；默认不可用时明确提示并要求改选，不自动替换。
5. 「自动最高」仍是可选项（不是默认）；`codec=any` 仍是可选项。
6. 单 P 失败不中断其他 P；父任务按失败数收尾。
7. B 站 vendor 回退必须保留（yt 失败才回退）。
8. 首页旧「合集 / 分 P」面板**保留**，暂不下线；以后再议是否合并入口。
9. `/batch` 遇到多内容链接的既定方案：**展开成多条独立下载项**（保留批量页，不强制跳首页）——已决定、**未实施**（Sprint 1B-3）。
10. B 站多 P 列表布局、勾选/全选/反选/清空、全局配置、父/子任务面板、行菜单、预览、查看实际画质、历史记录都要保留。
11. 不在公开仓库出现 AI 工具/模型名称；不生成 `.sha256` 文件（用户明确要求）；中文源码不用 PowerShell 整文件读写。

## 5. 尚未决定 / 暂停中的产品问题

- **视频 / 音频配置 UI 的最终交互方案未定** → Sprint 1B-2 暂停（取消即时性、任务面板信息等公共缺陷修复排在它之后）。
- 是否把"自动最高 / 自动编码"变成默认：**未决定**，现状保持显式默认 1080P/H.264/M4A。
- 是否下线旧「合集/分 P」面板：已决定"先保留"，何时合并入口未定。
- `/batch` 多内容展开的行内交互细节（如何标识"已展开 N 条"、是否保留原行）未定，待 Sprint 1B-3 设计。
- 抖音合集、AI 多产物（即梦/豆包/通义/元宝/小云雀）、X 多条目批量等平台能力扩展未排期（Sprint 4 方向）。
- macOS 侧所有近期改动未验证（含启动器 v1.8.4 与 v1.28 UI）。

## 6. 当前遗留问题（按级别）

| 级别 | 问题 | 备注 |
|---|---|---|
| P0 | `/batch` 多内容链接静默只下第一条 | 方案已定（展开），未实施 |
| P1 | `_run_yt_job` 硬编码 `127.0.0.1:8070` | 一行可改，属 Sprint 1B-2 |
| P1 | 取消不即时（`_stop_dl` 未接线）、YT 任务无取消接口 | Sprint 1B-2 |
| P1 | 三套任务系统/状态字段不一/无全局并发闸/任务仅内存 | Sprint 3 统一；1B-2 只做局部 |
| P1 | `entries[:12]` 截断无提示；`YT_SESSIONS` 30 分钟过期 | 1B-2 可加 `total/truncated` 与过期提示 |
| P2 | vendor `video_list` 语义混用；vendor 主下载不进任务/历史；B 站子任务无单条重试；`_job_pub` 不含 items；旧合集面板 B 站条目无标题 | Sprint 1B-2 / Sprint 2 |
| P2 | 文档版本漂移（README 徽章 v1.27、主文档 v1.26、Swift appVersion 1.26、使用说明一处 `.venv` 描述） | 发版时处理 |
| P3 | B 站行「⋮」菜单被底部悬浮条遮挡 | 既有布局 |
| 未验证 | 完全无 Cookie 的 vendor 回退全流程；真实 403 签名过期刷新；真实 durl 视频；1080P 档实际下载；macOS | 见 `SPRINT_HISTORY.md` |

## 7. 参考：关键代码入口（v1.28 新增/改动）

后端 `app/qingying_web.py`：

- `_bili_streams(bvid, cid, fresh=False)` — playurl 取流 + 240s 进程内缓存（键含 cookie 指纹）
- `_bili_aac`、`_bili_page_options` — 音频 AAC 判定、每页真实资源整理
- `POST /api/bili/options` — 每页返回 `ok / error_code / qualities[{qn,label,codecs,codec_labels}] / audio{modes,...}`；无效 CID → `INVALID_CID`
- `_bili_pick(streams, quality, codec, strict=False)` — 严格/诊断两套选档；返回 `audio_aac / durl / degraded`
- `_run_bili_batch_job` 内 `resolve()` + `work()` — 严格匹配、音频校验、403/410 单次刷新、`MERGE_FAILED`、收尾归一化
- `_bili_attach_parts`、`api_parse` — Sprint 1A 的 B 站入口收尾

前端 `app/static/index.html`（B 站多 P 面板）：

- `BQ/BC/BA`（文案表）、`BQN/BCC`（值映射）
- `bpOptState / bpRetryableCount / bpEnsureOpts(d, retry) / bpCommonAvail / bpCfgProblem / bpCfgPaint`
- `biliPlanBlock / wireBiliPlan / bpRowAct / bpStartJob / bpWatchJob`

## 8. 新设备恢复步骤（最短路径）

```bash
git clone https://github.com/RintoTan/QYing-Local.git
cd QYing-Local
git checkout dev/v1.28-review
git pull origin dev/v1.28-review
git log -1 --oneline          # 确认是 checkpoint 提交
```

**Windows（PowerShell）**

```powershell
cd app
python -m venv .venv
.venv\Scripts\python.exe -m pip install -U pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe qingying_dev.py     # 或双击 start.bat（热重载开发模式）
```

浏览器打开 `http://127.0.0.1:8070`；停止：`app\stop.bat` 或 `.venv\Scripts\python.exe qingying_run.py --stop`。

**macOS**

```bash
cd app
python3 -m venv .venv
.venv/bin/python -m pip install -U pip
.venv/bin/python -m pip install -r requirements.txt
./start.command                               # 冷启动（起 8051 + 8070 并开浏览器）
# 想要热重载：QINGYING_NO_BROWSER=1 .venv/bin/python qingying_dev.py
```

冷启动不自动开浏览器：`QINGYING_NO_BROWSER=1 .venv/bin/python qingying_run.py`。

冒烟检查：

```bash
curl -s http://127.0.0.1:8070/api/ping          # {"ok":true,"version":"1.28",...}
curl -s http://127.0.0.1:8051/api/health        # 解析引擎健康
curl -s http://127.0.0.1:8070/api/diag          # 依赖/ffmpeg/yt-dlp/代理/Cookie 一览
```

环境细节、依赖说明、常见故障见 [`DEVELOPMENT_SETUP.md`](DEVELOPMENT_SETUP.md)。

## 9. 下一步从哪里继续

1. 先读 `DEVELOPMENT_STATUS.md` §8 与 `SPRINT_HISTORY.md` 的"未验证 / 遗留"。
2. 审查：`git diff a688ed0..HEAD -- app/qingying_web.py app/static/index.html`。
3. 如果继续写代码，从 **Sprint 1B-2** 开始（建议顺序）：
   - `_run_yt_job` 端口改为读配置/环境，不再写死 8070
   - 取消即时性：把 `_stop_dl` 换成按 job 的取消令牌，chunk 级检查
   - `_job_pub` 补 `items`（批量页能看到子项）
   - `yt_parse` 返回 `total/truncated` 并前端提示
   - `parts_fallback/p_requested` 前端提示（Sprint 1A 写入了但没人读）
4. 然后 Sprint 1B-3（`/batch` 多内容展开，方案已定）、Sprint 2（统一多内容适配层，先 YouTube）。
5. 发版动作（改 `VERSION`→`version.json`→README→打包→补丁→Release）见主文档 §9.3，**不要提前做**。

## 10. 需要通过 GitHub 以外方式准备的东西

- Python 3.12（新机自装）。
- `app/.venv/`：必须在新机重建（venv 与本机路径绑定）。
- FFmpeg：**不需要单独安装**，`pip install -r requirements.txt` 会装 `imageio-ffmpeg`（自带 ffmpeg 二进制）；系统 ffmpeg 仅在调试时可选用。
- QuickJS：`app/tools/qjs/qjs(.exe)` 已入库，克隆即有。
- 依赖版本：`app/requirements.txt`（Windows / macOS 通用，含 Windows 需要的 `tzdata`）。
- 代理：访问 YouTube / Google / X 需要。写到环境变量或 `app/vendor-media-parser/.env` 的 `QINGYING_PROXY=http://127.0.0.1:<你的端口>`（本机当时是 `http://127.0.0.1:7890`）；不配则直连。
- 登录态 Cookie：面板「关于清影 → 登录态」重新粘贴，或扩展采集；文件 `app/vendor-media-parser/cookies.txt`、`.env`、`data/media_parser.db` **都不入库**，不会随 Git 同步。
- 发 Release 需要：`gh auth login`（GitHub）、Gitee 令牌放本机凭据管理器；这两个不在仓库里。
- `release/` 打包产物、`video/*/frames`、`docs/screenshots-*` 之外的本地截图/日志都不入库。

## 11. 不能通过 Git 恢复 / 不会同步的内容

| 项 | 原因 |
|---|---|
| `app/.venv/` | 机器绑定，重建即可（`.gitignore` 已忽略） |
| `app/cache/`（yt 缓存、下载中间件、内置登录浏览器数据） | 运行产物 + 敏感，已忽略 |
| `app/web.log`、`app/parser.log`、`*.log`、`.qingying-dev.pid` | 运行产物，已忽略 |
| `app/vendor-media-parser/.env`、`cookies.txt`、`data/`、`logs/` | 敏感/运行数据，已忽略 |
| `release/`（Windows zip、补丁、成片） | 大体积打包物，可本地重打，已忽略 |
| `.keys/`（扩展签名私钥）、`launcher/*.bak.exe` | 敏感/备份，已忽略 |
| 下载到 `下载/` 的文件、history 里指向的本地文件 | 用户数据，不在仓库 |
| Gitee `main` 的 v1.28 内容 | Gitee 只镜像 `main`（v1.27），`dev/v1.28-review` 只在 GitHub |

## 12. 相关文档

| 文件 | 用途 |
|---|---|
| [`DEVELOPMENT_STATUS.md`](DEVELOPMENT_STATUS.md) | 项目定位/技术栈/目录/模块/当前分支/已完成内容/已知问题/下一步（速览） |
| [`DEVELOPMENT_HANDOFF.md`](DEVELOPMENT_HANDOFF.md) | 本文件：换机主入口、决策、遗留、恢复步骤 |
| [`DEVELOPMENT_SETUP.md`](DEVELOPMENT_SETUP.md) | Windows / macOS 环境安装、依赖、启动、调试、测试 |
| [`SPRINT_HISTORY.md`](SPRINT_HISTORY.md) | Sprint 1A / 1B-1 / 1B-1-R 的目标、实现、验证、未验证、遗留 |
| [`FEATURE_PROTECTION.md`](FEATURE_PROTECTION.md) | 已交付功能与用户操作逻辑保护清单（每次改动前先读） |
| [`../清影-开发文档.md`](../清影-开发文档.md) | 稳定版唯一主文档（架构、API、打包、发布、FAQ） |
| [本地项目地图.md](本地项目地图.md) | 哪些文件是成品、哪些是源码 |
