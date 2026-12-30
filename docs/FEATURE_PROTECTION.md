# 清影 QYing Local · 现有功能与用户操作逻辑保护清单

> 每次改代码前先过一遍这份清单；改完用文末"回归自检"核对。
> 规则：**现有功能优先于架构优化**；要改变下面任何一条，必须先得到用户明确决定，并同步更新本文件。

## 1. 产品级硬规则（来自用户决策，不得自行改变）

| # | 规则 | 说明 |
|---|---|---|
| 1 | 现有功能优先于架构优化 | 不为"统一架构"牺牲已交付体验 |
| 2 | 现有用户操作逻辑默认保护 | 入口位置、操作顺序、按钮文案默认不动 |
| 3 | B 站多 P：全局配置应用于**所有已选 P** | 不做逐 P 独立配置 |
| 4 | 画质/编码**严格匹配** | 用户明确选的档位/编码必须精确命中，否则该 P 明确失败 |
| 5 | 不支持必须明确失败 | 禁止静默降级、禁止伪造可选档位 |
| 6 | 默认 `1080P / H.264 / M4A` | 不可用时提示并要求改选，不自动替换；「自动最高」只是可选项 |
| 7 | 单 P 失败不中断其他 P | 父任务按"完成 n / m，失败 k"收尾 |
| 8 | B 站 vendor 回退必须保留 | yt 失败才回退，回退结果标记 `parts_fallback` |
| 9 | 首页旧「合集 / 分 P」面板保留 | 暂不下线、暂不合并入口 |
| 10 | `/batch` 多内容链接：既定方案是**展开成多条独立下载项** | 已决定，未实施（Sprint 1B-3）；实施前不得改成别的方案 |
| 11 | 不把不支持的能力伪装成支持 | 例：不得因解析字段里出现 `video_list` 就宣称多内容下载可用 |
| 12 | 不动其他平台 | 改 B 站不改 YouTube/X/抖音/快手；改前端不顺手重排别处 |
| 13 | 公开仓库不出现 AI 工具/模型名称 | 提交信息、文档、注释都不写 |
| 14 | 不生成 `.sha256` 文件 | 用户明确要求（除非再次明确要求） |
| 15 | 含中文源码不用 PowerShell 整文件读写 | 用 `edit` 工具或 Python `io.open(newline='')`，避免吞换行 |
| 16 | 未经用户同意不 commit / push / 发 Release / 改版本号 | 开发轮次默认留在工作区 |

## 2. 功能保护清单（按模块）

### A. 解析

| 功能 | 现状要点 | 保护点 |
|---|---|---|
| 50+ 平台解析 | `vendor-media-parser` 48 个解析器 + yt-dlp 通道（YouTube / X / TikTok） | 平台覆盖不能减；单平台失败要有可读错误 |
| B 站解析入口 | `_is_bili` → `_bili_meta` 一次 view → `yt_parse` 主通道 → 失败才 vendor；`?p=N` 识别当前 P | view 只能请求一次；回退链顺序不能反；`?p=N` 必须对 |
| 图集 / 实况识别 | 后端产出 `images[]`（`src/raw/download/live/live_raw/gif`） | 封面与首图去重（`cover_same`）；实况标记不能丢 |
| 错误提示 | `friendly()` 对小红书/快手 Cookie 缺失给引导文案 | 文案不能退化成"解析失败" |
| 文件大小补齐 | `_probe_size` / `_fill_sizes`（HEAD → Range） | 不要重复探测、不要阻塞主流程 |

### B. 下载、预览、图集、实况

| 功能 | 现状要点 | 保护点 |
|---|---|---|
| 视频多档下载 | 清晰度 chips + 音频 chips（M4A/MP3）+ 仅音频 | 档位要与真实 formats 对应；仅音频不得显示为视频画质 |
| 每档视频预览 | 每个格式带 `preview`（分轨档为无声视频），灯箱内可切预览档并按当前档下载 | 默认选最高；预览不额外下载整片 |
| 图集 | 默认**不**多选；工具条「下载全部 N 张 / 打包 ZIP / 选择下载」；选择模式才有勾选+全选+下载所选+打包所选+取消 | 不得改回"默认全选"（用户明确否决过） |
| 打包 ZIP | `GET /api/gallery/zip` | 文件名与顺序稳定 |
| 实况 | 徽标用 Apple 三环图标；灯箱「按住查看」淡入播放；下载三选项：**下载JPG图片 / 下载MP4视频 / 下载LIVP实况** | 文案与顺序不变；LIVP = `IMG_000N.jpg|.heic` + `IMG_000N.mov` 打包 |
| 下载记录 | `GET /api/history` + `records.html` | 成功任务要写历史（含 title/platform/size/kind） |
| 本地代理下载 | `/api/download`、`/api/media`（补 Referer/UA，支持 Range） | 不能改成暴露源站直链 |

