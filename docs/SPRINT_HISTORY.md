# 清影 v1.28 · Sprint 开发记录（1A / 1B-1 / 1B-1-R）

> 分支 `dev/v1.28-review`；三个 Sprint 都**未发布**，`version.json` 仍是 1.27。
> 记录口径：目标 → 修改范围 → 技术实现 → 验证 → 未验证 → 遗留。验证一律区分"真实运行 / 单元测试 / 代码推断 / 未验证"。

## 基线

- 分支起点：`8519936`（v1.28 前端与 B 站多 P 重做系列）之后的 `a688ed0`（Sprint 1A）。
- 本次 checkpoint 前工作区只有两个文件改动：`app/qingying_web.py`、`app/static/index.html`（累计 +544 / −94）。
- 只动了这两个 Python/HTML 文件 + 新增 `docs/` 下 5 份交接文档；未改 YouTube / X / 抖音 / 快手 / `batch.html` / 旧合集面板 / 启动器 / 更新 / Cookie 流程 / 版本号 / `version.json`。

---

## Sprint 1A — B 站解析链路优化

**目标**：多 P 场景不要每 P 重复解析；统一 yt 主通道；修复 `?p=N` 主 P 不一致；给前端足够字段（bvid/owner/total/current）。

**修改范围**：仅 `app/qingying_web.py`（+38 / −14）。

**技术实现**

| 点 | 内容 |
|---|---|
| `_bili_meta` | view 接口一次取全：`title / pages[{page,part,cid,duration}] / owner / cover / desc` |
| `_bili_attach_parts(payload, url, dd=None, meta=None, fallback=False)` | 新签名；写 `bvid/owner/total/current`；多 P 挂 `parts[]`；`fallback=True` 且 `?p>1` 时把 `current` 标回 1 并写 `p_requested` / `parts_fallback`（不伪造数据） |
| `POST /api/parse`（B 站入口） | `_is_bili` → `bili_meta=_bili_meta(url)`（全程只请求一次 view）→ `yt_parse(url)` 成功则 `_bili_attach_parts(r_yt, url, None, bili_meta)`；失败才走 vendor `/api/v1/parse` → 末尾 `_bili_attach_parts(payload, url, dd, bili_meta, fallback=True)` |
| 并发 | 沿用既有 `BILI_BATCH_CONC = {resolve:4, download:2, merge:1}`（见 1B-1） |

**验证（真实运行，Sprint 1A 当时）**：单 P / 2P `BV1Xa27zTEh9` / 36P `BV14u41147YH` / `?p=2` / `?p=3` / 无 DB Cookie / 完全无 Cookie / 无效 BV；36P 解析约 9.4s（原约 16s，原因是 vendor 36 次内部 playurl 消失）。`?p=N` 主 P 与 `current` 一致。

**未验证**：完全无 Cookie 触发 vendor 回退时，vendor 内部仍会逐 P playurl（已知限制，未改）；回退后 `parts_fallback` 在前端无任何消费者（仍留在见 1B 遗留）。

**遗留**：`_vendor_parse_data` 变为无调用方的死代码（保留未删）；`parts_fallback / p_requested` 只写不读。

---

## Sprint 1B-1 — B 站多 P 真实资源配置与下载严格匹配

**目标**：用户看到的每个可选项都有真实资源支撑；用户选的每个配置都能在下载结果中兑现；默认配置不可用时明确提示，不自动替换。

**修改范围**：`app/qingying_web.py`、`app/static/index.html`。

**技术实现**

