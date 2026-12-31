// QYing Local · macOS 启动器（菜单栏）
// 与 Windows 版 QYingLocal.exe（C# WinForms，launcher/QYingLocal.cs）对应的 macOS 版本。
// 职责：启动/重启/停止 app/qingying_run.py 的两个本机服务（8051 解析 + 8070 页面），常驻菜单栏，
//       提供 打开清影 / 查看日志 / 关于启动器 / 浏览器扩展… / 检查更新… / 批量解析… / 重启清影 / 停止并退出。
// 仅用系统框架（AppKit + Foundation），swiftc 直接编译，不需要 Xcode 工程。
// 构建：launcher/macos/build.sh → app/QYingLocal.app

import AppKit
import CryptoKit
import Foundation
import UniformTypeIdentifiers

let kLauncherVersion = "v1.9.0"
let kRepoSlug = "RintoTan/QYing-Local"
let kDefaultVersionURL = "https://raw.githubusercontent.com/RintoTan/QYing-Local/main/version.json"
let kGithubVersionAPIURL = "https://api.github.com/repos/RintoTan/QYing-Local/contents/version.json?ref=main"
let kGiteeRawVersionURL = "https://gitee.com/rinto-tan/qying-local/raw/main/version.json"
let kGiteeAPIVersionURL = "https://gitee.com/api/v5/repos/rinto-tan/qying-local/contents/version.json?ref=main"
// 端口可用环境变量覆盖（测试沙箱用；默认 8070 / 8051）
let kWebPort = Int(ProcessInfo.processInfo.environment["QYING_WEB_PORT"] ?? "") ?? 8070
let kParserPort = Int(ProcessInfo.processInfo.environment["QYING_PARSER_PORT"] ?? "") ?? 8051

// MARK: - v1.28 INT-02B-03：更新元数据解析 / 完整性校验（纯函数，便于 macOS 侧单测）

enum QyUpdateIntegrityMode { case verifiedSHA256, legacyNoSHA }

struct QyUpdateInfo {
    let version: String
    let notes: String
    let date: String
    let mode: QyUpdateIntegrityMode
    let expectedSHA256: String?       // 仅 verifiedSHA256 有值
    let expectedSize: Int?            // 新清单 macos.size（字节）；缺省为 nil，有值时必须与下载文件大小一致
    let assetURLs: [URL]              // 新清单：按 [macos.url, macos.url_gitee] 顺序；旧清单为空（走旧 GitHub 解析）
    let macosFile: String?
}

struct QyVersionSource {
    let url: URL
    let apiWrapped: Bool              // true = GitHub/Gitee API contents（base64 包裹）
}