### C. B 站多 P（v1.28，本分支重点）

| 功能 | 现状要点 | 保护点 |
|---|---|---|
| 面板布局 | 「下载配置 / 分 P 列表 / 底部条 / 父任务面板」 | 四段结构、位置不变 |
| 选择操作 | 行勾选、全选、反选、清空、折叠（>5 行）、行菜单（单独下载 / 单独播放 / 查看实际画质） | 操作方式不变；折叠阈值不变 |
| 配置面板 | 三行 chips（清晰度/视频编码/音频格式）+「仅音频」开关 | 选项由 `/api/bili/options` 真实资源公共交集生成；不可兑现置灰 + 红字提示；读取中禁用；默认 1080P/H.264/M4A |
| 提交与校验 | 前端 `bpCfgProblem` 先拦；后端 `_bili_pick(strict=True)` 再校验 | 双重校验；不得只靠前端 |
| 父/子任务 | `kind=bili` 父任务 + 每 P 子项；`/api/bili/batch/<jid>`；面板显示每项状态/百分比/实际画质·编码·音频模式 | 子项字段 `actual / codec_label / audio_mode / error_code` 不能删；单 P 失败不影响其他 |
| 失败语义 | `QUALITY_MISMATCH / CODEC_MISMATCH / STREAM_UNAVAILABLE / AUDIO_UNAVAILABLE / DOWNLOAD_FAILED / MERGE_FAILED / UNKNOWN` | 不得把原因混成"下载失败" |
| 无效 CID | options 仍返回该页 `INVALID_CID` | 不能跳过该页（否则前端永久 loading） |
| 失败重试 | 提示区「重新读取」，只请求失败/缺失页 | 已成功页不重发；`INVALID_CID` 不重发 |
| 直链刷新 | 403/410 最多强制刷新一次 playurl，再跑严格匹配 | 不得无限重试、不得改用户配置 |
| 缓存 | `_bili_streams` 240s 缓存，键含 cookie 指纹 | 失败不缓存；不得返回伪造数据 |

### D. 其他平台多内容

| 功能 | 现状要点 | 保护点 |
|---|---|---|
| YouTube 播放列表 | `yt_parse` → `parts[]`（最多 12 条）；逐条选画质/全选/下载所选（前端串行） | 不要顺手改成别的下载路径；Sprint 2 才接统一层 |
| X 多视频推文 | `multiBlock`：每项 GIF 4 档 / MP4 档位 / 生成 GIF / 下载 MP4 / 提取音频 / 分享 / 定位 | 每项独立操作保留 |
| 抖音合集 / 放映厅 | vendor `video_list` → 首页「更多视频」按钮墙 | 现状可点可下（走代理）；不得谎称有批量能力 |
| 旧「合集 / 分 P」面板 | 首页「更多 → 合集 / 分 P」→ `/api/yt/playlist` → `listPanel` + legacy `QUEUE` | 保留入口（用户决定不下线） |

### E. 批量页 `/batch`

| 功能 | 现状要点 | 保护点 |
|---|---|---|
| 批量解析/下载 | 独立页面；图片整行 zip、yt 走 `/api/yt/start`、vendor 走 `/api/jobs`；统一清晰度/类型批量设置 | 独立入口不变（用户否决过并入首页）；并发上限 1–5 |
| 多内容链接 | 当前只下第一条（已知 P0） | 修复时按"展开成多条独立下载项"方案；不要改成跳首页 |

### F. 登录态与扩展

| 功能 | 现状要点 | 保护点 |
|---|---|---|
| 面板登录态 | 「关于清影 → 登录态」粘贴 Cookie → vendor SQLite `system_settings` 即时生效 | 不得要求改文件/重启；不得把 Cookie 写进仓库 |
| 内置登录浏览器 | `CACHE_DIR/login-browser`；「清除登录浏览器数据」 | 清除入口保留；不随缓存清理误删 |
| 扩展「清影 Cookie 助手」 | MV3 1.3.0，`/api/cookie/from_browser` 写入 | 扩展页面入口、安装指引步骤保留 |
| 弱提醒 | 需要登录态的平台解析失败时给引导 | 文案不能删 |