| 点 | 内容 |
|---|---|
| playurl 缓存 | `BILI_STREAM_TTL = 240`；`_BILI_STREAMS` 键 = `(bvid, cid, md5(cookie)[:10] 或 "-")`；只缓存成功结果；`_bili_streams(bvid, cid, fresh=False)` |
| `POST /api/bili/options` | 入参 `{bvid, pages:[{i,cid}]}`（≤200 页）；`ThreadPoolExecutor(max_workers=BILI_BATCH_CONC["resolve"])`；每页返回 `ok / error_code / qualities[{qn,label,codecs[],codec_labels[]}] / max_qn / audio{ok,modes,streams,best_kbps,durl}`；失败页不填伪造值 |
| 严格选流 | `_bili_pick(streams, quality, codec, strict=False)`；`strict=True` 时期望画质精确命中（否则 `QUALITY_MISMATCH` + 可用清单），期望编码在该档命中（否则 `CODEC_MISMATCH`）；`auto` = 该 P 真实最高档；`any` = 不限制编码 |
| 子任务 | `_run_bili_batch_job` 内 `_bili_pick(strict=True)`；失败按 `error_code` 记录（`QUALITY_MISMATCH / CODEC_MISMATCH / STREAM_UNAVAILABLE / AUDIO_UNAVAILABLE / DOWNLOAD_FAILED / MERGE_FAILED / UNKNOWN`）；单 P 失败不影响其他 P；items 新增 `error_code / audio_mode / actual_qn / actual_codec_id` |
| 音频 | 任务区分 `M4A 原声 / MP3 192k / 仅音频 M4A / 仅音频 MP3`；`audio_only` 时 `actual / codec_label` 留空（不再把仅音频显示成 1080P 视频）；durl 单文件流 + MP3 会真正转码 |
| 前端配置面板 | `BQ/BC/BA`（文案表）+ `BQN/BCC`（值映射）；`bpEnsureOpts`（分块 8 个 P 顺序请求 options，带进度）、`bpCommonAvail`（已选 P 的公共交集：qn 交集、各 qn 的编码交集、auto 的编码交集、音频模式）、`bpCfgProblem`、`bpCfgPaint`（重建 chips + 提示 + 页脚 + 按钮可用性） |
| 默认与交互 | 默认仍 `1080p / avc / m4a`；不可兑现的 chip 置灰；不可用配置时提示"请调整配置；不会自动换成别的画质 / 编码"并禁用「下载所选」；「自动最高」保持可选 |
| 不再多余请求 | 打开面板不逐 P 调 `/api/bili/stream`；仅「单独播放 / 查看实际画质」调；`bpRowAct` 的「单独下载」改为该 P 资源预检 |
| 任务面板 | 完成行显示 `actual · codec_label · audio_mode`；失败行显示 `error_code + 原因` |

**验证（真实运行，dev 实例 8070）**

- 2P `BV1Xa27zTEh9` parse（parts=2）；options 0.50s / ok_count=2；qn={80,64,32,16}、各档 `codecs=[7,12,13]`；二次调用 0.01s（缓存命中）。
- 36P `BV14u41147YH` parse 9.1s parts=36；options 3.7s ok_count=36 bad=0。
- 下载：360P/H.264/M4A → 产物 640×360 h264 + aac（17.8MB）；720P/H.264/M4A → 1280×720 h264 + aac；仅音频 M4A → 6.7MB 单 aac 流无视频；仅音频 MP3 → 7.7MB 192k mp3 无视频。
- 严格：4K（该视频无 4K）→ 两 P 均 `failed / QUALITY_MISMATCH`，无文件。
- 混合：2 正常 P + 1 假 cid → 假 cid `STREAM_UNAVAILABLE`，其余 P 继续（P1 完成、P2 下载中）。
- 历史：`/api/history` 新增 4 条（video×2、audio×2，含 size）。
- 浏览器（真实页面）：chips 由 options 生成，4K / 1080P+ 置灰，默认 1080P / H.264 / M4A 选中；点「仅音频」页脚变「仅音频 · M4A 原声」；「查看实际画质」输出 `这一 P 实际可用：1080P · H.264 · 音频约 167 kbps；可选画质：…；可选编码：…（与当前配置一致）`；console 0 条 error。

