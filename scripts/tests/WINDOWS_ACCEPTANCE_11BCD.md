# INT-02B-11-BCD · Windows 实机验收清单

> 本清单只能在 Windows 10/11 x64 上执行。macOS 上完成的层次仅限：
> A 静态检查、B Python 等价模型 / Flask 路由测试；**不代表 C# 可编译、也不代表 Windows 实机通过**。
> 每项记录：命令、输入、预期、实际、判定（PASS/FAIL）、截图或日志路径。

## 0. 准备

- 快照一台干净 Windows 10/11 x64 虚拟机（可回滚，避免污染本机）。
- 输入资产：
  - `v1.27` 免安装包（基线，含 `runtime\python\python.exe`、`QYingLocal.exe`）。
  - 候选 `v1.30` 完整包（由 `build` 产线生成，含 `runtime\` 与 `QYingLocal.exe`）与 `version.json`。
  - 候选增量补丁 zip（含 `patch.json` + 文件）。
  - 候选清单托管在 GitHub 预发布（GitHub raw/API 可达）或 Gitee（raw/API 可达）。
- 日志位置：安装目录 `launcher.log`、`update\state.json`。

判定总原则：任何一步出现未预期失败即 FAIL，保留现场（`update\`、`launcher.log`）并停止后续步骤。

## W1 编译启动器

```powershell
cd <repo>
powershell -ExecutionPolicy Bypass -File launcher\build.ps1
```

- 预期：退出码 0，生成 `QYingLocal.exe`；输出无 `error CS`。
- 失败判定：任意编译错误 / 警告被当作错误 / 产物缺失。
- 记录：`QYingLocal.exe` 文件大小与 SHA256。

## W2 运行 C# 更新器测试（真实 QyJson/QyUrl/QyManifest + 文件操作）

```powershell
C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:exe /codepage:65001 ^
  /out:QyUpdaterTests.exe /main:QYingLocal.QyUpdaterTests ^
  /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll ^
  /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll ^
  launcher\QYingLocal.cs scripts\tests\QyUpdaterTests.cs
.\QyUpdaterTests.exe scripts\tests\fixtures\updater\cases.json
echo EXIT=$LASTEXITCODE
```

- 预期：`SUMMARY cases=136 pass=136 fail=0`，`EXIT=0`。
- 覆盖：119 条 JSON/URL/重定向/清单/信封夹具 + P01–P06（阶段判定、更新锁响应解析）+ F01–F11（ApplyFull、runtime 备份/恢复、新增文件清理、用户数据保护、Restore 失败返回 false）。
- 失败判定：任意 `FAIL` 行或非 0 退出码。

## W3 .NET 4.8 ZIP 解压路径安全（zip-slip）

1. 用 Python 造一个带 `..\..\evil_zip_slip.txt` 条目的 zip：

```python
import zipfile
with zipfile.ZipFile("evil_patch.zip", "w") as z:
    z.writestr("patch.json", '{"version":"1.30","from":"1.27","files":[]}')
    z.writestr("..\\..\\evil_zip_slip.txt", "pwned")