/// 解析 version.json。返回 (info, nil) 或 (nil, 错误说明)。
/// - 没有 macos 对象 → 旧版清单兼容模式（legacyNoSHA，不校验 SHA，界面/日志必须明确标注）
/// - 有 macos 对象 → 必须提供合法 macos.url 与 64 位十六进制 macos.sha256，否则拒绝进入安全更新流程
func qyParseVersionManifest(_ data: Data) -> (info: QyUpdateInfo?, error: String?) {
    guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
        return (nil, "版本清单不是合法 JSON")
    }
    guard let version = obj["version"] as? String, !version.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        return (nil, "版本清单缺少 version")
    }
    let notes = obj["notes"] as? String ?? ""
    let date = obj["date"] as? String ?? ""
    if !obj.keys.contains("macos") {
        return (QyUpdateInfo(version: version.trimmingCharacters(in: .whitespacesAndNewlines), notes: notes, date: date,
                             mode: .legacyNoSHA, expectedSHA256: nil, expectedSize: nil, assetURLs: [], macosFile: nil), nil)
    }
    guard let m = obj["macos"] as? [String: Any] else {
        return (nil, "版本清单的 macos 字段格式错误，已拒绝进入安全更新流程")
    }
    guard let urlStr = m["url"] as? String, let mainURL = URL(string: urlStr), qyIsHTTPURL(mainURL), qyAllowedUpdateHost(mainURL.host) else {
        return (nil, "版本清单缺少有效的 macos.url（仅允许 GitHub / Gitee 的 HTTPS 地址），已拒绝更新")
    }
    guard let shaRaw = m["sha256"] as? String, let sha = qyNormalizeSHA256(shaRaw) else {
        return (nil, "版本清单缺少有效的 macos.sha256（需 64 位十六进制），已拒绝更新")
    }
    // macos.size：可选（缺省不判定）；一旦出现必须是正数，否则视为清单格式错误
    var expectedSize: Int? = nil
    if let rawSize = m["size"] {
        if rawSize is Bool || rawSize is String {
            return (nil, "版本清单的 macos.size 格式错误（应为字节数整数），已拒绝更新")
        }
        guard let n = rawSize as? NSNumber, n.doubleValue > 0, n.doubleValue == n.doubleValue.rounded(),
              n.doubleValue <= Double(Int.max) else {
            return (nil, "版本清单的 macos.size 格式错误（应为字节数整数），已拒绝更新")
        }
        expectedSize = Int(n.doubleValue)
    }
    var urls: [URL] = [mainURL]
    if let g = m["url_gitee"] as? String, let gu = URL(string: g), qyIsHTTPURL(gu), qyAllowedUpdateHost(gu.host),
       gu.absoluteString != mainURL.absoluteString {
        urls.append(gu)
    }
    let file = (m["file"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
    return (QyUpdateInfo(version: version.trimmingCharacters(in: .whitespacesAndNewlines), notes: notes, date: date,
                         mode: .verifiedSHA256, expectedSHA256: sha, expectedSize: expectedSize, assetURLs: urls,
                         macosFile: (file?.isEmpty ?? true) ? nil : file), nil)
}

func qyUpdateModeNote(_ info: QyUpdateInfo) -> String {
    if info.mode == .legacyNoSHA {
        return "⚠️ 该版本清单来自旧版格式（无 macos.sha256）：按旧流程安装，安装前不做 SHA-256 校验。"
    }
    return "安装前会校验 macOS 源码包的 SHA-256；校验失败会删除临时文件并终止更新，不会停止服务或改动当前版本。"
}

func qyVersionSources() -> [QyVersionSource] {
    if let s = ProcessInfo.processInfo.environment["QYING_UPDATE_URL"], !s.isEmpty, let u = URL(string: s) {
        return [QyVersionSource(url: u, apiWrapped: false)]   // 自定义源：只用它，不自动回退
    }
    return [
        QyVersionSource(url: URL(string: kDefaultVersionURL)!, apiWrapped: false),
        QyVersionSource(url: URL(string: kGithubVersionAPIURL)!, apiWrapped: true),
        QyVersionSource(url: URL(string: kGiteeRawVersionURL)!, apiWrapped: false),
        QyVersionSource(url: URL(string: kGiteeAPIVersionURL)!, apiWrapped: true),
    ]
}

func qyDecodeVersionPayload(_ data: Data, apiWrapped: Bool) -> Data? {
    if !apiWrapped { return data }
    guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
          let content = obj["content"] as? String else { return nil }
    let clean = content.filter { !$0.isWhitespace }
    return Data(base64Encoded: clean)
}

func qyFetchVersionSource(_ src: QyVersionSource) -> (payload: Data?, error: String) {
    let sem = DispatchSemaphore(value: 0)
    var out: Data?
    var errMsg = ""
    var req = URLRequest(url: src.url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: 20)
    req.setValue("QYingLocal-macOS/\(kLauncherVersion)", forHTTPHeaderField: "User-Agent")
    let task = URLSession.shared.dataTask(with: req) { data, resp, err in
        if let http = resp as? HTTPURLResponse, http.statusCode != 200 {
            errMsg = "HTTP \(http.statusCode)"
        } else if let d = data {
            out = d
        } else {
            errMsg = err?.localizedDescription ?? "网络不可用"
        }
        sem.signal()
    }
    task.resume()
    sem.wait()
    if let d = out {
        if let payload = qyDecodeVersionPayload(d, apiWrapped: src.apiWrapped) { return (payload, "") }
        return (nil, "版本清单内容解码失败")
    }
    return (nil, errMsg.isEmpty ? "网络不可用" : errMsg)
}

func qySha256HexFile(_ url: URL) -> String? {
    guard let h = try? FileHandle(forReadingFrom: url) else { return nil }
    defer { try? h.close() }
    var hasher = SHA256()
    while true {
        let chunk: Data
        do {
            guard let c = try h.read(upToCount: 1024 * 1024) else { break }
            chunk = c
        } catch { return nil }
        if chunk.isEmpty { break }
        hasher.update(data: chunk)
    }
    return hasher.finalize().map { String(format: "%02x", $0) }.joined()
}

/// 下载并按清单校验（下载失败可切换下一个候选源；大小或 SHA 不一致立即终止，不继续信任其他源）。
/// 返回 ok=false 时保证 dest 被删除、未触碰任何安装目录/服务。
func qyAcquireVerifiedZip(candidates: [URL], dest: URL, expectedSHA256: String?, expectedSize: Int?,
                          download: (URL, URL) -> Bool, log: (String) -> Void) -> (ok: Bool, message: String) {
    let fm = FileManager.default
    func cleanDest() { try? fm.removeItem(at: dest) }
    guard !candidates.isEmpty else { return (false, "找不到 macOS 源码包下载地址") }
    if let raw = expectedSHA256 {
        guard let expected = qyNormalizeSHA256(raw) else {
            return (false, "更新校验值格式无效，已终止更新")
        }
        var lastFail = ""
        for url in candidates {
            cleanDest()
            if !download(url, dest) {
                lastFail = "下载失败（\(url.host ?? "未知源")）"
                log("update download failed: \(url.absoluteString)")
                continue
            }
            if let es = expectedSize {
                let fs = ((try? fm.attributesOfItem(atPath: dest.path))?[.size] as? NSNumber)?.int64Value ?? -1
                if fs != Int64(es) {
                    cleanDest()
                    log("update size mismatch from \(url.host ?? "?"): expected=\(es) got=\(fs)")
                    return (false, "更新包大小与发布清单不一致（可能下载不完整或文件被替换），已删除临时文件并终止更新；当前版本与服务未被改动。")
                }
            }
            guard let actual = qySha256HexFile(dest) else {
                cleanDest()
                return (false, "无法读取下载的更新包以校验 SHA-256，已终止更新")
            }
            if actual != expected {
                cleanDest()
                log("update sha256 mismatch from \(url.host ?? "?"): expected=\(expected) got=\(actual)")
                return (false, "更新包 SHA-256 校验失败（下载文件与发布清单不一致），已删除临时文件并终止更新；当前版本与服务未被改动。")
            }
            log("update sha256 verified (\(actual)) from \(url.host ?? "?")")
            return (true, "")
        }
        cleanDest()
        return (false, "下载 macOS 源码包失败：\(lastFail.isEmpty ? "所有候选源均失败" : lastFail)")
    }
    // 旧清单兼容模式：没有 SHA 可校验（调用方已/应明确记录，不声称“校验通过”）
    for url in candidates {
        cleanDest()
        if download(url, dest) {
            log("legacy manifest without macos.sha256: downloaded from \(url.host ?? "?") WITHOUT integrity verification")
            return (true, "")
        }
        log("legacy update download failed: \(url.absoluteString)")
    }
    cleanDest()
    return (false, "下载 macOS 源码包失败（旧清单兼容模式，未做 SHA-256 校验）")
}

enum SvcState { case stopped, starting, running, stopping }

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    // 菜单
    var statusItem: NSStatusItem!
    var statusLine: NSMenuItem!
    var openItem: NSMenuItem!
    var batchItem: NSMenuItem!
    var extItem: NSMenuItem!
    var logItem: NSMenuItem!
    var aboutItem: NSMenuItem!
    var updateItem: NSMenuItem!
    var restartItem: NSMenuItem!
    var quitItem: NSMenuItem!

    // 路径与进程
    var appDir = URL(fileURLWithPath: "/")
    var launcherLogURL = URL(fileURLWithPath: "/tmp/qying-launcher.log")
    var logHandle: FileHandle?
    var child: Process?
    var pythonURL: URL?

    // 运行状态
    var version = ""
    var gateToken = ""
    var startupRecoverNote: String?
    var pendingSelftest: QyManifestV2?
    var selfTest = false
    var installTest = false
    var state: SvcState = .stopped
    var startDeadline: Date?
    var autoOpen = false
    var busy = false
    var timer: Timer?

    let pingSession: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 1.5
        c.timeoutIntervalForResource = 2.5
        c.connectionProxyDictionary = [:]
        return URLSession(configuration: c)
    }()

    // MARK: - 生命周期

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)   // v1.3：只驻菜单栏，不占 Dock（点开没有实体窗口，不放 Dock 图标）
        setupPaths()
        setupStatusItem()
        buildMenu()
        log("==== launcher \(kLauncherVersion) start · appDir=\(appDir.path) ====")

        // MAC-03：上次更新中断的恢复（必须在启动服务之前处理）
        let recDeps = QyUpdateDeps(fetch: { _, _ in false }, stopServices: {}, startServices: {}, healthCheck: { _ in false },
                                   acquireGate: { false }, releaseGate: {}, log: { self.log("recover: " + $0) }, healthTimeout: 1)
        if let note = qyRecoverIfNeeded(appDir: appDir, stateDir: updateStateDir(), deps: recDeps) {
            log("startup recovery: \(note)")
            startupRecoverNote = note
        }

        // CLI: --install-zip <zip>  离线安装/测试用（无界面）
        let args = CommandLine.arguments
        if let i = args.firstIndex(of: "--install-zip"), i + 1 < args.count {
            let zip = URL(fileURLWithPath: args[i + 1])
            silentInstall(zip: zip)
            return
        }

        // CLI: --selftest-install  干净环境首次安装自检：建 venv → 起服务 → ping（RESET-03B）
        if args.contains("--selftest-install") {
            selfTest = true
            installTest = true
        }

        // CLI: --selftest-fetch <manifest.json>  只用真实 HTTPS 下载 + 校验这一段（RESET-03B）
        if let i = args.firstIndex(of: "--selftest-fetch"), i + 1 < args.count {
            runSelfTestFetch(args[i + 1])
            return
        }

        // CLI: --selftest-update <manifest.json>  MAC-04：无界面走完整更新链路（真实服务 + 真实文件 + 真实闸门）
        if let i = args.firstIndex(of: "--selftest-update"), i + 1 < args.count {
            selfTest = true
            beginSelfTestUpdate(args[i + 1])
            // 不 return：继续走正常启动（起服务），服务就绪后由 startSelfTestIfNeeded 接管
        }

        // CLI: --ui-preview <dir>  离屏渲染 关于/日志 窗口快照（开发自检）
        if let i = args.firstIndex(of: "--ui-preview"), i + 1 < args.count {
            let dir = args[i + 1]
            let about = QyAboutWindow(theme: QyTheme.current(), launcherVer: kLauncherVersion, appVersion: "1.26", stateText: "运行中",
                                      modeName: "源码运行（.venv）", pages: "http://127.0.0.1:\(kWebPort)",
                                      python: appDir.appendingPathComponent(".venv/bin/python").path,
                                      logPath: launcherLogURL.path, autostart: isAutostartOn(),
                                      onOpenPage: {}, onLog: {}, onRestart: {}, onAutostart: { $0 })
            about.snapshot(to: dir + "/about.png")
            let logw = QyLogWindow(sources: logSources(), theme: QyTheme.current())
            logw.snapshot(to: dir + "/log.png")
            print("ui-preview ->", dir)
            exit(0)
        }

        // 退出信号（终端 kill / 系统关机）：走和菜单「停止并退出」相同的收尾
        for sig in [SIGTERM, SIGINT] {
            let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            src.setEventHandler { self.quitNow(confirm: false) }
            src.resume()
            signal(sig, SIG_IGN)
            signalSources.append(src)
        }

        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in self?.tick() }
        if let t = timer { RunLoop.main.add(t, forMode: .common) }

        ensurePython { [weak self] py in
            guard let self = self else { return }
            guard let py = py else { return }
            self.pythonURL = py
            self.startServices(open: ProcessInfo.processInfo.environment["QYING_AUTOSTART"] != "1")
            self.startSelfTestIfNeeded()
            self.startInstallTestIfNeeded()
            if let note = self.startupRecoverNote {
                self.startupRecoverNote = nil
                DispatchQueue.main.asyncAfter(deadline: .now() + 2) {
                    _ = self.alert("上次更新未完成", note + "\n\n日志：\(self.launcherLogURL.path)")
                }
            }
        }
        launched = true

        // 自检：--selftest-restart → 等就绪后调用一次“重启清影”，20 秒后报告进程是否存活
        if CommandLine.arguments.contains("--selftest-restart") {
            DispatchQueue.main.asyncAfter(deadline: .now() + 9) { [weak self] in
                self?.log("selftest: calling actRestart()")
                self?.actRestart()
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 22) { [weak self] in
                let v = self?.pingVersionSync() ?? "nil"
                self?.log("selftest: after restart ping=\(v) childPid=\(self?.child?.processIdentifier ?? -1) state=\(String(describing: self?.state))")
                print("SELFTEST ping=\(v) launcherAlive=true")
                exit(0)
            }
        }
    }
    var signalSources: [DispatchSourceSignal] = []

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        intentionalStop = true
        stopServicesSync()
        return .terminateNow
    }

    /// 菜单「退出（会停止服务）」：先确认代价；系统信号 / 关机走 confirm:false 直接退
    func quitNow(confirm: Bool = true) {
        guard !busy else { NSApp.terminate(nil); return }
        if confirm {
            NSApp.activate(ignoringOtherApps: true)
            let a = NSAlert()
            a.alertStyle = .warning
            a.messageText = "退出会停止清影服务"
            a.informativeText = "网页里的解析和下载都不能用了。要继续用请选择「保持运行」。"
            let keep = a.addButton(withTitle: "保持运行")
            keep.keyEquivalent = "\r"         // 默认 = 保持运行
            _ = a.addButton(withTitle: "仍要退出")
            let resp = a.runModal()
            if resp != .alertSecondButtonReturn { return }  // 只有点「仍要退出」才真正退出
        }
        intentionalStop = true
        state = .stopping
        updateUI()
        log("quit requested")
        stopServicesSync()
        log("quit done")
        exit(0)
    }

    /// 首次启动就绪提示（只出现一次）；退回菜单栏/托盘继续运行的心智
    func showReadyTipOnce() {
        if selfTest { return }
        let key = "qy_ready_tip_v1"
        if UserDefaults.standard.bool(forKey: key) { return }
        UserDefaults.standard.set(true, forKey: key)
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.alertStyle = .informational
        a.icon = NSApp.applicationIconImage
        a.messageText = "清影已就绪"
        a.informativeText = "菜单栏右上角的小图标就是它的后台；关掉浏览器标签不影响使用。\n要停止请从菜单栏选「退出（会停止服务）」。"
        a.addButton(withTitle: "知道了")
        a.runModal()
    }

    /// qying:// 协议：网页离线横幅的「重新启动清影」按钮会调到这
    func application(_ application: NSApplication, open urls: [URL]) {
        // 冷启动时 macOS 会在 didFinishLaunching 之前就投递这个事件：
        // 此时状态栏/路径/ensurePython 尚未就绪（曾在此崩溃），直接忽略，由 didFinishLaunching 自己启动并打开页面。
        guard launched else { return }
        log("open urls: \(urls.map { $0.absoluteString })")
        // 从网页的「重新启动清影」进来：只拉起服务，不再新开浏览器标签页；页面自己 ping 到恢复后会刷新
        if state == .running { return }
        if pythonURL != nil && state != .starting {
            startServices(open: false)
        } else if pythonURL == nil {
            ensurePython { [weak self] py in
                guard let self = self, let py = py else { return }
                self.pythonURL = py
                self.startServices(open: false)
            }
        }
    }
    var pendingOpen = false
    var exitAfterServiceGone = false
    var intentionalStop = false
    var stoppedPids = Set<Int32>()          // 由我们主动停掉的子进程 pid（其退出不得触发启动器退出）
    var launched = false

    // MARK: - 路径

    func setupPaths() {
        let fm = FileManager.default
        let bundleParent = Bundle.main.bundleURL.deletingLastPathComponent()
        var candidates = [bundleParent, bundleParent.appendingPathComponent("app"), bundleParent.deletingLastPathComponent()]
        if let i = CommandLine.arguments.firstIndex(of: "--app-dir"), i + 1 < CommandLine.arguments.count {
            candidates.insert(URL(fileURLWithPath: CommandLine.arguments[i + 1]), at: 0)
        }
        if let envDir = ProcessInfo.processInfo.environment["QYING_APP_DIR"], !envDir.isEmpty {
            candidates.insert(URL(fileURLWithPath: envDir), at: 0)
        }
        for c in candidates {
            if fm.fileExists(atPath: c.appendingPathComponent("qingying_run.py").path) {
                appDir = c
                break
            }
        }
        let logsDir = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Logs/QYingLocal")
        try? fm.createDirectory(at: logsDir, withIntermediateDirectories: true)
        launcherLogURL = logsDir.appendingPathComponent("launcher.log")
        let fd = open(launcherLogURL.path, O_WRONLY | O_APPEND | O_CREAT, 0o644)
        if fd >= 0 {
            logHandle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            // 只保留最近 512 KB
            if let sz = try? fm.attributesOfItem(atPath: launcherLogURL.path)[.size] as? NSNumber, sz.intValue > 512 * 1024 {
                try? fm.removeItem(at: launcherLogURL)
                let fd2 = open(launcherLogURL.path, O_WRONLY | O_APPEND | O_CREAT, 0o644)
                if fd2 >= 0 { logHandle = FileHandle(fileDescriptor: fd2, closeOnDealloc: true) }
            }
        }
    }

    func log(_ s: String) {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd HH:mm:ss"
        let line = "[\(f.string(from: Date()))] \(s)\n"
        if let h = logHandle { h.write(line.data(using: .utf8)!) }
    }

    // MARK: - 菜单栏

    /// 菜单栏（Finder 顶栏右侧）图标：清影 logo 原形灰调版（圆角方块灰阶渐变 + 右下亮球）；
    /// 浅色菜单栏用「深块 + 亮球」，深色菜单栏用反相「亮块 + 深球」，两种都保留球的效果。
    var lastDarkBar = false

    func isDarkBar() -> Bool {
        NSApp.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
    }

    func menuBarIcon(dark: Bool) -> NSImage? {
        let img = NSImage(size: NSSize(width: 18, height: 18))
        var added = false
        let base = dark ? "menubar_inv" : "menubar"
        for name in [base, base + "@2x", base + "@3x"] {
            if let u = Bundle.main.url(forResource: name, withExtension: "png"), let d = try? Data(contentsOf: u), let rep = NSBitmapImageRep(data: d) {
                rep.size = NSSize(width: 18, height: 18)
                img.addRepresentation(rep)
                added = true
            }
        }
        guard added else { return nil }
        img.isTemplate = false
        return img
    }

    func refreshStatusIcon(force: Bool = false) {
        let dark = isDarkBar()
        if !force && dark == lastDarkBar { return }
        lastDarkBar = dark
        if let im = menuBarIcon(dark: dark) {
            statusItem?.button?.image = im
        } else if let img = NSImage(systemSymbolName: "sun.max.fill", accessibilityDescription: "QYing Local") {
            let cfg = NSImage.SymbolConfiguration(pointSize: 15, weight: .semibold)
            let im = img.withSymbolConfiguration(cfg) ?? img
            im.isTemplate = true
            statusItem?.button?.image = im
        } else {
            statusItem?.button?.title = "清"
        }
    }

    func setupStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let b = statusItem.button {
            b.imagePosition = .imageOnly
            b.toolTip = "QYing Local · 清影"
        }
        refreshStatusIcon(force: true)
        statusLine = NSMenuItem(title: "正在启动…", action: nil, keyEquivalent: "")
        statusLine.isEnabled = false
    }

    func menuItem(_ title: String, _ action: Selector, key: String = "") -> NSMenuItem {
        let it = NSMenuItem(title: title, action: action, keyEquivalent: key)
        it.target = self
        return it
    }

    func buildMenu() {
        let m = NSMenu()
        m.addItem(statusLine)
        m.addItem(.separator())
        openItem = menuItem("打开清影", #selector(actOpen), key: "o")
        batchItem = menuItem("批量解析…", #selector(actBatch))
        extItem = menuItem("浏览器扩展…", #selector(actExt))
        logItem = menuItem("查看日志", #selector(actLogs))
        m.addItem(openItem)
        m.addItem(logItem)
        aboutItem = menuItem("关于启动器", #selector(actAbout))
        m.addItem(aboutItem)
        m.addItem(.separator())
        m.addItem(extItem)
        updateItem = menuItem("检查更新…", #selector(actUpdate))
        m.addItem(updateItem)
        m.addItem(batchItem)
        m.addItem(.separator())
        restartItem = menuItem("重启清影", #selector(actRestart), key: "r")
        m.addItem(restartItem)
        quitItem = menuItem("退出（会停止服务）", #selector(actQuit), key: "q")
        m.addItem(quitItem)
        statusItem.menu = m
        updateUI()
    }

    func setStatus(_ s: String) {
        statusLine.title = s
    }

    func updateUI() {
        switch state {
        case .running:
            statusLine.title = version.isEmpty ? "清影 · 运行中" : "清影 v\(version) · 运行中"
        case .starting:
            statusLine.title = "正在启动…"
        case .stopping:
            statusLine.title = "正在停止…"
        case .stopped:
            statusLine.title = "清影 · 未运行"
        }
        let up = state == .running
        openItem?.isEnabled = up
        batchItem?.isEnabled = up
        extItem?.isEnabled = up
        restartItem?.isEnabled = !busy
        quitItem?.isEnabled = !busy
        updateItem?.isEnabled = !busy
    }

    // MARK: - 进程 / 端口

    @discardableResult
    func runCmd(_ path: String, _ args: [String], cwd: URL? = nil, env: [String: String]? = nil) -> Int32 {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        if let c = cwd { p.currentDirectoryURL = c }
        if let e = env {
            var m = ProcessInfo.processInfo.environment
            for (k, v) in e { m[k] = v }
            p.environment = m
        }
        if let h = logHandle { p.standardOutput = h; p.standardError = h }
        do { try p.run() } catch { log("runCmd fail \(path): \(error)"); return -1 }
        p.waitUntilExit()
        return p.terminationStatus
    }

    func runCapture(_ path: String, _ args: [String]) -> (Int32, String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return (-1, "") }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return (p.terminationStatus, String(data: data, encoding: .utf8) ?? "")
    }

    func portsOpen() -> Bool {
        let (rc, out) = runCapture("/usr/sbin/lsof", ["-nP", "-iTCP:\(kWebPort)", "-iTCP:\(kParserPort)", "-sTCP:LISTEN"])
        return rc == 0 && !out.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    func forceKillPorts() {
        _ = runCapture("/bin/sh", ["-c", "lsof -ti:\(kWebPort) -ti:\(kParserPort) 2>/dev/null | xargs kill 2>/dev/null; sleep 0.4; lsof -ti:\(kWebPort) -ti:\(kParserPort) 2>/dev/null | xargs kill -9 2>/dev/null"])
    }

    func stopServicesSync() {
        if let p = child, p.isRunning {
            stoppedPids.insert(p.processIdentifier)
            if stoppedPids.count > 16 { stoppedPids.removeAll() ; stoppedPids.insert(p.processIdentifier) }
            kill(p.processIdentifier, SIGTERM)
            let deadline = Date().addingTimeInterval(5)
            while p.isRunning && Date() < deadline { usleep(120_000) }
            if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        }
        child = nil
        forceKillPorts()
    }

    func startServices(open: Bool) {
        guard let py = pythonURL else { return }
        guard !appDir.appendingPathComponent("qingying_run.py").path.isEmpty else { return }
        log("startServices: \(py.path) qingying_run.py (open=\(open))")
        stopServicesSync()
        let p = Process()
        p.executableURL = py
        p.arguments = ["qingying_run.py", "--parent-pid", "\(getpid())"] // 生命周期绑定：启动器没了，服务跟着停
        p.currentDirectoryURL = appDir
        var env = ProcessInfo.processInfo.environment
        env["QINGYING_NO_BROWSER"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        if let h = logHandle { p.standardOutput = h; p.standardError = h }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self = self else { return }
                // 主动停止的旧子进程（重启 / 更新 / 退出流程）：只清引用，绝不触发启动器退出
                if self.stoppedPids.remove(proc.processIdentifier) != nil {
                    if self.child === proc { self.child = nil }
                    return
                }
                if self.child === proc {
                    self.child = nil
                    if self.intentionalStop || self.state == .stopping { return }
                    if true {
                        // 反向绑定：服务被停/崩了，启动器后台随之退出（不留一个「运行中」的假图标）
                        self.log("服务进程已退出（rc=\(proc.terminationStatus)），启动器随之退出。\n")
                        self.exitAfterServiceGone = true
                        exit(0)
                    }
                }
            }
        }
        do { try p.run() } catch {
            log("spawn failed: \(error)")
            alert("启动失败", "无法运行 \(py.path)。\n\n\(error.localizedDescription)")
            state = .stopped
            updateUI()
            return
        }
        child = p
        intentionalStop = false
        state = .starting
        startDeadline = Date().addingTimeInterval(45)
        autoOpen = open
        updateUI()
    }

    // MARK: - Python 环境

    func isExecutable(_ u: URL) -> Bool {
        FileManager.default.isExecutableFile(atPath: u.path)
    }

    /// 探测 python3 的 major*100+minor（不能执行/解析失败返回 nil）
    func pythonMajorMinor(_ exe: String) -> Int? {
        let (rc, out) = runCapture(exe, ["-c", "import sys;print(sys.version_info[0]*100+sys.version_info[1])"])
        guard rc == 0 else { return nil }
        return Int(out.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    /// 选一个 >= 3.10 的 python3（requirements 里 requests==2.33 需要 3.10+；系统自带的 /usr/bin/python3 是 3.9）
    func findSystemPython() -> String? {
        var cands: [String] = []
        let (_, shOut) = runCapture("/bin/sh", ["-c", "command -v python3 2>/dev/null"])
        let viaPath = shOut.trimmingCharacters(in: .whitespacesAndNewlines)
        if !viaPath.isEmpty { cands.append(viaPath) }
        cands += ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/Library/Frameworks/Python.framework/Versions/Current/bin/python3", "/usr/bin/python3"]
        var best: String? = nil
        var bestV = 0
        for c in cands where FileManager.default.isExecutableFile(atPath: c) {
            if let v = pythonMajorMinor(c), v >= 310, v > bestV { best = c; bestV = v }
        }
        return best
    }

    func ensurePython(_ done: @escaping (URL?) -> Void) {
        let venvPy = appDir.appendingPathComponent(".venv/bin/python")
        if isExecutable(venvPy) { done(venvPy); return }
        if let envPy = ProcessInfo.processInfo.environment["QYING_PYTHON"], !envPy.isEmpty, FileManager.default.isExecutableFile(atPath: envPy) {
            done(URL(fileURLWithPath: envPy)); return
        }
        if let bundled = mainBundledPython() { done(bundled); return }
        guard let sys = findSystemPython() else {
            alert("没有找到可用的 Python 3.10+", "macOS 启动器需要 Python 3.10 或更高版本（系统自带的 /usr/bin/python3 是 3.9，依赖装不上）。\n\n请安装 Python 3.10+（python.org 官方安装包，或 Homebrew：brew install python），或运行 app/start.command。")
            if installTest {
                print("SELFTEST_INSTALL ok=false msg=no python>=3.10")
                fflush(stdout)
                exit(4)
            }
            done(nil)
            return
        }
        state = .starting
        statusLine?.title = "首次运行：正在准备运行环境…"
        log("bootstrap venv with \(sys)")
        DispatchQueue.global().async {
            // 1) venv
            _ = self.runCmd(sys, ["-m", "venv", ".venv"], cwd: self.appDir)
            let vpy = self.appDir.appendingPathComponent(".venv/bin/python")
            if self.isExecutable(vpy) {
                _ = self.runCmd(vpy.path, ["-m", "pip", "install", "-q", "-U", "pip"], cwd: self.appDir)
                _ = self.runCmd(vpy.path, ["-m", "pip", "install", "-q", "-r", "requirements.txt"], cwd: self.appDir)
            }
            DispatchQueue.main.async {
                if self.isExecutable(vpy) {
                    done(vpy)
                } else {
                    self.state = .stopped
                    self.updateUI()
                    self.alert("准备运行环境失败", "自动创建 .venv 或安装依赖没有成功。\n\n可以在终端里手工执行：\ncd \"\(self.appDir.path)\"\npython3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt\n\n详情看日志：\(self.launcherLogURL.path)")
                    done(nil)
                }
            }
        }
    }

    func mainBundledPython() -> URL? {
        // 预留：将来若像 Windows 那样随包带 Python，可放在 app/python/bin/python3
        let p = appDir.appendingPathComponent("python/bin/python3")
        return isExecutable(p) ? p : nil
    }

    // MARK: - 轮询

    func ping(_ done: @escaping (String?) -> Void) {
        guard let url = URL(string: "http://127.0.0.1:\(kWebPort)/api/ping") else { done(nil); return }
        pingSession.dataTask(with: url) { data, _, _ in
            var v: String?
            if let d = data, let obj = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any], let s = obj["version"] as? String {
                v = s
            }
            DispatchQueue.main.async { done(v) }
        }.resume()
    }

    func pingVersionSync() -> String? {
        let (_, out) = runCapture("/usr/bin/curl", ["-s", "--max-time", "2", "http://127.0.0.1:\(kWebPort)/api/ping"])
        if let d = out.data(using: .utf8), let obj = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any], let s = obj["version"] as? String {
            return s
        }
        return nil
    }

    func tick() {
        refreshStatusIcon()
        guard !busy else { return }
        if state == .stopping { return }
        ping { [weak self] v in
            guard let self = self else { return }
            if let v = v {
                self.version = v
                if self.state != .running {
                    self.state = .running
                    self.startDeadline = nil
                    self.log("ping ok: v\(v)")
                    self.updateUI()
                    if self.pendingOpen { self.pendingOpen = false; self.openURL("") }
                    if self.autoOpen {
                        self.autoOpen = false
                        self.openURL("")
                        self.showReadyTipOnce()
                    }
                } else {
                    self.updateUI()
                }
                return
            }
            // 没 ping 通
            if self.state == .starting {
                if let d = self.startDeadline, Date() > d {
                    self.startDeadline = nil
                    self.state = .stopped
                    self.updateUI()
                    self.alert("启动超时", "清影服务 45 秒内没有就绪。\n\n查看日志（菜单「查看日志」）里的 web.log / parser.log。")
                }
            } else if self.state == .running && (self.child?.isRunning != true) {
                self.state = .stopped
                self.version = ""
                self.updateUI()
                self.setStatus("清影 · 未运行")
            }
        }
    }

    // MARK: - 动作

    func openURL(_ suffix: String) {
        let s = "http://127.0.0.1:\(kWebPort)\(suffix)"
        if let u = URL(string: s) { NSWorkspace.shared.open(u) }
    }

    @objc func actOpen() { openURL("") }
    @objc func actBatch() { openURL("/batch") }
    @objc func actExt() { openURL("/#ext") }

    @objc func actLogs() {
        let c = QyLogWindow(sources: logSources(), theme: QyTheme.current())
        logCtl = c
        c.show()
    }
    var logCtl: QyLogWindow?

    // MARK: - 关于 / 日志 窗口（对齐 Windows 启动器样式）

    func logSources() -> [(String, URL)] {
        [("启动器", launcherLogURL),
         ("页面 web.log", appDir.appendingPathComponent("web.log")),
         ("解析 parser.log", appDir.appendingPathComponent("parser.log"))]
    }

    func autostartPlistURL() -> URL {
        URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/LaunchAgents/local.qying.launcher.plist")
    }

    func isAutostartOn() -> Bool {
        FileManager.default.fileExists(atPath: autostartPlistURL().path)
    }

    @discardableResult
    func setAutostart(_ on: Bool) -> Bool {
        let plist = autostartPlistURL()
        if on {
            let exe = Bundle.main.executablePath ?? CommandLine.arguments[0]
            let xml = """
            <?xml version="1.0" encoding="UTF-8"?>
            <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
            <plist version="1.0"><dict>
              <key>Label</key><string>local.qying.launcher</string>
              <key>ProgramArguments</key><array><string>\(exe)</string></array>
              <key>EnvironmentVariables</key><dict><key>QYING_AUTOSTART</key><string>1</string></dict>
              <key>RunAtLoad</key><true/>
              <key>LimitLoadToSessionType</key><string>Aqua</string>
            </dict></plist>
            """
            do {
                try FileManager.default.createDirectory(at: plist.deletingLastPathComponent(), withIntermediateDirectories: true)
                try xml.write(to: plist, atomically: true, encoding: .utf8)
            } catch { log("autostart write fail: \(error)"); return isAutostartOn() }
            _ = runCapture("/bin/launchctl", ["bootstrap", "gui/\(getuid())", plist.path])
            _ = runCapture("/bin/launchctl", ["enable", "gui/\(getuid())/local.qying.launcher"])
            log("autostart on")
            return true
        } else {
            _ = runCapture("/bin/launchctl", ["bootout", "gui/\(getuid())/local.qying.launcher"])
            try? FileManager.default.removeItem(at: plist)
            log("autostart off")
            return false
        }
    }

    func modeName() -> String {
        if pythonURL?.path.contains(".venv") == true { return "源码运行（.venv）" }
        if pythonURL != nil { return "源码运行（系统 Python）" }
        return "未就绪"
    }

    func showAboutWindow() {
        let st = state == .running ? "运行中" : (state == .starting ? "正在启动" : "未运行")
        let w = QyAboutWindow(
            theme: QyTheme.current(),
            launcherVer: kLauncherVersion,
            appVersion: version.isEmpty ? "" : version,
            stateText: st,
            modeName: modeName(),
            pages: "http://127.0.0.1:\(kWebPort)",
            python: pythonURL?.path ?? "（未就绪）",
            logPath: launcherLogURL.path,
            autostart: isAutostartOn(),
            onOpenPage: { [weak self] in self?.openURL("") },
            onLog: { [weak self] in self?.actLogs() },
            onRestart: { [weak self] in self?.actRestart() },
            onAutostart: { [weak self] on in self?.setAutostart(on) ?? on }
        )
        aboutCtl = w
        w.show()
    }
    var aboutCtl: QyAboutWindow?

    @objc func actAbout() {
        showAboutWindow()
    }

    @objc func actRestart() {
        guard !busy else { return }
        log("restart")
        intentionalStop = true          // 告诉 terminationHandler：这次退出子进程是我自己触发的，不要跟着退出
        state = .starting
        updateUI()
        DispatchQueue.global().async {
            self.stopServicesSync()
            DispatchQueue.main.async {
                self.ensurePython { py in
                    self.pythonURL = py
                    if py != nil { self.startServices(open: true) }
                }
            }
        }
    }

    @objc func actQuit() {
        quitNow()
    }

    // MARK: - 更新检查

    func installedVersion() -> String {
        if !version.isEmpty { return version }
        if let s = pingVersionSync() { return s }
        let f = appDir.appendingPathComponent("qingying_web.py")
        if let t = try? String(contentsOf: f, encoding: .utf8) {
            for line in t.split(separator: "\n") where line.hasPrefix("VERSION = ") {
                return line.replacingOccurrences(of: "VERSION = ", with: "").replacingOccurrences(of: "\"", with: "").trimmingCharacters(in: .whitespaces)
            }
        }
        return ""
    }

    func versionURL() -> URL {
        if let s = ProcessInfo.processInfo.environment["QYING_UPDATE_URL"], !s.isEmpty, let u = URL(string: s) { return u }
        return URL(string: kDefaultVersionURL)!
    }

    func compareVer(_ a: String, _ b: String) -> Int {
        let pa = a.split(separator: ".").map { Int($0) ?? 0 }
        let pb = b.split(separator: ".").map { Int($0) ?? 0 }
        let n = max(pa.count, pb.count)
        for i in 0..<n {
            let x = i < pa.count ? pa[i] : 0
            let y = i < pb.count ? pb[i] : 0
            if x != y { return x < y ? -1 : 1 }
        }
        return 0
    }

    @objc func actUpdate() {
        guard !busy else { return }
        busy = true
        updateUI()
        let cur = installedVersion()
        let sources = qyVersionSources()
        log("check update, current=\(cur), sources=\(sources.count)")
        DispatchQueue.global().async {
            var best: QyUpdateInfo?
            var bestV2: QyManifestV2?
            var lastErr = ""
            for src in sources {
                let (payload, err) = qyFetchVersionSource(src)
                if let payload = payload {
                    let (info, perr) = qyParseVersionManifest(payload)
                    if let info = info {
                        let (v2, _) = qyParseManifestV2(payload)
                        if let v2 = v2, bestV2 == nil || qyVerCmp(v2.version, bestV2!.version) > 0 { bestV2 = v2 }
                        if best == nil || self.compareVer(info.version, best!.version) > 0 { best = info }
                        if self.compareVer(info.version, cur) > 0 { break }   // 已拿到比当前新的清单，不再查后续源
                    } else {
                        lastErr = perr ?? "版本清单无效"
                        self.log("manifest invalid from \(src.url.host ?? "?"): \(lastErr)")
                    }
                } else {
                    lastErr = err
                    self.log("manifest fetch failed from \(src.url.host ?? "?"): \(err)")
                }
            }
            DispatchQueue.main.async {
                self.busy = false
                self.updateUI()
                guard let info = best else {
                    self.alert("检查更新失败", "没有拿到有效的版本清单。\n\(lastErr.isEmpty ? "网络不可用" : lastErr)\n\n日志：\(self.launcherLogURL.path)")
                    return
                }
                let latest = info.version
                let notes = info.notes.trimmingCharacters(in: .whitespacesAndNewlines)
                let shortNotes = notes.count > 420 ? String(notes.prefix(420)) + "…" : notes
                if self.compareVer(latest, cur) <= 0 {
                    self.alert("已是最新版本", "当前 v\(cur)，仓库最新 v\(latest)。")
                    return
                }
                let patch = bestV2.flatMap { qySelectPatch($0, current: cur, launcherVersion: kLauncherVersion) }
                var modeLine = qyUpdateModeNote(info)
                if let p = patch {
                    let kb = max(1, (p.asset.size ?? 0) / 1024)
                    modeLine = "本次为增量更新：只下载变化的文件（约 \(kb) KB，补丁 SHA-256 校验），备份当前程序文件后替换；下载记录 / 登录态 / 设置保持不变。"
                } else if let f = bestV2?.full {
                    let mb = max(1.0, Double(f.size ?? 0) / 1048576.0)
                    modeLine = String(format: "本次为完整包更新（约 %.1f MB，SHA-256 校验），备份后替换程序文件；用户数据保持不变。", mb)
                }
                let msg = "当前 v\(cur) → 最新 v\(latest)\(info.date.isEmpty ? "" : "（\(info.date)）")\n\n\(shortNotes)\n\n「安装更新」会下载 macOS 更新包，保留登录态 / 下载记录 / 历史。\n\(modeLine)"
                let r = self.alert("发现新版本 v\(latest)", msg, ["安装更新", "前往 Releases", "以后再说"])
                if r == 0 {
                    if let v2 = bestV2, v2.full != nil || patch != nil {
                        self.runUpdateFlow(v2)
                    } else {
                        self.resolveAssetAndInstall(info: info)
                    }
                } else if r == 1 {
                    if let u = URL(string: "https://github.com/\(kRepoSlug)/releases/latest") { NSWorkspace.shared.open(u) }
                }
            }
        }
    }

    func resolveAssetAndInstall(info: QyUpdateInfo) {
        let version = info.version
        busy = true
        updateUI()
        DispatchQueue.global().async {
            var urls: [URL] = []
            if info.mode == .legacyNoSHA {
                // 旧版清单兼容流程：沿用旧逻辑（GitHub API 找资产 → 拼 GitHub 下载地址），不做 SHA 校验
                let api = "https://api.github.com/repos/\(kRepoSlug)/releases/tags/v\(version)"
                let (_, out) = self.runCapture("/usr/bin/curl", ["-s", "--max-time", "20", "-H", "Accept: application/vnd.github+json", api])
                if let d = out.data(using: .utf8), let obj = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any], let assets = obj["assets"] as? [[String: Any]] {
                    for a in assets {
                        if let n = a["name"] as? String, n.contains("macos-source"), let u = a["browser_download_url"] as? String, let uu = URL(string: u) {
                            urls = [uu]
                            break
                        }
                    }
                }
                if urls.isEmpty, let u = URL(string: "https://github.com/\(kRepoSlug)/releases/download/v\(version)/QYing-Local-v\(version)-macos-source.zip") {
                    urls = [u]
                }
                self.log("update \(version): legacy manifest (no macos.sha256) → SHA-256 verification SKIPPED")
            } else {
                urls = info.assetURLs
                self.log("update \(version): macos.sha256 present, candidates=\(urls.map { $0.host ?? "?" }.joined(separator: ","))")
            }
            guard !urls.isEmpty else {
                DispatchQueue.main.async { self.finishUpdate(success: false, msg: "找不到 macOS 源码包下载地址") }
                return
            }
            self.performInstall(zipURLs: urls, newVersion: version, backupCurrent: true, expectedSHA256: info.expectedSHA256, expectedSize: info.expectedSize) { ok, msg in
                DispatchQueue.main.async {
                    self.busy = false
                    self.updateUI()
                    if ok {
                        self.alert("更新完成", "已更新到 v\(version)。")
                    } else {
                        self.alert("更新失败", msg + "\n\n日志：\(self.launcherLogURL.path)")
                    }
                }
            }
        }
    }

    // MARK: - MAC-03：macOS 原生更新（补丁 / 完整包 / 状态机 / 锁 / 启动器自更新）

    func updateStateDir() -> URL {
        if let e = ProcessInfo.processInfo.environment["QYING_STATE_DIR"], !e.isEmpty {
            let u = URL(fileURLWithPath: e)
            try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
            return u
        }
        let u = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support/QYingLocal/update")
        try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }

    func backupRootDir() -> URL {
        if let e = ProcessInfo.processInfo.environment["QYING_BACKUP_DIR"], !e.isEmpty {
            let u = URL(fileURLWithPath: e)
            try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
            return u
        }
        let u = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support/QYingLocal/backups")
        try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }

    /// 同步 POST 到本机服务的更新锁接口（与 Windows 启动器共用同一闸门）
    func gateCall(_ path: String, _ body: [String: Any]) -> (Int, [String: Any]) {
        guard let u = URL(string: "http://127.0.0.1:\(kWebPort)\(path)") else { return (0, [:]) }
        var req = URLRequest(url: u)
        req.httpMethod = "POST"
        req.timeoutInterval = 3
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        let sem = DispatchSemaphore(value: 0)
        var code = 0
        var obj: [String: Any] = [:]
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 3
        cfg.connectionProxyDictionary = [:]
        let sess = URLSession(configuration: cfg)
        let task = sess.dataTask(with: req) { d, r, _ in
            code = (r as? HTTPURLResponse)?.statusCode ?? 0
            if let d = d, let o = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] { obj = o }
            sem.signal()
        }
        task.resume()
        _ = sem.wait(timeout: .now() + 4)
        sess.finishTasksAndInvalidate()
        return (code, obj)
    }

    func gateAcquire() -> Bool {
        let (code, obj) = gateCall("/api/update/lock/acquire", ["owner": "macos-launcher", "pid": Int(getpid())])
        if code == 200, let t = obj["token"] as? String, !t.isEmpty {
            gateToken = t
            return true
        }
        log("gate acquire refused: HTTP \(code) \(obj["error"] as? String ?? "")")
        return false
    }

    func gateRelease() {
        guard !gateToken.isEmpty else { return }
        _ = gateCall("/api/update/lock/release", ["token": gateToken])
        gateToken = ""
    }

    /// 用新引擎执行一次更新（补丁优先，无匹配补丁走完整包）；状态机/备份/回滚/锁都在 QyUpdateCore 里
    func runUpdateFlow(_ mf: QyManifestV2) {
        guard !busy else { return }
        busy = true
        updateUI()
        let cur = installedVersion()
        let installRoot = appDir.deletingLastPathComponent()
        let stateDir = updateStateDir()
        let bRoot = backupRootDir()
        log("runUpdateFlow to=\(mf.version) current=\(cur) launcher=\(kLauncherVersion)")
        DispatchQueue.global().async {
            let deps = QyUpdateDeps(
                fetch: { url, dest in self.download(url: url, to: dest) },
                stopServices: { DispatchQueue.main.sync { self.stopServicesSync() } },
                startServices: { DispatchQueue.main.sync { self.startServices(open: false) } },
                healthCheck: { expected in (self.pingVersionSync() ?? "") == expected },
                acquireGate: { self.gateAcquire() },
                releaseGate: { self.gateRelease() },
                log: { self.log("update: " + $0) },
                healthTimeout: 90)
            let outcome = qyRunUpdate(installRoot: installRoot, appDir: self.appDir, stateDir: stateDir,
                                      backupRoot: bRoot, manifest: mf, current: cur,
                                      launcherVersion: qyNormVer(kLauncherVersion), deps: deps)
            self.log("runUpdateFlow outcome ok=\(outcome.ok) mode=\(outcome.mode) msg=\(outcome.message)")
            DispatchQueue.main.async {
                self.busy = false
                self.updateUI()
                if outcome.ok {
                    if let la = mf.launcher, qyVerCmp(la.version, kLauncherVersion) > 0 {
                        let r = self.alert("应用已更新到 v\(mf.version)",
                                           "启动器可从 v\(kLauncherVersion) 升级到 v\(la.version)。\n升级时启动器会自动重启；若新启动器启动失败会自动回到旧版。",
                                           ["升级启动器", "以后再说"])
                        if r == 0 { self.startLauncherUpdate(la) } else { self.alert("更新完成", "已更新到 v\(mf.version)。") }
                    } else {
                        self.alert("更新完成", "已更新到 v\(mf.version)（\(outcome.mode == "patch" ? "增量补丁" : "完整包")）。")
                    }
                } else {
                    self.alert("更新失败", outcome.message + "\n\n日志：\(self.launcherLogURL.path)")
                }
            }
        }
    }

    /// RESET-03B：只跑「清单资产 → 真实 HTTPS 下载 → size/SHA-256 校验」这一段，用启动器自己的下载代码路径
    func runSelfTestFetch(_ manifestPath: String) {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: manifestPath)) else {
            print("SELFTEST_FETCH ok=false msg=manifest unreadable"); exit(2)
        }
        let parsed = qyParseManifestV2(data)
        guard let m = parsed.0 else {
            print("SELFTEST_FETCH ok=false msg=\(parsed.1 ?? "invalid manifest")"); exit(2)
        }
        let asset = m.full ?? m.patches.first?.asset
        guard let a = asset else { print("SELFTEST_FETCH ok=false msg=no macos asset"); exit(2) }
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("qy-fetch-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        let dest = tmp.appendingPathComponent("asset.zip")
        let t0 = Date()
        let got = qyDownloadVerified(candidates: a.urls, dest: dest, expectedSha: a.sha256, expectedSize: a.size,
                                     fetch: { u, d in self.download(url: u, to: d) },
                                     log: { self.log("fetch: " + $0) })
        let secs = String(format: "%.1f", Date().timeIntervalSince(t0))
        let bytes = qyFileSize(dest) ?? 0
        let sha = qySha256File(dest) ?? ""
        self.log("selftest-fetch ok=\(got.ok) bytes=\(bytes) secs=\(secs) msg=\(got.message)")
        print("SELFTEST_FETCH ok=\(got.ok) bytes=\(bytes) sha256=\(sha) secs=\(secs) msg=\(got.message)")
        try? FileManager.default.removeItem(at: tmp)
        exit(got.ok ? 0 : 1)
    }

    // MARK: - MAC-04：整链路自检（GUI 二进制 + 真实服务 + 真实更新核心）

    func beginSelfTestUpdate(_ manifestPath: String) {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: manifestPath)) else {
            print("SELFTEST_UPDATE ok=false msg=manifest unreadable")
            exit(2)
        }
        let (mf, err) = qyParseManifestV2(data)
        guard let manifest = mf else {
            print("SELFTEST_UPDATE ok=false msg=\(err ?? "invalid manifest")")
            exit(2)
        }
        pendingSelftest = manifest
    }

    func startInstallTestIfNeeded() {
        guard installTest else { return }
        installTest = false
        DispatchQueue.global().async {
            let dl = Date().addingTimeInterval(120)
            while Date() < dl {
                if let v = self.pingVersionSync() {
                    print("SELFTEST_INSTALL ok=true version=\(v) appDir=\(self.appDir.path) venv=\(self.pythonURL?.path ?? "-")")
                    fflush(stdout)
                    DispatchQueue.main.sync { self.stopServicesSync() }
                    exit(0)
                }
                usleep(300_000)
            }
            print("SELFTEST_INSTALL ok=false msg=ping timeout")
            fflush(stdout)
            exit(3)
        }
    }

    func startSelfTestIfNeeded() {
        guard let mf = pendingSelftest else { return }
        pendingSelftest = nil
        let stateDir = updateStateDir()
        let bRoot = backupRootDir()
        let cur = installedVersion()
        let installRoot = appDir.deletingLastPathComponent()
        DispatchQueue.global().async {
            var up = false
            let deadline = Date().addingTimeInterval(40)
            while Date() < deadline {
                if self.pingVersionSync() != nil { up = true; break }
                usleep(300_000)
            }
            if !up {
                print("SELFTEST_UPDATE ok=false msg=service not up")
                exit(3)
            }
            self.log("selftest: service up, version=\(self.pingVersionSync() ?? "?"), starting update to \(mf.version)")
            let deps = QyUpdateDeps(
                fetch: { url, dest in self.download(url: url, to: dest) },
                stopServices: { DispatchQueue.main.sync { self.stopServicesSync() } },
                startServices: { DispatchQueue.main.sync { self.startServices(open: false) } },
                healthCheck: { expected in (self.pingVersionSync() ?? "") == expected },
                acquireGate: { self.gateAcquire() },
                releaseGate: { self.gateRelease() },
                log: { self.log("update: " + $0) },
                healthTimeout: 90)
            let outcome = qyRunUpdate(installRoot: installRoot, appDir: self.appDir, stateDir: stateDir,
                                      backupRoot: bRoot, manifest: mf, current: cur,
                                      launcherVersion: qyNormVer(kLauncherVersion), deps: deps)
            self.log("selftest outcome ok=\(outcome.ok) mode=\(outcome.mode) msg=\(outcome.message)")
            print("SELFTEST_UPDATE ok=\(outcome.ok) mode=\(outcome.mode) rolledBack=\(outcome.rolledBack) msg=\(outcome.message)")
            fflush(stdout)
            // 自检结束：停掉自己起的服务，避免留下孤儿进程
            DispatchQueue.main.sync { self.stopServicesSync() }
            exit(outcome.ok ? 0 : 1)
        }
    }

    /// 启动器自更新：下载 macos_launcher 资产 → 校验 → 暂存 → 由助手在旧进程退出后原子替换（失败回滚）
    func startLauncherUpdate(_ la: QyLauncherAsset) {
        busy = true
        updateUI()
        DispatchQueue.global().async {
            let fm = FileManager.default
            let tmp = fm.temporaryDirectory.appendingPathComponent("qy-launcher-up-\(UUID().uuidString)")
            try? fm.createDirectory(at: tmp, withIntermediateDirectories: true)
            defer { try? fm.removeItem(at: tmp) }
            let zip = tmp.appendingPathComponent("launcher.zip")
            let got = qyDownloadVerified(candidates: la.asset.urls, dest: zip, expectedSha: la.asset.sha256,
                                         expectedSize: la.asset.size,
                                         fetch: { u, d in self.download(url: u, to: d) },
                                         log: { self.log("launcher: " + $0) })
            if !got.ok {
                DispatchQueue.main.async { self.busy = false; self.updateUI(); self.alert("启动器更新失败", got.message) }
                return
            }
            let (_, lerr) = qyZipListSafe(zip)
            if let e = lerr {
                DispatchQueue.main.async { self.busy = false; self.updateUI(); self.alert("启动器更新失败", e) }
                return
            }
            let x = tmp.appendingPathComponent("x")
            if let e = qyExtractZip(zip, to: x) {
                DispatchQueue.main.async { self.busy = false; self.updateUI(); self.alert("启动器更新失败", e) }
                return
            }
            let installRoot = self.appDir.deletingLastPathComponent()
            let (script, perr) = qyPrepareLauncherUpdate(installRoot: installRoot, extracted: x, stateDir: self.updateStateDir(), pid: getpid())
            guard let sc = script else {
                DispatchQueue.main.async { self.busy = false; self.updateUI(); self.alert("启动器更新失败", perr ?? "未知错误") }
                return
            }
            self.log("launcher update staged: \(sc.path) -> v\(la.version)")
            DispatchQueue.main.sync { self.stopServicesSync() }
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/bin/sh")
            p.arguments = [sc.path]
            do { try p.run() } catch {
                DispatchQueue.main.async { self.busy = false; self.updateUI(); self.alert("启动器更新失败", "无法启动替换助手：\(error.localizedDescription)") }
                return
            }
            DispatchQueue.main.async { self.alert("正在升级启动器", "启动器将重启完成升级到 v\(la.version)。"); exit(0) }
        }
    }

    func finishUpdate(success: Bool, msg: String) {
        DispatchQueue.main.async {
            self.busy = false
            self.updateUI()
            if !success { self.alert("更新失败", msg + "\n\n日志：\(self.launcherLogURL.path)") }
        }
    }

    // MARK: - 安装（下载 → 备份 → 覆盖 → 装依赖 → 启动自检 → 失败回滚）

    func performInstall(zipURLs: [URL], newVersion: String, backupCurrent: Bool, expectedSHA256: String?, expectedSize: Int?, completion: @escaping (Bool, String) -> Void) {
        DispatchQueue.global().async {
            let fm = FileManager.default
            let tmp = fm.temporaryDirectory.appendingPathComponent("qying-update-\(UUID().uuidString)")
            try? fm.createDirectory(at: tmp, withIntermediateDirectories: true)
            defer { try? fm.removeItem(at: tmp) }
            let zip = tmp.appendingPathComponent("update.zip")
            let modeText = expectedSHA256 == nil ? "legacy(no sha256, UNVERIFIED)" : "sha256"
            self.log("install \(newVersion) mode=\(modeText) expectedSize=\(expectedSize.map { String($0) } ?? "-") from \(zipURLs.map { $0.absoluteString }.joined(separator: " | "))")

            // 1) 下载 +（新清单）大小 / SHA-256 校验 —— 必须在解压/停服务/备份/覆盖之前完成
            DispatchQueue.main.async { self.statusLine.title = "正在下载 v\(newVersion)…" }
            let got = qyAcquireVerifiedZip(candidates: zipURLs, dest: zip, expectedSHA256: expectedSHA256, expectedSize: expectedSize,
                                           download: { u, d in self.download(url: u, to: d) },
                                           log: { self.log($0) })
            if !got.ok {
                completion(false, got.message)
                return
            }
            // 2) 解压
            DispatchQueue.main.async { self.statusLine.title = "正在解压 v\(newVersion)…" }
            let ex = tmp.appendingPathComponent("x")
            try? fm.createDirectory(at: ex, withIntermediateDirectories: true)
            if self.runCmd("/usr/bin/ditto", ["-x", "-k", zip.path, ex.path]) != 0 {
                completion(false, "解压失败（ditto）")
                return
            }
            guard let srcApp = self.findAppDir(in: ex) else {
                completion(false, "更新包里没有找到 app/qingying_web.py")
                return
            }
            // 3) 停服务
            DispatchQueue.main.async { self.statusLine.title = "正在停服务…" }
            self.stopServicesSync()
            // 4) 备份
            var backup: URL?
            if backupCurrent {
                let old = self.installedVersionFile() ?? "old"
                let ts = Int(Date().timeIntervalSince1970)
                let b = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support/QYingLocal/backups/app-v\(old)-\(ts)")
                try? fm.createDirectory(at: b.deletingLastPathComponent(), withIntermediateDirectories: true)
                if self.backupApp(to: b) { backup = b }
            }
            // 5) 覆盖（保持 .venv / data / .env / cookies / cache / logs 不动）
            DispatchQueue.main.async { self.statusLine.title = "正在覆盖文件…" }
            if self.runCmd("/usr/bin/rsync", ["-a", srcApp.path + "/", self.appDir.path + "/"]) != 0 {
                if let b = backup { _ = self.restoreApp(from: b) }
                completion(false, "覆盖文件失败（rsync）")
                return
            }
            // 6) 补依赖
            var py = self.appDir.appendingPathComponent(".venv/bin/python")
            if !self.isExecutable(py), let sys = self.findSystemPython() {
                _ = self.runCmd(sys, ["-m", "venv", ".venv"], cwd: self.appDir)
            }
            if self.isExecutable(py) {
                DispatchQueue.main.async { self.statusLine.title = "正在安装依赖…" }
                _ = self.runCmd(py.path, ["-m", "pip", "install", "-q", "-r", "requirements.txt"], cwd: self.appDir)
            }
            // 7) 启动自检
            DispatchQueue.main.async { self.statusLine.title = "正在启动 v\(newVersion)…" }
            DispatchQueue.main.sync {
                self.pythonURL = py
                self.startServices(open: false)
            }
            var ok = false
            let deadline = Date().addingTimeInterval(60)
            while Date() < deadline {
                if let v = self.pingVersionSync(), v == newVersion { ok = true; break }
                usleep(500_000)
            }
            // 8) 回滚
            if !ok {
                self.log("update verify failed, rollback")
                self.stopServicesSync()
                if let b = backup { _ = self.restoreApp(from: b) }
                DispatchQueue.main.sync {
                    if self.isExecutable(py) { self.pythonURL = py; self.startServices(open: false) }
                }
                completion(false, "启动自检没有拿到 v\(newVersion)（可能依赖安装失败或版本不符），已回滚到旧版。")
                return
            }
            self.log("update ok v\(newVersion)")
            completion(true, "")
        }
    }

    func installedVersionFile() -> String? {
        let f = appDir.appendingPathComponent("qingying_web.py")
        guard let t = try? String(contentsOf: f, encoding: .utf8) else { return nil }
        for line in t.split(separator: "\n") where line.hasPrefix("VERSION = ") {
            return line.replacingOccurrences(of: "VERSION = ", with: "").replacingOccurrences(of: "\"", with: "").trimmingCharacters(in: .whitespaces)
        }
        return nil
    }

    func findAppDir(in root: URL) -> URL? {
        let fm = FileManager.default
        func hasWeb(_ u: URL) -> Bool { fm.fileExists(atPath: u.appendingPathComponent("qingying_web.py").path) }
        if let en = fm.enumerator(at: root, includingPropertiesForKeys: nil) {
            for case let u as URL in en {
                var isDir: ObjCBool = false
                if fm.fileExists(atPath: u.path, isDirectory: &isDir), isDir.boolValue, u.lastPathComponent == "app", hasWeb(u) {
                    return u
                }
            }
        }
        return nil
    }

    func backupApp(to dest: URL) -> Bool {
        // 只备份代码文件；.venv/data/.env/cache/logs/QYingLocal.app 等状态与重物排除
        let args = ["-a",
                    "--exclude", ".venv", "--exclude", "cache", "--exclude", "logs",
                    "--exclude", "data", "--exclude", "QYingLocal.app",
                    "--exclude", "*.log", "--exclude", "__pycache__", "--exclude", ".DS_Store",
                    "--exclude", ".env", "--exclude", "cookies.txt",
                    appDir.path + "/", dest.path + "/"]
        let rc = runCmd("/usr/bin/rsync", args)
        log("backup rc=\(rc) → \(dest.path)")
        return rc == 0 && FileManager.default.fileExists(atPath: dest.appendingPathComponent("qingying_web.py").path)
    }

    func restoreApp(from backup: URL) -> Bool {
        let rc = runCmd("/usr/bin/rsync", ["-a", backup.path + "/", appDir.path + "/"])
        log("restore rc=\(rc) from \(backup.path)")
        return rc == 0
    }

    func download(url: URL, to dest: URL) -> Bool {
        if url.isFileURL {
            try? FileManager.default.removeItem(at: dest)
            do { try FileManager.default.copyItem(at: url, to: dest); return true } catch { return false }
        }
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 30
        cfg.timeoutIntervalForResource = 600
        let s = URLSession(configuration: cfg, delegate: nil, delegateQueue: nil)
        let task = s.downloadTask(with: url) { tmp, resp, err in
            if let tmp = tmp, (resp as? HTTPURLResponse)?.statusCode == 200 || (resp as? HTTPURLResponse) == nil {
                do {
                    try? FileManager.default.removeItem(at: dest)
                    try FileManager.default.copyItem(at: tmp, to: dest)
                    ok = true
                } catch { ok = false }
            } else {
                self.log("download failed: \(err?.localizedDescription ?? "http \((resp as? HTTPURLResponse)?.statusCode ?? 0)")")
            }
            sem.signal()
        }
        task.resume()
        sem.wait()
        s.finishTasksAndInvalidate()
        return ok
    }

    // MARK: - 无界面安装（测试 / 离线用）

    func silentInstall(zip: URL) {
        let v = installedVersionFile() ?? ""
        log("silentInstall \(zip.path) current=\(v)")
        performInstall(zipURLs: [zip], newVersion: v, backupCurrent: true, expectedSHA256: nil, expectedSize: nil) { ok, msg in
            print(ok ? "INSTALL_OK" : "INSTALL_FAIL \(msg)")
            exit(ok ? 0 : 1)
        }
        RunLoop.main.run()
    }

    // MARK: - 弹窗

    func alert(_ title: String, _ msg: String, _ buttons: [String] = ["好"]) -> Int {
        if selfTest { print("ALERT \(title): \(msg)"); return 0 }
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.alertStyle = .informational
        a.icon = NSApp.applicationIconImage
        a.messageText = title
        a.informativeText = msg
        for b in buttons { a.addButton(withTitle: b) }
        return a.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
    }
}

// MARK: - 启动器 UI（与 Windows QYingLocal.exe 的 AboutForm / LogForm 同风格）

struct QyTheme {
    let dark: Bool
    let bg: NSColor, text: NSColor, sub: NSColor, hover: NSColor, line: NSColor
    let accent: NSColor, accentSoft: NSColor, field: NSColor

    static func c(_ r: Int, _ g: Int, _ b: Int, _ a: CGFloat = 1) -> NSColor {
        NSColor(srgbRed: CGFloat(r)/255, green: CGFloat(g)/255, blue: CGFloat(b)/255, alpha: a)
    }
    static func current() -> QyTheme {
        let dark = NSApp.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        if dark {
            let accent = c(255, 107, 61)
            return QyTheme(dark: true, bg: c(32,33,38), text: c(242,242,244), sub: c(150,153,163), hover: c(52,54,62),
                           line: c(56,58,66), accent: accent, accentSoft: c(66,42,33), field: c(23,24,28))
        }
        let accent = c(255, 90, 42)
        return QyTheme(dark: false, bg: c(252,251,248), text: c(22,23,27), sub: c(138,141,150), hover: c(255,235,224),
                       line: c(231,227,218), accent: accent, accentSoft: c(255,232,220), field: c(245,243,238))
    }
}

final class QyPanel: NSWindow {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
    override func keyDown(with event: NSEvent) {
        if event.keyCode == 53 { close() } else { super.keyDown(with: event) }
    }
}

func qyButton(_ title: String, theme: QyTheme, primary: Bool = false, style0: Bool = false, size: CGFloat = 12.5, bold: Bool = false, w: CGFloat, h: CGFloat = 36, target: AnyObject?, action: Selector) -> NSButton {
    let b = NSButton(title: title, target: target, action: action)
    b.frame = NSRect(x: 0, y: 0, width: w, height: h)
    b.isBordered = false
    b.wantsLayer = true
    b.layer?.cornerRadius = 10
    b.layer?.masksToBounds = true
    var color = theme.text
    if primary {
        b.layer?.backgroundColor = theme.accent.cgColor
        color = .white
    } else if !style0 {
        b.layer?.backgroundColor = NSColor.clear.cgColor
        b.layer?.borderWidth = 1
        b.layer?.borderColor = theme.line.cgColor
    }
    b.attributedTitle = NSAttributedString(string: title, attributes: [
        .font: NSFont.systemFont(ofSize: size, weight: bold || primary ? .semibold : .regular),
        .foregroundColor: color
    ])
    return b
}


/// 自绘文本（多行、按字符换行，给长路径用；NSTextField 在 borderless 窗口里不便按字符折行）
final class QyPathView: NSView {
    var text: String
    var font: NSFont
    var color: NSColor
    init(text: String, font: NSFont, color: NSColor) {
        self.text = text; self.font = font; self.color = color
        super.init(frame: .zero)
    }
    required init?(coder: NSCoder) { fatalError() }
    override func draw(_ dirtyRect: NSRect) {
        let ps = NSMutableParagraphStyle()
        ps.lineBreakMode = .byCharWrapping
        ps.lineSpacing = 1.5
        let attr = NSAttributedString(string: text, attributes: [.font: font, .foregroundColor: color, .paragraphStyle: ps])
        attr.draw(with: bounds, options: [.usesLineFragmentOrigin, .usesFontLeading], context: nil)
    }
}

func qyField(_ text: String, font: NSFont, color: NSColor, wrap: Bool = false, mono: Bool = false) -> NSTextField {
    let t = NSTextField(wrappingLabelWithString: text)
    t.font = mono ? NSFont.monospacedSystemFont(ofSize: font.pointSize, weight: .regular) : font
    t.textColor = color
    t.drawsBackground = false
    t.isBezeled = false
    t.isEditable = false
    t.isSelectable = true
    t.lineBreakMode = wrap ? .byCharWrapping : .byTruncatingTail
    t.maximumNumberOfLines = wrap ? 0 : 1
    t.cell?.wraps = wrap
    t.cell?.isScrollable = !wrap
    return t
}

func textHeight(_ s: String, font: NSFont, width: CGFloat) -> CGFloat {
    // 路径类字符串没有空格，按字符宽度预估行数（byCharWrapping）
    let cw: CGFloat = font.isFixedPitch || font.fontDescriptor.symbolicTraits.contains(.monoSpace) ? (font.pointSize * 0.61) : 12.4
    let per = max(1, Int(width / cw) - 1)
    let lines = max(1, Int(ceil(Double(max(s.count, 1)) / Double(per))))
    let lh: CGFloat = font.pointSize >= 12 ? 17 : 15
    return CGFloat(lines) * lh + 2
}

/// 关于窗口（原生 macOS 风格）：毛玻璃卡片 + 系统控件 + Auto Layout 栅格对齐
final class QyAboutWindow: NSObject {
    private var win: NSWindow!
    private var onOpenPage: () -> Void
    private var onLog: () -> Void
    private var onRestart: () -> Void
    private var onAutostart: (Bool) -> Bool
    private var autoLabel: NSTextField?
    private var autoSwitch: NSSwitch?

    init(theme: QyTheme, launcherVer: String, appVersion: String, stateText: String, modeName: String,
         pages: String, python: String, logPath: String, autostart: Bool,
         onOpenPage: @escaping () -> Void, onLog: @escaping () -> Void, onRestart: @escaping () -> Void,
         onAutostart: @escaping (Bool) -> Bool) {
        self.onOpenPage = onOpenPage
        self.onLog = onLog
        self.onRestart = onRestart
        self.onAutostart = onAutostart
        super.init()
        build(launcherVer: launcherVer, appVersion: appVersion, stateText: stateText, modeName: modeName,
              pages: pages, python: python, logPath: logPath, autostart: autostart)
    }

    private func label(_ s: String, _ size: CGFloat, _ weight: NSFont.Weight = .regular, _ color: NSColor = .labelColor) -> NSTextField {
        let t = NSTextField(labelWithString: s)
        t.font = NSFont.systemFont(ofSize: size, weight: weight)
        t.textColor = color
        t.lineBreakMode = .byTruncatingMiddle
        t.setContentCompressionResistancePriority(.defaultHigh, for: .horizontal)
        return t
    }

    private func wrapValue(_ s: String, mono: Bool) -> NSTextField {
        let t = NSTextField(wrappingLabelWithString: s)
        t.font = mono ? NSFont.monospacedSystemFont(ofSize: 10, weight: .regular) : NSFont.systemFont(ofSize: 12.5)
        t.textColor = .labelColor
        t.isSelectable = true
        t.lineBreakMode = .byCharWrapping
        t.maximumNumberOfLines = 0
        t.cell?.wraps = true
        t.cell?.isScrollable = false
        t.preferredMaxLayoutWidth = 300
        t.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        return t
    }

    private func build(launcherVer: String, appVersion: String, stateText: String, modeName: String, pages: String, python: String, logPath: String, autostart: Bool) {
        let W: CGFloat = 432
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: W, height: 360), styleMask: [.titled, .fullSizeContentView, .closable], backing: .buffered, defer: false)
        w.title = "关于清影启动器"
        w.titlebarAppearsTransparent = true
        w.titleVisibility = .hidden
        w.isMovableByWindowBackground = true
        w.isReleasedWhenClosed = false
        w.backgroundColor = .clear
        w.isOpaque = false
        w.hasShadow = true
        self.win = w

        let vibe = NSVisualEffectView()
        vibe.material = .popover
        vibe.blendingMode = .behindWindow
        vibe.state = .active
        vibe.translatesAutoresizingMaskIntoConstraints = false
        w.contentView = vibe

        let root = NSStackView()
        root.orientation = .vertical
        root.alignment = .leading
        root.spacing = 14
        root.translatesAutoresizingMaskIntoConstraints = false
        vibe.addSubview(root)

        // 头部：图标 + 名称 + 版本
        let icon = NSImageView()
        icon.image = NSApp.applicationIconImage
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.translatesAutoresizingMaskIntoConstraints = false
        icon.widthAnchor.constraint(equalToConstant: 54).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 54).isActive = true
        let title = label("清影启动器", 19, .semibold)
        let sub = label("\(launcherVer) · macOS · 本机运行，文件不上传", 11.5, .regular, .secondaryLabelColor)
        let titles = NSStackView(views: [title, sub])
        titles.orientation = .vertical
        titles.alignment = .leading
        titles.spacing = 2
        let header = NSStackView(views: [icon, titles])
        header.orientation = .horizontal
        header.spacing = 12
        header.alignment = .centerY
        root.addArrangedSubview(header)

        root.addArrangedSubview(separator(width: W - 48))

        // 信息行（两列栅格：标签右对齐，值左对齐）
        let verText = appVersion.isEmpty ? "未检测到 · \(stateText)" : "v\(appVersion) · \(stateText)"
        let link = NSButton(title: pages, target: self, action: #selector(hitPage))
        link.isBordered = false
        link.bezelStyle = .inline
        link.attributedTitle = NSAttributedString(string: pages, attributes: [
            .font: NSFont.systemFont(ofSize: 12.5),
            .foregroundColor: NSColor.controlAccentColor,
            .underlineStyle: NSUnderlineStyle.single.rawValue
        ])
        link.setContentHuggingPriority(.defaultLow, for: .horizontal)

        // 开机自启：状态文字落在值列，开关单独放第三列并右对齐
        let st = label(autostart ? "已开启" : "已关闭", 12.5)
        let sw = NSSwitch()
        sw.state = autostart ? .on : .off
        sw.target = self
        sw.action = #selector(toggleAuto)
        sw.controlSize = .small
        self.autoLabel = st
        self.autoSwitch = sw
        let blank: () -> NSView = { let v = NSView(); v.translatesAutoresizingMaskIntoConstraints = false; v.widthAnchor.constraint(equalToConstant: 0).isActive = true; return v }

        let grid = NSGridView(views: [
            [gridLabel("清影版本"), label(verText, 12.5), blank()],
            [gridLabel("运行模式"), label(modeName, 12.5), blank()],
            [gridLabel("页面地址"), link, blank()],
            [gridLabel("Python"), wrapValue(python, mono: true), blank()],
            [gridLabel("日志"), wrapValue(logPath, mono: true), blank()],
            [gridLabel("开机自启"), st, sw],
        ])
        grid.rowSpacing = 9
        grid.columnSpacing = 14
        grid.rowAlignment = .firstBaseline
        grid.column(at: 0).xPlacement = .trailing
        grid.column(at: 1).xPlacement = .leading
        grid.column(at: 2).xPlacement = .trailing
        grid.cell(atColumnIndex: 2, rowIndex: 5).yPlacement = .center
        root.addArrangedSubview(grid)

        root.addArrangedSubview(separator(width: W - 48))

        // 按钮
        let bLog = NSButton(title: "查看日志", target: self, action: #selector(hitLog))
        bLog.bezelStyle = .rounded
        let bRe = NSButton(title: "重启", target: self, action: #selector(hitRestart))
        bRe.bezelStyle = .rounded
        let bOpen = NSButton(title: "打开清影", target: self, action: #selector(hitOpen))
        bOpen.bezelStyle = .rounded
        bOpen.keyEquivalent = "\r"
        let btnSpacer = NSView()
        btnSpacer.setContentHuggingPriority(.defaultLow, for: .horizontal)
        let btns = NSStackView(views: [btnSpacer, bLog, bRe, bOpen])
        btns.orientation = .horizontal
        btns.spacing = 8
        btns.translatesAutoresizingMaskIntoConstraints = false
        btns.widthAnchor.constraint(equalToConstant: W - 48).isActive = true
        root.addArrangedSubview(btns)

        NSLayoutConstraint.activate([
            root.topAnchor.constraint(equalTo: vibe.topAnchor, constant: 46),
            root.leadingAnchor.constraint(equalTo: vibe.leadingAnchor, constant: 24),
            root.trailingAnchor.constraint(equalTo: vibe.trailingAnchor, constant: -24),
            root.bottomAnchor.constraint(equalTo: vibe.bottomAnchor, constant: -22),
            vibe.widthAnchor.constraint(equalToConstant: W),
        ])
        vibe.layoutSubtreeIfNeeded()
        let h = vibe.fittingSize.height
        w.setContentSize(NSSize(width: W, height: h))
    }

    private func gridLabel(_ s: String) -> NSTextField {
        let t = label(s, 12, .regular, .secondaryLabelColor)
        t.alignment = .right
        return t
    }

    private func separator(width: CGFloat) -> NSView {
        let box = NSBox()
        box.boxType = .separator
        box.translatesAutoresizingMaskIntoConstraints = false
        box.widthAnchor.constraint(equalToConstant: width).isActive = true
        return box
    }

    func show() {
        win.center()
        NSApp.activate(ignoringOtherApps: true)
        win.makeKeyAndOrderFront(nil)
    }

    func snapshot(to path: String) {
        guard let v = win.contentView, let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return }
        v.cacheDisplay(in: v.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
    }
    @objc private func hitOpen() { onOpenPage() }
    @objc private func hitLog() { onLog() }
    @objc private func hitRestart() { onRestart() }
    @objc private func hitPage() { onOpenPage() }
    @objc private func toggleAuto() {
        let want = (autoSwitch?.state == .on)
        let now = onAutostart(want)
        autoSwitch?.state = now ? .on : .off
        autoLabel?.stringValue = now ? "已开启" : "已关闭"
    }
}

/// 日志窗口（原生风格）：毛玻璃 + 分段控件切来源 + 原生按钮 + 圆角文本卡片
final class QyLogWindow: NSObject {
    private let theme: QyTheme
    private let sources: [(String, URL)]
    private var win: NSWindow!
    private var textView: NSTextView!
    private var segment: NSSegmentedControl!
    private var timer: Timer?
    private var index = 0

    init(sources: [(String, URL)], theme: QyTheme) {
        self.sources = sources
        self.theme = theme
        super.init()
        build()
    }

    private func build() {
        let W: CGFloat = 780, H: CGFloat = 560
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: W, height: H), styleMask: [.titled, .fullSizeContentView, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        w.title = "清影 · 日志"
        w.titlebarAppearsTransparent = true
        w.titleVisibility = .hidden
        w.isReleasedWhenClosed = false
        w.backgroundColor = .clear
        w.isOpaque = false
        w.minSize = NSSize(width: 560, height: 360)
        self.win = w

        let vibe = NSVisualEffectView()
        vibe.material = .popover
        vibe.blendingMode = .behindWindow
        vibe.state = .active
        w.contentView = vibe

        let seg = NSSegmentedControl(labels: sources.map { $0.0 }, trackingMode: .selectOne, target: self, action: #selector(pickTab(_:)))
        seg.selectedSegment = 0
        seg.segmentStyle = .rounded
        seg.translatesAutoresizingMaskIntoConstraints = false
        self.segment = seg

        let refresh = NSButton(title: "刷新", target: self, action: #selector(refresh))
        refresh.bezelStyle = .rounded
        refresh.controlSize = .small
        let reveal = NSButton(title: "在 Finder 中显示", target: self, action: #selector(reveal))
        reveal.bezelStyle = .rounded
        reveal.controlSize = .small
        let title = NSTextField(labelWithString: "日志")
        title.font = NSFont.systemFont(ofSize: 13, weight: .semibold)
        title.textColor = .labelColor

        let bar = NSStackView(views: [title, seg, NSView(), refresh, reveal])
        bar.orientation = .horizontal
        bar.alignment = .centerY
        bar.spacing = 10
        bar.translatesAutoresizingMaskIntoConstraints = false
        vibe.addSubview(bar)

        // 文本卡片
        let card = NSBox()
        card.boxType = .custom
        card.cornerRadius = 10
        card.borderWidth = 1
        card.borderColor = NSColor.separatorColor.withAlphaComponent(0.6)
        card.fillColor = NSColor(name: nil) { app in
            app.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? NSColor(srgbRed: 0.09, green: 0.09, blue: 0.10, alpha: 0.55) : NSColor(srgbRed: 1, green: 1, blue: 1, alpha: 0.72)
        }
        card.contentViewMargins = .zero
        card.translatesAutoresizingMaskIntoConstraints = false
        vibe.addSubview(card)

        let scroll = NSScrollView()
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = true
        scroll.autohidesScrollers = false
        scroll.borderType = .noBorder
        scroll.translatesAutoresizingMaskIntoConstraints = false
        let tv = NSTextView()
        tv.isEditable = false
        tv.isSelectable = true
        tv.drawsBackground = false
        tv.textColor = .labelColor
        tv.font = NSFont.monospacedSystemFont(ofSize: 11.5, weight: .regular)
        tv.isVerticallyResizable = true
        tv.isHorizontallyResizable = true
        tv.autoresizingMask = [.width]
        tv.textContainer?.widthTracksTextView = false
        tv.textContainer?.containerSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        tv.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        tv.textContainerInset = NSSize(width: 12, height: 10)
        scroll.documentView = tv
        card.contentView = scroll
        self.textView = tv

        NSLayoutConstraint.activate([
            bar.topAnchor.constraint(equalTo: vibe.topAnchor, constant: 42),
            bar.leadingAnchor.constraint(equalTo: vibe.leadingAnchor, constant: 20),
            bar.trailingAnchor.constraint(equalTo: vibe.trailingAnchor, constant: -20),
            card.topAnchor.constraint(equalTo: bar.bottomAnchor, constant: 12),
            card.leadingAnchor.constraint(equalTo: vibe.leadingAnchor, constant: 20),
            card.trailingAnchor.constraint(equalTo: vibe.trailingAnchor, constant: -20),
            card.bottomAnchor.constraint(equalTo: vibe.bottomAnchor, constant: -18),
            scroll.topAnchor.constraint(equalTo: card.topAnchor, constant: 2),
            scroll.bottomAnchor.constraint(equalTo: card.bottomAnchor, constant: -2),
            scroll.leadingAnchor.constraint(equalTo: card.leadingAnchor, constant: 2),
            scroll.trailingAnchor.constraint(equalTo: card.trailingAnchor, constant: -2),
        ])

        load()
        timer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in self?.load() }
        if let t = timer { RunLoop.main.add(t, forMode: .common) }
    }

    private func load() {
        guard let tv = textView else { return }
        let u = sources[index].1
        var text = ""
        if let fh = try? FileHandle(forReadingFrom: u) {
            let size = (try? fh.seekToEnd()) ?? 0
            let maxBytes: UInt64 = 200 * 1024
            let start = size > maxBytes ? size - maxBytes : 0
            try? fh.seek(toOffset: start)
            if let d = try? fh.readToEnd(), let s = String(data: d, encoding: .utf8) { text = s }
            try? fh.close()
        }
        if text.isEmpty { text = "（暂无日志：\(u.path)）" }
        if tv.string != text {
            let atBottom: Bool = {
                guard let sv = tv.enclosingScrollView else { return true }
                let doc = sv.documentView?.bounds.height ?? 0
                return sv.contentView.bounds.maxY >= doc - 40
            }()
            tv.string = text
            if atBottom { tv.scrollToEndOfDocument(nil) }
        }
    }

    func show() {
        win.center()
        NSApp.activate(ignoringOtherApps: true)
        win.makeKeyAndOrderFront(nil)
    }

    func snapshot(to path: String) {
        guard let v = win.contentView, let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return }
        v.cacheDisplay(in: v.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
    }
    @objc private func pickTab(_ sender: NSSegmentedControl) {
        index = max(0, min(sources.count - 1, sender.selectedSegment))
        load()
    }
    @objc private func refresh() { load() }
    @objc private func reveal() {
        let u = sources[index].1
        if FileManager.default.fileExists(atPath: u.path) {
            NSWorkspace.shared.activateFileViewerSelecting([u])
        } else {
            NSWorkspace.shared.open(u.deletingLastPathComponent())
        }
    }
}