**单元测试**：`_bili_pick` 严格/诊断各场景；`_bili_page_options` 音频模式（全 AAC / 只有 ec-3 / durl / 无音轨）；node 校验前端 `bpCommonAvail`/`bpCfgProblem` 12 组场景；`node --check` 通过。

**未验证**：完全无 Cookie 的 vendor 回退全流程；真实"部分 P 只有 720P / 编码不一致 / durl 页"的视频样本（仅单元覆盖）；1080P 档实际下载（逻辑同 720P）；任务面板视觉；macOS。

**遗留**：取消不即时（`_stop_dl` 未接线）；`/api/jobs` 无逐项重试；打开 36P 面板会对未缓存 P 发 36 次 playurl（4 并发，约 3.7s）；TTL 内复用签名直链，若提前失效会 `DOWNLOAD_FAILED`（在 1B-1-R 做了单次刷新）；行「⋮」菜单被底部悬浮条遮挡（既有布局）。

---

## Sprint 1B-1-R — 边界修正与验收

**目标**：修 1B-1 暴露的边界问题，不改产品行为、不重构。

**修改范围**：同两个文件。

| 编号 | 问题 | 修正 |
|---|---|---|
| R1 | `options` 对无效 CID `continue` 跳过 → 前端按原始 `parts` 索引等待，该页永远 `missing`，下载按钮永久禁用 | 每一页必有结果；`cid<=0` → `{ok:false, error_code:"INVALID_CID", error:"分 P 缺少有效 CID", cid:0, i:<原样>}`；其余页照常查询；全部无效仍 `ok:true, ok_count:0, partial:true`；前端全无效时显示「所选分 P 缺少有效 CID…重新解析」，不 loading |
| R2 | 首次请求失败后 `st.err` 永久保留，只能重新解析 | `bpEnsureOpts(d, retry)`：重试只丢"可重试的失败结果"（已成功保留、`INVALID_CID` 不重发）；提示区加轻量「重新读取」按钮（`data-bretry`）；每批成功清 `st.err`；`__biliD` + token 保护保留 |
| R3 | 1B-1 把 `strict=False` 改成了"更高档取最高" | 恢复原策略：先编码偏好（无匹配回退全部）→ 画质 精确 → 最高较低档 → **最近**较高档 → 最高；`degraded/degrade_reason` 照旧；`strict=True` 不动 |
| R4 | 只要有 `dash.audio` 就声明 M4A 原声 | `_bili_streams` 记录音轨 `codecs / mime`；`_bili_aac()` 判 `mp4a.*`；`m4a` 仅在存在 AAC 音轨时声明（`audio.aac_streams`）；选轨优先 AAC；下载端 m4a 且音轨非 AAC → `AUDIO_UNAVAILABLE` |
| R5 | durl 单文件流的仅音频未验证；M4A 会落到 copy 无校验 | durl+M4A → `AUDIO_UNAVAILABLE`；durl+仅音频 MP3 → `-vn -c:a libmp3lame -b:a 192k`；durl+视频+MP3 也会真转码 |
| R6a | 子线程异常退出（BaseException）会留下 pending/resolving，父任务按未完成统计 | 收尾前把非 `done/failed/cancelled` 的子项归一化为 `failed / UNKNOWN / 子任务异常结束（未写入结果）`；取消优先判定为 `canceled` |
| R6b | 240s 缓存内直链 403 直接失败 | 下载报 `HTTP 403/410` 时最多强制刷新一次（`_bili_streams(fresh=True)`）→ 重跑 `_bili_pick(strict=True)` → 再试一次；不循环；资源变化则按新资源严格匹配 |

**验证**

真实运行：options 7 组（全有效 / 单页 CID=0 / 混合 valid+0+99999 / 缺 cid·`cid:"abc"`·非对象畸形页 / 全部取流失败 / 假 bvid / 缺 pages 或 bvid→400）；36P 浏览器实测 6 批（8+8+8+8+4）成功；严格 4K → 两 P `QUALITY_MISMATCH` 父任务 `全部失败`；线上仅音频 m4a 任务 done，产物 `Input #0 mov,mp4,m4a…`、`Stream Audio: aac (LC) 48000 Hz stereo 165 kb/s`、`decode_rc 0`；`/api/bili/stream` 4K → `actual=1080P degraded=true reason=画质 4K → 1080P`。