```

2. 把安装目录复制为测试副本，把 `evil_patch.zip` 放到 `update\patch.zip`，或以系统盘外的测试目录触发 `ZipFile.ExtractToDirectory` 解压该 zip 到 `update\stage`（可用 SDK 的 PowerShell `Expand-Archive` 或 C# 小脚本调用 `ZipFile.ExtractToDirectory`）。
3. 检查 `update` 上级与安装目录外是否存在 `evil_zip_slip.txt`。

- 预期：.NET 4.8 抛出 `IOException`（路径穿越）或拒绝；解压目录之外无任何文件写入；若走补丁流程，`VerifyPatchFiles` 也会因 `patch.json.files` 为空/路径非法回退完整包或拒绝。
- 失败判定：安装目录之外出现 `evil_zip_slip.txt`。
- 记录：异常类型与消息（后续决定是否需要在补丁流程增加解压后路径扫描）。

## W4 更新锁与任务互斥（Python + 启动器联调）

1. 在浏览器开始一个长下载（或调用 `POST /api/jobs` 创建 vendor 任务），确认 `GET /api/update/lock/status` 显示 `active:false, active_tasks>=1`。
2. 点击托盘「检查更新…」。

- 预期：启动器调用 `POST /api/update/lock/acquire` 返回 409（`还有下载 / 转码任务在进行` 或 `更新已在进行中`），更新窗口显示失败原因，任务继续正常下载；`GET /api/update/lock/status` 仍 `active:false`。
- 3. 任务结束后再次点击更新：`acquire` 返回 200 并拿到 token；随后更新期间尝试 `POST /api/jobs`、`POST /api/yt/start`、`POST /api/audio/start`、`POST /api/gallery/zip`、`GET /api/download?url=...`、`GET /api/live/livp?...`、`POST /api/update/patch/download`：全部返回 409（`正在更新…`），不会创建任务。
- 4. 更新结束（成功或失败）后：`GET /api/update/lock/status` 为 `active:false`。
- 失败判定：任务进行中更新仍开始；更新中仍能新建任务；结束后锁仍 active。
- 记录：`curl`/PowerShell `Invoke-RestMethod` 的状态码与响应体。

## W5 真实更新（v1.27 → v1.30 全量）

- 预期：更新窗口显示下载进度→校验→停服→安装→启动；新版本 `/api/ping` 返回 `1.30`；`runtime\` 为新版；用户数据保留：`cookies.txt`、`.env`、`vendor-media-parser\data\`、`vendor-media-parser\logs\`。
- 记录：`launcher.log`、`update\state.json`（应为 `done`）、`update\backup` 已清理。
- 失败判定：版本不对 / 用户数据丢失 / 启动失败未回滚。

## W6 runtime 覆盖失败回滚

1. 安装 v1.27，打开 `runtime\python\python.exe` 的独占写锁（如另一个进程以 `FileShare.Read` 打开），或把 `runtime\python` 设为当前用户只读。
2. 触发 v1.30 全量更新。

- 预期：`ApplyFull` 因复制 runtime 失败返回 false；日志出现 `完整包应用失败，开始回滚`、`已恢复旧 runtime 目录`；旧文件、旧 runtime 恢复；`Restore` 返回 true 时旧版重新启动；若回滚失败，窗口明确显示 `回滚未确认成功` 且不显示“已恢复”。
- 失败判定：半新半旧仍报成功；或回滚失败却提示已恢复。

## W7 启动自检失败回滚

- 候选包把 `app/qingying_web.py` 的 `VERSION` 改为不匹配（或让服务启动即崩溃），执行更新。
- 预期：日志 `新版本启动自检失败，回滚到 v1.27`；`Restore` 成功 → 旧版启动；如 `Restore` 失败，窗口显示 `回滚未确认成功` 且不自动启动。
- 失败判定：自检失败仍提示更新成功；或回滚失败仍启动半更新版本。

## W8 更新中强制结束与下次启动恢复

1. 在更新「下载」或「安装」阶段用任务管理器结束 `QYingLocal.exe`。
2. 重新启动 `QYingLocal.exe`。

- 预期：日志 `崩溃恢复：上次更新未完成（阶段 …）`；托盘气泡「上次更新未完成」；`update\state.json` 的 `phase` 为 `interrupted`；`update\backup` 保留；若 `runtime\` 缺失且 `update\backup\runtime` 存在，旧 runtime 被移回（仅目标缺失时）；`update\*.part` 被清理；不会自动覆盖当前程序文件。
- 失败判定：无任何提示直接继续；或丢失 `update\backup`；或自动半覆盖。

## W9 托盘交互保护

更新进行中依次尝试：再次点击「检查更新…」、托盘发 `Local\QYingLocal_Update` 事件（网页点更新）、点击「重启清影」、点击「退出（会停止服务）」、命令行 `QYingLocal.exe --stop`。

- 预期：重复更新不产生第二个线程/窗口；重启/退出/`--stop` 被拒绝或禁用，退出尝试弹出「正在更新，更新完成前不能退出启动器」；更新结束后菜单恢复可用、状态回到「运行中」或「已停止」（依据真实探测）。
- 失败判定：更新中出现两个并发更新、进程被杀或状态卡在「正在更新…」。

## W10 GitHub / Gitee 真实重定向与主机白名单

- 用 Fiddler / 系统代理抓包或 `launcher.log` 观察：
  - 清单：`raw.githubusercontent.com`、`api.github.com`、`gitee.com`（raw/API）是否 200；
  - 资产：GitHub Release 302 落点是否仅为 `objects.githubusercontent.com` / `release-assets.githubusercontent.com`；Gitee 发布附件是否跳转到 `gitee.com` 以外主机。
- 预期：所有跳转主机在白名单内；若某来源跳到未授权主机，更新以「重定向目标被拒绝」终止该项，且不静默降级。
- 记录：实际跳转链主机名。若 Gitee 落点为新的合法主机，登记后加入 `QyUrl.AssetHosts` 并回归。
- 失败判定：未授权域名被放行；或清单 HTTP 200 但内容非法仍被采纳。

## W11 更新源切换（网络故障 / HTTP 错误 / 备用源）

- 断网/代理阻断 `raw.githubusercontent.com` 后触发更新：预期回退 `api.github.com`；同时阻断 GitHub 时回退 `gitee.com` raw/API；记录 `更新源 xxx 有效/不可用` 日志。
- 资产：阻断 GitHub 资产主机后应改用 manifest 的 `url_gitee`（同 sha256/size）；把备用地址内容替换为错误字节应得到「完整性校验失败」并终止，不安装。
- 失败判定：备用源在 SHA/size 不匹配时仍被接受。

## W12 补丁失败降级完整包

1. 构造一个 `patches[from=1.27]` 指向损坏补丁（下载 200 但 `patch.json` 版本不匹配）。
2. 触发更新。

- 预期：日志 `增量补丁不可用，改用完整包更新：…`；重新下载完整包、校验 size/SHA、成功更新；若补丁 SHA 不匹配，则直接终止且不安装、不换完整包。
- 另一子项：应用补丁失败（制造文件写锁）→ 日志 `补丁应用失败，回滚校验通过，转完整包更新`；若回滚校验失败，则终止且绝不进入完整包。
- 失败判定：补丁应用失败且回滚不完整仍叠加完整包；或 SHA 不匹配仍安装。

## W13 启动器自替换保护

- 候选包带新 `QYingLocal.exe`（版本号不同），执行更新成功后：
  - 预期：新启动器被拉起；旧启动器保留为 `QYingLocal.old.exe`；新启动器启动且服务达到「运行中」后旧文件被清理；若替换第 2 步失败或拉起失败，旧 `QYingLocal.exe` 被恢复并可继续运行。
- 失败判定：替换失败后无 `QYingLocal.exe` 可执行文件；或旧启动器在健康运行前被删除导致无法恢复。

## W14 重复点击与异常

- 连续快速点击托盘「检查更新…」/连续触发网页更新事件 5 次。
- 预期：仅一次更新流程（单锁 + `_nativeBusy`），其余请求被忽略；`launcher.log` 无并发异常；更新结束后状态正确。
- 失败判定：出现多个下载/多个更新窗口/状态锁死。

## 汇总记录表

| 项 | 结果(PASS/FAIL) | 证据（日志/截图/命令输出） | 备注 |
|---|---|---|---|
| W1 编译 | | | |
| W2 C# 测试 | | | |
| W3 zip-slip | | | |
| W4 锁互斥 | | | |
| W5 全量更新 | | | |
| W6 runtime 回滚 | | | |
| W7 自检回滚 | | | |
| W8 崩溃恢复 | | | |
| W9 托盘保护 | | | |
| W10 重定向主机 | | | |
| W11 源切换 | | | |
| W12 补丁降级 | | | |
| W13 启动器替换 | | | |
| W14 重复点击 | | | |
