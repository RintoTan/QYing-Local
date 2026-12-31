// QYing Local · macOS 更新核心的无界面测试/诊断入口（与 QYingLocal.app 共用 QyUpdateCore.swift）
// 编译：swiftc -O -swift-version 5 QyUpdateCore.swift cli/main.swift -o qyupdate-cli
// 用途：在隔离沙箱里真实执行清单解析、补丁/完整包应用、状态机、锁、回滚；不启动 GUI、不碰真实用户目录。

import Foundation

func argValue(_ name: String) -> String? {
    let a = CommandLine.arguments
    guard let i = a.firstIndex(of: name), i + 1 < a.count else { return nil }
    return a[i + 1]
}

func hasFlag(_ name: String) -> Bool { return CommandLine.arguments.contains(name) }

func jsonOut(_ obj: [String: Any]) {
    let d = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys])
    print(String(data: d ?? Data(), encoding: .utf8) ?? "{}")
}

func printJSONFile(_ url: URL) {
    if let o = (try? JSONSerialization.jsonObject(with: Data(contentsOf: url))) as? [String: Any] {
        jsonOut(o)
    } else {
        jsonOut(["ok": false, "error": "invalid json"])
    }
}

let usage = """
用法:
  qyupdate parse-manifest <file> [--current V] [--launcher V]
  qyupdate update --manifest <file> --install-root D --app-dir D --state-dir D --backup-root D
                  --current V [--launcher V] [--health-timeout N] [--fail-health] [--gate-busy]
  qyupdate recover --app-dir D --state-dir D
  qyupdate state --state-dir D
"""

let argv = CommandLine.arguments
guard argv.count >= 2 else { print(usage); exit(2) }
let cmd = argv[1]

switch cmd {
case "parse-manifest":
    guard argv.count >= 3, let data = try? Data(contentsOf: URL(fileURLWithPath: argv[2])) else {
        jsonOut(["ok": false, "error": "读取清单失败"]); exit(2)
    }
    let (m, err) = qyParseManifestV2(data)
    guard let mf = m else { jsonOut(["ok": false, "error": err ?? "清单无效"]); exit(1) }
    let cur = argValue("--current") ?? ""
    let launcher = argValue("--launcher") ?? "0"
    let patch = cur.isEmpty ? nil : qySelectPatch(mf, current: cur, launcherVersion: launcher)
    var out: [String: Any] = [
        "ok": true, "version": mf.version, "has_full": mf.full != nil,
        "full_sha256": mf.full?.sha256 ?? "", "patch_count": mf.patches.count,
        "has_launcher": mf.launcher != nil, "launcher_version": mf.launcher?.version ?? "",
        "full_launcher_version": mf.fullLauncherVersion ?? ""
    ]
    if let p = patch { out["patch_from"] = p.from; out["patch_sha256"] = p.asset.sha256; out["plan"] = "patch" }
    else if mf.full != nil && !cur.isEmpty { out["plan"] = "full" }
    if cur.isEmpty { out["patch_from"] = NSNull() }
    jsonOut(out)
    exit(0)

case "update":
    guard let mp = argValue("--manifest"), let data = try? Data(contentsOf: URL(fileURLWithPath: mp)) else {
        jsonOut(["ok": false, "error": "缺少 --manifest 或读取失败"]); exit(2)
    }
    let (m, err) = qyParseManifestV2(data)
    guard let mf = m else { jsonOut(["ok": false, "error": err ?? "清单无效"]); exit(1) }
    guard let root = argValue("--install-root"), let appDir = argValue("--app-dir"),
          let stateDir = argValue("--state-dir"), let backupRoot = argValue("--backup-root") else {
        print(usage); exit(2)
    }
    let current = argValue("--current") ?? (qyInstalledVersion(appDir: URL(fileURLWithPath: appDir)) ?? "")
    let launcher = argValue("--launcher") ?? "1.9.0"
    let timeout = Double(argValue("--health-timeout") ?? "3") ?? 3
    let failHealth = hasFlag("--fail-health")
    let gateBusy = hasFlag("--gate-busy")
    var gateHeld = false
    let deps = QyUpdateDeps(
        fetch: { url, dest in
            if url.isFileURL {
                try? FileManager.default.removeItem(at: dest)
                return (try? FileManager.default.copyItem(at: url, to: dest)) != nil
            }
            // CLI 仅用于本地测试：非 file:// 一律失败
            return false
        },
        stopServices: { print("LOG stop-services") },
        startServices: { print("LOG start-services") },
        healthCheck: { expected in
            if failHealth { return false }
            return qyNormVer(qyInstalledVersion(appDir: URL(fileURLWithPath: appDir)) ?? "") == expected
        },
        acquireGate: { if gateBusy { return false }; gateHeld = true; return true },
        releaseGate: { if gateHeld { print("LOG gate-released"); gateHeld = false } },
        log: { print("LOG " + $0) },
        healthTimeout: timeout
    )
    let outcome = qyRunUpdate(installRoot: URL(fileURLWithPath: root), appDir: URL(fileURLWithPath: appDir),
                              stateDir: URL(fileURLWithPath: stateDir), backupRoot: URL(fileURLWithPath: backupRoot),
                              manifest: mf, current: current, launcherVersion: launcher, deps: deps)
    jsonOut(["ok": outcome.ok, "message": outcome.message, "mode": outcome.mode, "rolledBack": outcome.rolledBack])
    exit(outcome.ok ? 0 : 1)

case "path-check":
    let paths = Array(argv.dropFirst(2))
    var res: [[Any]] = []
    for p in paths { res.append([p, qyPatchPathAllowed(p)]) }
    jsonOut(["ok": true, "results": res])
    exit(0)

case "zip-check":
    guard argv.count >= 3 else { exit(2) }
    let (names, err) = qyZipListSafe(URL(fileURLWithPath: argv[2]))
    jsonOut(["ok": err == nil, "error": err ?? "", "count": names.count])
    exit(err == nil ? 0 : 1)

case "stage-launcher":
    guard let root = argValue("--install-root"), let ex = argValue("--extract-dir"), let sd = argValue("--state-dir") else { print(usage); exit(2) }
    let pid = Int32(argValue("--pid") ?? "0") ?? 0
    let (script, err) = qyPrepareLauncherUpdate(installRoot: URL(fileURLWithPath: root), extracted: URL(fileURLWithPath: ex),
                                                stateDir: URL(fileURLWithPath: sd), pid: pid)
    if let sc = script { jsonOut(["ok": true, "script": sc.path]) } else { jsonOut(["ok": false, "error": err ?? "失败"]) }
    exit(script == nil ? 1 : 0)

case "recover":
    guard let appDir = argValue("--app-dir"), let stateDir = argValue("--state-dir") else { print(usage); exit(2) }
    let deps = QyUpdateDeps(fetch: { _, _ in false }, stopServices: {}, startServices: {}, healthCheck: { _ in false },
                            acquireGate: { true }, releaseGate: {}, log: { print("LOG " + $0) }, healthTimeout: 1)
    let note = qyRecoverIfNeeded(appDir: URL(fileURLWithPath: appDir), stateDir: URL(fileURLWithPath: stateDir), deps: deps)
    jsonOut(["ok": true, "note": note ?? ""])
    exit(0)

case "state":
    guard let stateDir = argValue("--state-dir") else { print(usage); exit(2) }
    let f = qyStateFile(URL(fileURLWithPath: stateDir))
    guard FileManager.default.fileExists(atPath: f.path) else { jsonOut(["ok": true, "phase": "NONE"]); exit(0) }
    printJSONFile(f)
    exit(0)

default:
    print(usage); exit(2)
}