浏览器（fetch 拦截模拟第 2 批 options 失败）：`#bpCfgNote` 显示 `⚠ 模拟上游失败 重新读取`、`#bpGo` disabled；点重试后只请求 `i=8..35`（i=0–7 未重发），恢复 1080P/H.264/M4A、`#bpGo` enabled、4K/1080P+ 仍 disabled；console 0 error。

单元/集成（in-process，真实 ffmpeg + 本地 H.264/AAC 夹具模拟流）：T1–T15 —— durl 仅音频 MP3 产物 `mp3 容器 / mp3 192k / 无视频 / decode ok`；durl 仅音频 M4A `AUDIO_UNAVAILABLE`；durl 视频 M4A `h264+aac`；durl 视频 MP3 `h264+mp3`；DASH 仅音频/视频 M4A/MP3 各自正确；非 AAC(ec-3)+M4A → `AUDIO_UNAVAILABLE`，+MP3 成功；403 首次 → 只刷新一次后成功（streams 调用 `[(cid,False),(cid,True)]`）；连续 403 → 2 次下载尝试后 `DOWNLOAD_FAILED`；刷新后资源变化 → 重新按新流严格匹配；全 P 不匹配 → 父 `error`；一页成功一页取流失败 → `完成 1 / 2，失败 1`；开始前 cancel → `canceled`；子线程 `SystemExit` → 归一化 `failed/UNKNOWN`，父正常收尾。

**未验证**：真实网络 403 签名过期（仅假流触发）；真实 durl 视频样本；本机无 `ffprobe` 二进制，产物探测用 `ffmpeg -i`（同 libavformat）+ `-f null` 解码校验；B 站多 P 面板在大列表下的滚动/视觉未截图核对。

**遗留**：见 `DEVELOPMENT_STATUS.md` §8（P0 `/batch` 静默只下第一条；P1 `_run_yt_job` 端口硬编码、取消不即时、任务系统三套、`entries[:12]`；P2 vendor `video_list` 语义混用等）。

---

## 跨 Sprint 的结构性背景（写代码前先知道）

- **任务系统三套**：`JOBS`（kind=`vendor/images/yt/bili`，`_job_pub` 不含 items）、`YT_TASKS`（`/api/yt/start`，无取消接口）、B 站子任务（挂在 JOBS 的 items 上，内部三级信号量 4/2/1）。`_run_yt_job` 通过 `requests.post("http://127.0.0.1:8070/api/yt/start")` 二次包装 yt 任务（端口硬编码）。
- **线程/并发**：`jobs_create` 每条任务立刻起线程，无全局并发闸；取消靠 `JOBS[jid]["cancel"]` 标志，在阶段检查点生效，不中断进行中的流下载（`_stop_dl` 从未置 True）。
- **多内容数据结构**：B 站 `parts[]`（`parts_kind=bili`，含 cid）、YouTube `parts[]`（`parts_kind=yt`，含 yt_item）、X/TikTok `yt.items[]`、vendor `videos[]`（由 `video_list` 展平）。`videos[]` 同时承担"主视频 + 清晰度变体 + 多条视频"三种语义。
- **B 站 vendor 回退**：yt 失败才走；vendor 只认 pages[0] 当主视频，`_bili_attach_parts(fallback=True)` 负责把 `?p>1` 的 current 标回 1 并打标。
- **前端入口**：首页 `biliPlanBlock`（B 站多 P）、`partsBlock`（YouTube 列表）、`multiBlock`（X 多条目）、vendor「更多视频」按钮墙、旧 `listPanel`（/api/yt/playlist）+ legacy `QUEUE`、`/batch` 页（不识别多内容）。