### G. 更新、启动器、打包

| 功能 | 现状要点 | 保护点 |
|---|---|---|
| 更新检查 | `_update_fetch`：GitHub raw → GitHub API → Gitee raw → Gitee API；补丁 `url_alt` 回退 | 回退链不能删 |
| 更新执行 | v1.19 起由启动器执行（下载/停进程/安装/重启），网页只负责红点 + 按钮 | 不要把下载/替换塞回网页后端 |
| 补丁/全量 | `scripts/build_patch.py`、`version.json` 的 `patches[] / require_full / max_gap` | 规则不改 |
| 双推 | `scripts/publish_public.py`（GitHub + Gitee，`--github/--gitee`） | 保留 `public` 分支流程；不改 main |
| Windows 启动器 | `launcher/QYingLocal.cs`，托盘菜单、更新、DPI、安全边距 | 菜单留白规范（对称 26px 逻辑像素等）不变 |
| macOS 启动器 | `launcher/macos/QYingLocal.swift`、`app/QYingLocal.app` | 仅源码在库；改动必须在 macOS 验证 |
| 版本号位置 | `qingying_web.py` `VERSION/VERSION_DATE`；`index.html` `#aboutVer` / 更新日志 / `#verSub`；`使用说明.txt` | 发版时按主文档 §14 同步 |

### H. 诊断、关于面板、安全

| 功能 | 现状要点 | 保护点 |
|---|---|---|
| 诊断 | `GET /api/diag`（含 ffmpeg / yt-dlp / quickjs / 代理 / Cookie 状态）、`/api/ping` | 诊断文本不放进常驻 UI（用户要求：诊断提醒只在弹窗内） |
| 关于面板 | 版本徽标、更新按钮按状态着色（最新=灰、有更新=橙）、仓库链接、Q&A 页 | 状态着色规则不变 |
| 本地性 | 所有请求只走 `127.0.0.1`；不注册、不上传、无广告 | 不得引入外发上报 |
| 敏感文件 | `.env`、`cookies.txt`、`data/`、`.venv/`、`cache/`、`release/`、`.keys/` 全部 gitignore | 提交前 `git status` 核对 |

## 3. 改动前自检（4 问）

1. 这次改动会不会改变用户已经习惯的入口、顺序或文案？
2. 会不会让某个平台"看起来支持、其实不支持"？
3. 有没有碰上面"硬规则"里的任何一条？
4. 除了目标平台，是否还改了别的平台/别的页面代码？（若需要，先说明理由并等确认）

## 4. 回归自检（改完至少过一遍）

```powershell
# 1) 语法
.venv\Scripts\python.exe -c "import ast,io; ast.parse(io.open('qingying_web.py',encoding='utf-8').read()); print('py ok')"
node --check <提取出的 index.html 内联脚本>       # 无构建步骤，用一次性提取即可

# 2) 服务与诊断
Invoke-RestMethod http://127.0.0.1:8070/api/ping
Invoke-RestMethod http://127.0.0.1:8051/api/health
Invoke-RestMethod http://127.0.0.1:8070/api/diag

# 3) B 站 2P / 36P / 单 P 回归（示意）
#    POST /api/parse   {"text":"https://www.bilibili.com/video/BV1Xa27zTEh9"}   → parts=2, current=1
#    POST /api/parse   {"text":"https://www.bilibili.com/video/BV14u41147YH"}   → parts=36
#    POST /api/bili/options {"bvid":"BV1Xa27zTEh9","pages":[{"i":0,"cid":<P1 cid>}]}
#    POST /api/parse   {"text":"...BV1Xa27zTEh9?p=2"}                          → current=2
```

前端手测要点（真实浏览器，不用无头 Chrome）：

- 首页粘贴 B 站 2P → 配置面板先"读取中"，随后 chips 只亮可用项；默认 1080P/H.264/M4A 选中；不可用时红字 + 「下载所选」禁用；读失败出现「重新读取」。
- 勾选/全选/反选/清空 → 配置随选择重算。
- 行菜单：单独播放（预览）、查看实际画质、单独下载。
- 父任务面板：逐项状态、完成行显示 `实际画质 · 编码 · 音频模式`，失败行显示错误码与原因。
- 图集：默认不多选；「选择下载」进入选择模式；打包 ZIP；实况灯箱按住预览 + 三下载。
- 其他平台（YouTube 播放列表 / X 多条目 / 抖音）回归不受影响。
