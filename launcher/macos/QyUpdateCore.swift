// QYing Local · macOS 更新核心（平台无关纯逻辑，不依赖 AppKit）
// MAC-03-B：macOS 独立更新链路 —— 清单解析（patches_macos / macos_launcher）、补丁元数据与白名单、
//           状态机与持久化、更新锁、补丁/完整包应用、备份回滚、启动器自更新（两阶段助手）。
// 只用 Foundation + CryptoKit，可被 QYingLocal.swift（GUI）与 UpdaterCLI（无界面测试）共同编译。

import Foundation
import CryptoKit


// MARK: - URL / SHA 基础校验（与 QYingLocal.swift 原先的私有实现合并到核心，便于无界面测试）

/// 更新地址只允许 HTTPS（明文 HTTP 一律拒绝，即使后续有 SHA-256 校验）
func qyIsHTTPURL(_ u: URL) -> Bool {
    return (u.scheme ?? "").lowercased() == "https"
}

func qyAllowedUpdateHost(_ host: String?) -> Bool {
    guard let h = host?.lowercased(), !h.isEmpty else { return false }
    if h == "github.com" || h.hasSuffix(".github.com") || h == "githubusercontent.com" || h.hasSuffix(".githubusercontent.com") { return true }
    if h == "gitee.com" || h.hasSuffix(".gitee.com") || h == "gitee.io" || h.hasSuffix(".gitee.io") { return true }
    return false
}

func qyIsValidSHA256(_ s: String) -> Bool {
    let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
    guard t.count == 64 else { return false }
    return t.unicodeScalars.allSatisfy { v in
        (v.value >= 48 && v.value <= 57) || (v.value >= 65 && v.value <= 70) || (v.value >= 97 && v.value <= 102)
    }
}

func qyNormalizeSHA256(_ s: String) -> String? {
    let t = s.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    return qyIsValidSHA256(t) ? t : nil
}

// MARK: - 版本

func qyNormVer(_ s: String) -> String {
    var t = s.trimmingCharacters(in: .whitespacesAndNewlines)
    if t.hasPrefix("v") || t.hasPrefix("V") { t.removeFirst() }
    return t
}

/// 点分数字比较（忽略前导 v）。返回 -1 / 0 / 1；非法片段按 0 处理。
func qyVerCmp(_ a: String, _ b: String) -> Int {
    let pa = qyNormVer(a).split(separator: ".").map { Int($0) ?? 0 }
    let pb = qyNormVer(b).split(separator: ".").map { Int($0) ?? 0 }
    let n = max(pa.count, pb.count)
    for i in 0..<n {
        let x = i < pa.count ? pa[i] : 0
        let y = i < pb.count ? pb[i] : 0
        if x != y { return x < y ? -1 : 1 }
    }
    return 0
}

func qyIsPlainVersion(_ s: String) -> Bool {
    let t = qyNormVer(s)
    if t.isEmpty || t.count > 24 { return false }
    let parts = t.split(separator: ".", omittingEmptySubsequences: false)
    if parts.count < 2 || parts.count > 4 { return false }
    for p in parts {
        if p.isEmpty || p.count > 5 { return false }
        if !p.allSatisfy({ $0 >= "0" && $0 <= "9" }) { return false }
    }
    return true
}

// MARK: - 资产引用

struct QyAssetRef {
    var urls: [URL]
    var sha256: String
    var size: Int?
}

/// 测试钩子：允许 file:// 与 http://127.0.0.1（仅 QYING_UPDATE_TEST_ALLOW_LOCAL=1 时生效，正式运行一律拒绝）
func qyTestLocalAllowed() -> Bool {
    return ProcessInfo.processInfo.environment["QYING_UPDATE_TEST_ALLOW_LOCAL"] == "1"
}

func qyAssetURLAllowed(_ u: URL) -> Bool {
    let scheme = (u.scheme ?? "").lowercased()
    if scheme == "https" { return qyAllowedUpdateHost(u.host) }
    if qyTestLocalAllowed() {
        if scheme == "file" { return true }
        if scheme == "http" { return (u.host ?? "") == "127.0.0.1" || (u.host ?? "") == "localhost" }
    }
    return false
}

func qyReadAssetRef(_ obj: [String: Any], label: String) -> (QyAssetRef?, String?) {
    guard let urlStr = obj["url"] as? String, let mainURL = URL(string: urlStr), qyAssetURLAllowed(mainURL) else {
        return (nil, label + ".url 缺失或不在允许的下载域名内")
    }
    guard let shaRaw = obj["sha256"] as? String, let sha = qyNormalizeSHA256(shaRaw) else {
        return (nil, label + ".sha256 不是 64 位十六进制")
    }
    var size: Int? = nil
    if let rawSize = obj["size"] {
        if rawSize is Bool || rawSize is String { return (nil, label + ".size 格式错误") }
        guard let n = rawSize as? NSNumber, n.doubleValue > 0, n.doubleValue == n.doubleValue.rounded(),
              n.doubleValue <= Double(Int.max) else { return (nil, label + ".size 格式错误") }
        size = Int(n.doubleValue)
    }
    var urls: [URL] = [mainURL]
    if let g = obj["url_gitee"] as? String, let gu = URL(string: g), qyAssetURLAllowed(gu),
       gu.absoluteString != mainURL.absoluteString {
        urls.append(gu)
    }
    return (QyAssetRef(urls: urls, sha256: sha, size: size), nil)
}

// MARK: - 清单 v2（macos / patches_macos / macos_launcher）

struct QyMacPatchEntry {
    var from: String
    var to: String
    var asset: QyAssetRef
    var minLauncher: String?
}

struct QyLauncherAsset {
    var version: String
    var asset: QyAssetRef
}

struct QyManifestV2 {
    var version: String
    var notes: String
    var date: String
    var full: QyAssetRef?               // macos（完整包）
    var fullLauncherVersion: String?    // macos.launcher_version
    var patches: [QyMacPatchEntry]      // patches_macos
    var launcher: QyLauncherAsset?      // macos_launcher
}

/// 解析版本清单。返回 (nil, err) 表示清单不可用于更新。
/// - 没有 macos 对象：full=nil（调用方走旧 GitHub 资产解析流程，与旧行为兼容）
/// - patches_macos / macos_launcher：可选；一旦出现必须结构合法，否则拒绝整份清单
func qyParseManifestV2(_ data: Data) -> (QyManifestV2?, String?) {
    guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
        return (nil, "版本清单不是合法 JSON")
    }
    guard let versionRaw = obj["version"] as? String, qyIsPlainVersion(versionRaw) else {
        return (nil, "版本清单缺少合法的 version")
    }
    var v2 = QyManifestV2(version: qyNormVer(versionRaw), notes: obj["notes"] as? String ?? "",
                          date: obj["date"] as? String ?? "", full: nil, fullLauncherVersion: nil,
                          patches: [], launcher: nil)
    if obj.keys.contains("macos") {
        guard let m = obj["macos"] as? [String: Any] else { return (nil, "macos 字段格式错误") }
        let (a, err) = qyReadAssetRef(m, label: "macos")
        if let err = err { return (nil, err) }
        v2.full = a
        if let lv = m["launcher_version"] as? String, qyIsPlainVersion(lv) { v2.fullLauncherVersion = qyNormVer(lv) }
        else if m["launcher_version"] != nil { return (nil, "macos.launcher_version 格式错误") }
    }
    if let raw = obj["patches_macos"] {
        guard let arr = raw as? [Any] else { return (nil, "patches_macos 必须是数组") }
        var seen = Set<String>()
        for (i, it) in arr.enumerated() {
            guard let po = it as? [String: Any] else { return (nil, "patches_macos[\(i)] 必须是对象") }
            guard let from = po["from"] as? String, qyIsPlainVersion(from) else { return (nil, "patches_macos[\(i)].from 非法") }
            guard let to = po["to"] as? String, qyIsPlainVersion(to) else { return (nil, "patches_macos[\(i)].to 非法") }
            let f = qyNormVer(from), t = qyNormVer(to)
            if qyVerCmp(t, f) <= 0 { return (nil, "patches_macos[\(i)] to 必须大于 from") }
            if t != qyNormVer(versionRaw) { return (nil, "patches_macos[\(i)].to 与清单 version 不一致") }
            let (a, err) = qyReadAssetRef(po, label: "patches_macos[\(i)]")
            if let err = err { return (nil, err) }
            if seen.contains(f) { return (nil, "patches_macos 存在重复 from: \(f)") }
            seen.insert(f)
            var ml: String? = nil
            if let m = po["min_launcher"] {
                guard let s = m as? String, qyIsPlainVersion(s) else { return (nil, "patches_macos[\(i)].min_launcher 非法") }
                ml = qyNormVer(s)
            }
            v2.patches.append(QyMacPatchEntry(from: f, to: t, asset: a!, minLauncher: ml))
        }
    }
    if let raw = obj["macos_launcher"] {
        guard let lo = raw as? [String: Any] else { return (nil, "macos_launcher 必须是对象") }
        guard let lv = lo["version"] as? String, qyIsPlainVersion(lv) else { return (nil, "macos_launcher.version 非法") }
        let (a, err) = qyReadAssetRef(lo, label: "macos_launcher")
        if let err = err { return (nil, err) }
        v2.launcher = QyLauncherAsset(version: qyNormVer(lv), asset: a!)
    }
    return (v2, nil)
}

/// 找 from == 当前版本、to == 清单版本 的补丁（忽略 min_launcher，用于给出更准确的提示）
func qyFindPatchIgnoringLauncher(_ m: QyManifestV2, current: String) -> QyMacPatchEntry? {
    let cur = qyNormVer(current)
    return m.patches.first { $0.from == cur && $0.to == m.version }
}

/// 选择补丁：from == 当前版本、to == 清单版本、min_launcher 满足
func qySelectPatch(_ m: QyManifestV2, current: String, launcherVersion: String) -> QyMacPatchEntry? {
    let cur = qyNormVer(current)
    for p in m.patches where p.from == cur && p.to == m.version {
        if let ml = p.minLauncher, qyVerCmp(launcherVersion, ml) < 0 { continue }
        return p
    }
    return nil
}

// MARK: - 补丁元数据与路径白名单

struct QyPatchFile {
    var path: String
    var sha256: String
    var size: Int
}

struct QyPatchMeta {
    var schema: Int
    var platform: String
    var from: String
    var to: String
    var minLauncher: String?
    var files: [QyPatchFile]
    var deletes: [String]
}

let qyPatchAllowedExts: Set<String> = [
    "py", "html", "htm", "js", "mjs", "css", "json", "txt", "md", "png", "jpg", "jpeg", "svg", "ico", "icns",
    "sh", "command", "toml", "cfg", "ini", "map", "woff2"
]

/// 受保护路径：更新永不写入、永不删除（相对安装根目录）
let qyProtectedPaths: [String] = [
    "app/cache/", "app/data/", "app/logs/", "app/update/",
    "app/vendor-media-parser/data/", "app/vendor-media-parser/cookies.txt", "app/vendor-media-parser/.env",
    "app/vendor-media-parser/logs/",
    "app/cookies.txt", "app/.env", "app/.venv/", "app/QYingLocal.app/"
]

/// 判断补丁内相对路径是否允许写入/删除。
/// 规则：必须以 app/ 开头；逐段校验字符集；不得含 .. / 绝对路径 / 反斜杠 / NUL；扩展名白名单；不在受保护路径内。
func qyPatchPathAllowed(_ raw: String) -> Bool {
    if raw.isEmpty || raw.count > 400 { return false }
    if raw.hasPrefix("/") { return false }
    if raw.contains("\\") || raw.contains("\u{0}") { return false }
    if raw.contains("//") { return false }
    let segs = raw.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
    if segs.count < 2 || segs[0] != "app" { return false }
    for s in segs {
        if s.isEmpty || s == "." || s == ".." { return false }
        if s == "__pycache__" || s == ".DS_Store" { return false }
        for ch in s.unicodeScalars {
            let ok = (ch >= "a" && ch <= "z") || (ch >= "A" && ch <= "Z") || (ch >= "0" && ch <= "9")
                || ch == "." || ch == "_" || ch == "-" || ch == "@" || ch == "+"
            if !ok { return false }
        }
    }
    for p in qyProtectedPaths {
        if p.hasSuffix("/") { if raw.hasPrefix(p) { return false } }
        else if raw == p { return false }
    }
    let last = segs[segs.count - 1]
    guard let dot = last.lastIndex(of: ".") else { return false }
    let ext = String(last[last.index(after: dot)...]).lowercased()
    return qyPatchAllowedExts.contains(ext)
}

func qyParsePatchMeta(_ data: Data) -> (QyPatchMeta?, String?) {
    guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
        return (nil, "补丁元数据不是合法 JSON")
    }
    guard let schema = (obj["schema"] as? NSNumber)?.intValue, schema == 1 else { return (nil, "补丁元数据 schema 不受支持") }
    guard let platform = obj["platform"] as? String, platform == "macos" else { return (nil, "补丁元数据 platform 不是 macos") }
    guard let from = obj["from"] as? String, qyIsPlainVersion(from) else { return (nil, "补丁元数据 from 非法") }
    guard let to = obj["to"] as? String, qyIsPlainVersion(to) else { return (nil, "补丁元数据 to 非法") }
    if qyVerCmp(to, from) <= 0 { return (nil, "补丁元数据 to 必须大于 from") }
    var ml: String? = nil
    if let m = obj["min_launcher"] {
        guard let s = m as? String, qyIsPlainVersion(s) else { return (nil, "补丁元数据 min_launcher 非法") }
        ml = qyNormVer(s)
    }
    guard let rawFiles = obj["files"] as? [Any], !rawFiles.isEmpty else { return (nil, "补丁元数据 files 为空") }
    if rawFiles.count > 5000 { return (nil, "补丁元数据 files 条目过多") }
    var files: [QyPatchFile] = []
    var seen = Set<String>()
    for (i, it) in rawFiles.enumerated() {
        guard let fo = it as? [String: Any] else { return (nil, "files[\(i)] 必须是对象") }
        guard let path = fo["path"] as? String, qyPatchPathAllowed(path) else {
            return (nil, "files[\(i)].path 不在允许范围：\(fo["path"] as? String ?? "?")")
        }
        if seen.contains(path) { return (nil, "files 存在重复路径：\(path)") }
        seen.insert(path)
        guard let shaRaw = fo["sha256"] as? String, let sha = qyNormalizeSHA256(shaRaw) else { return (nil, "files[\(i)].sha256 非法") }
        guard let sz = (fo["size"] as? NSNumber)?.intValue, sz >= 0 else { return (nil, "files[\(i)].size 非法") }
        files.append(QyPatchFile(path: path, sha256: sha, size: sz))
    }
    var deletes: [String] = []
    if let rawDel = obj["delete"] {
        guard let arr = rawDel as? [Any] else { return (nil, "补丁元数据 delete 必须是数组") }
        for (i, it) in arr.enumerated() {
            guard let p = it as? String, qyPatchPathAllowed(p) else { return (nil, "delete[\(i)] 不在允许范围") }
            if seen.contains(p) { return (nil, "delete[\(i)] 与 files 冲突：\(p)") }
            deletes.append(p)
        }
    }
    return (QyPatchMeta(schema: schema, platform: platform, from: qyNormVer(from), to: qyNormVer(to),
                        minLauncher: ml, files: files, deletes: deletes), nil)
}

// MARK: - 状态持久化

struct QyUpdateState: Codable {
    var phase: String = "IDLE"
    var from: String = ""
    var to: String = ""
    var mode: String = ""              // patch | full | launcher
    var assetSha: String = ""
    var assetSize: Int = 0
    var backupDir: String = ""
    var stagingDir: String = ""
    var startedAt: Double = 0
    var updatedAt: Double = 0
    var pid: Int32 = 0
    var error: String = ""
    var attempt: Int = 1
}

/// 未正常结束、下次启动需要恢复的 phase
let qyRiskyPhases: Set<String> = ["BACKING_UP", "STOPPING", "APPLYING", "RESTARTING", "HEALTH_CHECK", "ROLLING_BACK", "LAUNCHER_SWAP"]
let qyPreApplyPhases: Set<String> = ["CHECKING", "DOWNLOADING", "VERIFYING"]

func qyStateFile(_ stateDir: URL) -> URL { return stateDir.appendingPathComponent("state.json") }

func qyStateLoad(_ stateDir: URL) -> QyUpdateState? {
    guard let d = try? Data(contentsOf: qyStateFile(stateDir)) else { return nil }
    return try? JSONDecoder().decode(QyUpdateState.self, from: d)
}

@discardableResult
func qyStateSave(_ stateDir: URL, _ s: QyUpdateState) -> Bool {
    let fm = FileManager.default
    try? fm.createDirectory(at: stateDir, withIntermediateDirectories: true)
    var st = s
    st.updatedAt = Date().timeIntervalSince1970
    let enc = JSONEncoder()
    enc.outputFormatting = [.prettyPrinted, .sortedKeys]
    guard let data = try? enc.encode(st) else { return false }
    let tmp = stateDir.appendingPathComponent("state.json.tmp-\(UUID().uuidString)")
    do {
        try data.write(to: tmp, options: .atomic)
        _ = try fm.replaceItemAt(qyStateFile(stateDir), withItemAt: tmp)
        return true
    } catch {
        // replaceItemAt 在目标不存在时会失败：退回直接移动
        try? fm.removeItem(at: qyStateFile(stateDir))
        do { try fm.moveItem(at: tmp, to: qyStateFile(stateDir)); return true } catch { return false }
    }
}

// MARK: - 更新锁（启动器本地锁）

func qyPidAlive(_ pid: Int32) -> Bool {
    if pid <= 0 { return false }
    if pid == getpid() { return true }
    if kill(pid, 0) == 0 { return true }
    return errno == EPERM      // 进程存在但无权发信号（如 pid 1）也算存活
}

/// 获取本地锁（O_CREAT|O_EXCL）。已存在且持有者进程仍存活 → 失败；持有者已死 → 接管。
func qyLockAcquire(_ stateDir: URL, pid: Int32 = getpid()) -> Bool {
    let fm = FileManager.default
    try? fm.createDirectory(at: stateDir, withIntermediateDirectories: true)
    let lockURL = stateDir.appendingPathComponent("lock")
    for _ in 0..<2 {
        let fd = open(lockURL.path, O_CREAT | O_EXCL | O_WRONLY, 0o644)
        if fd >= 0 {
            let text = "\(pid)\n"
            _ = text.withCString { write(fd, $0, strlen($0)) }
            close(fd)
            return true
        }
        // 已存在：读 pid 判断是否存活
        let text = (try? String(contentsOf: lockURL, encoding: .utf8)) ?? ""
        let holder = Int32(text.trimmingCharacters(in: .whitespacesAndNewlines)) ?? 0
        if qyPidAlive(holder) { return false }
        try? fm.removeItem(at: lockURL)
    }
    return false
}

func qyLockRelease(_ stateDir: URL) {
    let lockURL = stateDir.appendingPathComponent("lock")
    let text = (try? String(contentsOf: lockURL, encoding: .utf8)) ?? ""
    let holder = Int32(text.trimmingCharacters(in: .whitespacesAndNewlines)) ?? 0
    if holder == 0 || holder == getpid() { try? FileManager.default.removeItem(at: lockURL) }
}

// MARK: - 哈希 / 进程 / 文件工具

func qySha256File(_ url: URL) -> String? {
    guard let fh = try? FileHandle(forReadingFrom: url) else { return nil }
    defer { try? fh.close() }
    var hasher = SHA256()
    while true {
        let d = (try? fh.read(upToCount: 1 << 20)) ?? nil
        guard let chunk = d, !chunk.isEmpty else { break }
        hasher.update(data: chunk)
    }
    return hasher.finalize().map { String(format: "%02x", $0) }.joined()
}

func qyFileSize(_ url: URL) -> Int? {
    return (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.intValue
}

func qyIsSymlink(_ url: URL) -> Bool {
    return (try? url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) ?? false
}

@discardableResult
func qyRun(_ path: String, _ args: [String], cwd: URL? = nil) -> Int32 {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: path)
    p.arguments = args
    if let c = cwd { p.currentDirectoryURL = c }
    p.standardOutput = FileHandle.nullDevice
    p.standardError = FileHandle.nullDevice
    do { try p.run() } catch { return -1 }
    p.waitUntilExit()
    return p.terminationStatus
}

func qyRunCapture(_ path: String, _ args: [String]) -> (Int32, String) {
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

// MARK: - 下载与校验

/// 依次尝试候选地址下载到 dest，并校验 size/sha256；任一候选成功即返回 true。
func qyDownloadVerified(candidates: [URL], dest: URL, expectedSha: String, expectedSize: Int?,
                        fetch: (URL, URL) -> Bool, log: (String) -> Void) -> (ok: Bool, message: String) {
    let fm = FileManager.default
    var lastErr = "没有可用的下载地址"
    for u in candidates {
        try? fm.removeItem(at: dest)
        log("download try \(u.absoluteString)")
        if !fetch(u, dest) { lastErr = "下载失败：\(u.host ?? u.scheme ?? "?")"; continue }
        guard let sz = qyFileSize(dest), sz > 0 else { lastErr = "下载结果为空"; continue }
        if let es = expectedSize, sz != es { lastErr = "文件大小不符（期望 \(es)，实际 \(sz)）"; continue }
        guard let sha = qySha256File(dest) else { lastErr = "无法计算 SHA-256"; continue }
        if sha != expectedSha { lastErr = "SHA-256 校验失败"; continue }
        return (true, "")
    }
    try? fm.removeItem(at: dest)
    return (false, lastErr)
}

// MARK: - ZIP 预检与安全解压

/// 仅按名称做字符串层面的预检（真正的路径穿越/符号链接在解压后再查一遍）
func qyZipNameSafe(_ name: String) -> Bool {
    if name.isEmpty || name.count > 400 { return false }
    if name.hasPrefix("/") { return false }
    if name.contains("\\") || name.contains("\u{0}") { return false }
    for seg in name.split(separator: "/", omittingEmptySubsequences: false) {
        if seg == ".." { return false }
    }
    return true
}

struct QyZipListing {
    var names: [String] = []
    var symlinks: [String] = []
    var totalUncompressed: Int = 0
}

/// 直接解析 ZIP 中央目录（不依赖 unzip 的本地化输出；可识别符号链接条目）
func qyZipEntries(_ zip: URL) -> (QyZipListing?, String?) {
    guard let d = try? Data(contentsOf: zip) else { return (nil, "无法读取 ZIP 文件") }
    let bytes = [UInt8](d)
    let n = bytes.count
    if n < 22 { return (nil, "ZIP 文件过短") }
    func u16(_ o: Int) -> Int { return Int(bytes[o]) | (Int(bytes[o + 1]) << 8) }
    func u32(_ o: Int) -> Int {
        return Int(bytes[o]) | (Int(bytes[o + 1]) << 8) | (Int(bytes[o + 2]) << 16) | (Int(bytes[o + 3]) << 24)
    }
    // 找 EOCD（签名 0x06054b50）
    let minPos = max(0, n - 65557)
    var eocd = -1
    var i = n - 22
    while i >= minPos {
        if bytes[i] == 0x50 && bytes[i + 1] == 0x4b && bytes[i + 2] == 0x05 && bytes[i + 3] == 0x06 { eocd = i; break }
        i -= 1
    }
    if eocd < 0 { return (nil, "ZIP 缺少中央目录结束记录") }
    let count = u16(eocd + 10)
    let cdSize = u32(eocd + 12)
    let cdOff = u32(eocd + 16)
    if count == 0xFFFF || cdOff == 0xFFFFFFFF || cdSize == 0xFFFFFFFF { return (nil, "不支持 ZIP64 格式") }
    if cdOff + cdSize > n { return (nil, "ZIP 中央目录越界") }
    var listing = QyZipListing()
    var p = cdOff
    for _ in 0..<count {
        if p + 46 > n || bytes[p] != 0x50 || bytes[p + 1] != 0x4b || bytes[p + 2] != 0x01 || bytes[p + 3] != 0x02 {
            return (nil, "ZIP 中央目录条目损坏")
        }
        let madeBy = u16(p + 4)            // high byte: 3 = unix
        let uncomp = u32(p + 24)
        let nameLen = u16(p + 28)
        let extraLen = u16(p + 30)
        let cmtLen = u16(p + 32)
        let extAttr = u32(p + 38)
        let nameStart = p + 46
        if nameStart + nameLen > n { return (nil, "ZIP 条目名越界") }
        let nameBytes = Array(bytes[nameStart..<(nameStart + nameLen)])
        let name = String(bytes: nameBytes, encoding: .utf8) ?? String(decoding: nameBytes, as: UTF8.self)
        listing.names.append(name)
        listing.totalUncompressed += uncomp
        let mode = (extAttr >> 16) & 0xF000
        if (madeBy >> 8) == 3 && mode == 0xA000 { listing.symlinks.append(name) }
        p = nameStart + nameLen + extraLen + cmtLen
    }
    return (listing, nil)
}

/// 列出 zip 条目并做名称预检（路径穿越 / 符号链接 / 数量与体积上限）。返回 (names, error)
func qyZipListSafe(_ zip: URL) -> ([String], String?) {
    let (listing, err) = qyZipEntries(zip)
    guard let l = listing else { return ([], err ?? "无法读取 ZIP 目录") }
    if l.names.isEmpty { return ([], "ZIP 为空") }
    if l.names.count > 6000 { return ([], "ZIP 条目过多（\(l.names.count)）") }
    if l.totalUncompressed > 200 * 1024 * 1024 { return ([], "ZIP 解压后体积过大") }
    for name in l.names {
        if !qyZipNameSafe(name) { return ([], "ZIP 含不安全条目：\(name)") }
    }
    if !l.symlinks.isEmpty { return ([], "ZIP 含符号链接条目：\(l.symlinks[0])") }
    return (l.names, nil)
}

/// 解压到空目录，并对解压结果做符号链接/越界检查。
func qyExtractZip(_ zip: URL, to dir: URL) -> String? {
    let fm = FileManager.default
    try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
    let rc = qyRun("/usr/bin/ditto", ["-x", "-k", zip.path, dir.path])
    if rc != 0 { return "解压失败（ditto 返回 \(rc)）" }
    let rootStd = dir.standardizedFileURL.path
    guard let en = fm.enumerator(at: dir, includingPropertiesForKeys: [.isSymbolicLinkKey, .isDirectoryKey]) else { return nil }
    var total = 0
    for case let u as URL in en {
        total += 1
        if total > 8000 { return "解压结果文件过多" }
        if qyIsSymlink(u) { return "解压结果包含符号链接：\(u.lastPathComponent)" }
        let p = u.standardizedFileURL.resolvingSymlinksInPath().path
        if p != rootStd && !p.hasPrefix(rootStd + "/") { return "解压结果越界：\(u.lastPathComponent)" }
    }
    return nil
}

// MARK: - 备份 / 还原（只含程序文件）

let qyBackupExcludes: [String] = [
    ".venv", "cache", "data", "logs", "update", "QYingLocal.app", "QYingLocal.new.app", "QYingLocal.old.app",
    "*.log", "__pycache__", ".DS_Store", ".env", "cookies.txt"
]

func qyBackupProgramFiles(appDir: URL, to dest: URL) -> Bool {
    let fm = FileManager.default
    try? fm.createDirectory(at: dest, withIntermediateDirectories: true)
    var args = ["-a"]
    for e in qyBackupExcludes { args.append("--exclude"); args.append(e) }
    args.append(appDir.path + "/")
    args.append(dest.path + "/")
    let rc = qyRun("/usr/bin/rsync", args)
    return rc == 0 && fm.fileExists(atPath: dest.appendingPathComponent("qingying_web.py").path)
}

/// 回滚：把备份同步回 appDir，并删除「更新时新增、备份里没有」的程序文件（--delete；被排除的用户数据目录不会被删）
func qyRestoreProgramFiles(from backup: URL, to appDir: URL) -> Bool {
    // --checksum：不信 mtime/size（同秒同大小但内容不同的文件必须被还原）
    var args = ["-a", "--delete", "--checksum"]
    for e in qyBackupExcludes { args.append("--exclude"); args.append(e) }
    args.append(backup.path + "/")
    args.append(appDir.path + "/")
    let rc = qyRun("/usr/bin/rsync", args)
    return rc == 0
}

// MARK: - 应用补丁 / 完整包

struct QyPatchApplyResult { var written: Int; var deleted: Int }

/// 按补丁元数据把 stagedPatchDir/files/<path> 应用到 installRoot/<path>。
/// 先整体校验（存在性、大小、sha256、目标非符号链接），全部通过后才开始写入。
func qyApplyPatch(installRoot: URL, stagedPatchDir: URL, meta: QyPatchMeta) -> (QyPatchApplyResult?, String?) {
    let fm = FileManager.default
    let filesRoot = stagedPatchDir.appendingPathComponent("files")
    // 1) 校验阶段
    for f in meta.files {
        if !qyPatchPathAllowed(f.path) { return (nil, "路径不在白名单：\(f.path)") }
        let src = filesRoot.appendingPathComponent(f.path)
        if !fm.fileExists(atPath: src.path) { return (nil, "补丁缺少文件：\(f.path)") }
        if qyIsSymlink(src) { return (nil, "补丁文件是符号链接：\(f.path)") }
        guard let sz = qyFileSize(src), sz == f.size else { return (nil, "补丁文件大小不符：\(f.path)") }
        guard let sha = qySha256File(src), sha == f.sha256 else { return (nil, "补丁文件 SHA-256 不符：\(f.path)") }
        let dest = installRoot.appendingPathComponent(f.path)
        if fm.fileExists(atPath: dest.path) && qyIsSymlink(dest) { return (nil, "目标文件是符号链接，拒绝覆盖：\(f.path)") }
        var isDir: ObjCBool = false
        if fm.fileExists(atPath: dest.path, isDirectory: &isDir), isDir.boolValue { return (nil, "目标路径是目录：\(f.path)") }
    }
    // 2) 写入阶段
    var written = 0
    for f in meta.files {
        let src = filesRoot.appendingPathComponent(f.path)
        let dest = installRoot.appendingPathComponent(f.path)
        let parent = dest.deletingLastPathComponent()
        do {
            try fm.createDirectory(at: parent, withIntermediateDirectories: true)
            let tmp = parent.appendingPathComponent(".qy-new-\(UUID().uuidString)")
            try fm.copyItem(at: src, to: tmp)
            let mode: Int = (f.path.hasSuffix(".sh") || f.path.hasSuffix(".command")) ? 0o755 : 0o644
            _ = chmod(tmp.path, mode_t(mode))
            if fm.fileExists(atPath: dest.path) {
                _ = try fm.replaceItemAt(dest, withItemAt: tmp)
            } else {
                try fm.moveItem(at: tmp, to: dest)
            }
            written += 1
        } catch {
            return (nil, "写入失败：\(f.path)（\(error.localizedDescription)）")
        }
    }
    // 3) 删除（仅白名单内、且确实存在的普通文件）
    var deleted = 0
    for p in meta.deletes {
        if !qyPatchPathAllowed(p) { return (nil, "delete 路径不在白名单：\(p)") }
        let dest = installRoot.appendingPathComponent(p)
        var isDir: ObjCBool = false
        if fm.fileExists(atPath: dest.path, isDirectory: &isDir) {
            if isDir.boolValue { return (nil, "delete 目标是目录，拒绝：\(p)") }
            if qyIsSymlink(dest) { return (nil, "delete 目标是符号链接，拒绝：\(p)") }
            do { try fm.removeItem(at: dest); deleted += 1 } catch { return (nil, "删除失败：\(p)") }
        }
    }
    return (QyPatchApplyResult(written: written, deleted: deleted), nil)
}

/// 在解压结果里找 app 目录（含 qingying_web.py），返回 (app 目录, 解压根)
func qyFindAppDir(in root: URL) -> URL? {
    let fm = FileManager.default
    if fm.fileExists(atPath: root.appendingPathComponent("app/qingying_web.py").path) {
        return root.appendingPathComponent("app")
    }
    if fm.fileExists(atPath: root.appendingPathComponent("qingying_web.py").path) { return root }
    guard let en = fm.enumerator(at: root, includingPropertiesForKeys: nil) else { return nil }
    for case let u as URL in en {
        var isDir: ObjCBool = false
        if fm.fileExists(atPath: u.path, isDirectory: &isDir), isDir.boolValue, u.lastPathComponent == "app",
           fm.fileExists(atPath: u.appendingPathComponent("qingying_web.py").path) {
            return u
        }
    }
    return nil
}

/// 完整包覆盖：把 srcApp 的程序文件 rsync 到 appDir（不含用户数据与启动器）。
func qyApplyFullPackage(srcApp: URL, appDir: URL) -> String? {
    // --checksum：内容不同就覆盖（即使 size 与 mtime 恰好相同）
    var args = ["-a", "--checksum"]
    for e in qyBackupExcludes { args.append("--exclude"); args.append(e) }
    args.append(srcApp.path + "/")
    args.append(appDir.path + "/")
    let rc = qyRun("/usr/bin/rsync", args)
    if rc != 0 { return "覆盖程序文件失败（rsync 返回 \(rc)）" }
    return nil
}

/// 读取 app/qingying_web.py 的 VERSION
func qyInstalledVersion(appDir: URL) -> String? {
    guard let t = try? String(contentsOf: appDir.appendingPathComponent("qingying_web.py"), encoding: .utf8) else { return nil }
    for line in t.split(separator: "\n") where line.hasPrefix("VERSION = ") {
        return line.replacingOccurrences(of: "VERSION = ", with: "").replacingOccurrences(of: "\"", with: "")
            .trimmingCharacters(in: .whitespaces)
    }
    return nil
}

// MARK: - 补丁暂存校验（只读，不写目标）

func qyVerifyPatchStaging(stagedDir: URL, meta: QyPatchMeta) -> String? {
    let fm = FileManager.default
    let filesRoot = stagedDir.appendingPathComponent("files")
    for f in meta.files {
        if !qyPatchPathAllowed(f.path) { return "路径不在白名单：\(f.path)" }
        let src = filesRoot.appendingPathComponent(f.path)
        if !fm.fileExists(atPath: src.path) { return "补丁缺少文件：\(f.path)" }
        if qyIsSymlink(src) { return "补丁文件是符号链接：\(f.path)" }
        guard let sz = qyFileSize(src), sz == f.size else { return "补丁文件大小不符：\(f.path)" }
        guard let sha = qySha256File(src), sha == f.sha256 else { return "补丁文件 SHA-256 不符：\(f.path)" }
    }
    return nil
}

// MARK: - 启动器自更新（两阶段 + 外部助手）

/// 校验一个目录是合法的 QYingLocal.app
func qyIsLauncherBundle(_ app: URL) -> Bool {
    let fm = FileManager.default
    let plist = app.appendingPathComponent("Contents/Info.plist")
    let exe = app.appendingPathComponent("Contents/MacOS/QYingLocal")
    guard fm.fileExists(atPath: plist.path), fm.isExecutableFile(atPath: exe.path) else { return false }
    guard let d = try? Data(contentsOf: plist),
          let obj = (try? PropertyListSerialization.propertyList(from: d, format: nil)) as? [String: Any],
          let bid = obj["CFBundleIdentifier"] as? String else { return false }
    return bid == "local.qying.launcher"
}

/// 读取 .app 的 CFBundleShortVersionString
func qyBundleVersion(_ app: URL) -> String? {
    guard let d = try? Data(contentsOf: app.appendingPathComponent("Contents/Info.plist")),
          let obj = (try? PropertyListSerialization.propertyList(from: d, format: nil)) as? [String: Any],
          let v = obj["CFBundleShortVersionString"] as? String else { return nil }
    return v
}

/// 把新启动器放到 installRoot/QYingLocal.new.app，并生成替换助手脚本。
/// 助手脚本：等旧 pid 退出 → mv 旧 → mv 新 → open 新 → 等 launcher_ok 标记；无标记则回滚并重新打开旧包。
/// 返回 (脚本路径, 错误)。只做准备，不执行。
func qyPrepareLauncherUpdate(installRoot: URL, extracted: URL, stateDir: URL, pid: Int32) -> (script: URL?, error: String?) {
    let fm = FileManager.default
    // 在解压结果里找 .app
    var found: URL? = nil
    if let en = fm.enumerator(at: extracted, includingPropertiesForKeys: [.isDirectoryKey]) {
        for case let u as URL in en where u.pathExtension == "app" {
            if qyIsLauncherBundle(u) { found = u; break }
        }
    }
    guard let newApp = found else { return (nil, "启动器更新包里没有找到合法的 QYingLocal.app") }
    let cur = installRoot.appendingPathComponent("QYingLocal.app")
    let stagedNew = installRoot.appendingPathComponent("QYingLocal.new.app")
    try? fm.removeItem(at: stagedNew)
    do { try fm.copyItem(at: newApp, to: stagedNew) } catch { return (nil, "暂存新启动器失败：\(error.localizedDescription)") }
    let old = installRoot.appendingPathComponent("QYingLocal.old.app")
    let script = stateDir.appendingPathComponent("launcher-swap.sh")
    let marker = stateDir.appendingPathComponent("launcher_ok").path
    let openCmd = ProcessInfo.processInfo.environment["QYING_OPEN_CMD"] ?? "/usr/bin/open"
    let text = """
    #!/bin/sh
    # QYingLocal 启动器自更新助手（由启动器生成）
    PID=\(pid)
    i=0
    while kill -0 "$PID" 2>/dev/null; do i=$((i+1)); [ $i -gt 60 ] && break; sleep 0.25; done
    CUR="\(cur.path)" NEW="\(stagedNew.path)" OLD="\(old.path)" MARK="\(marker)"
    rm -f "$MARK"
    rm -rf "$OLD"
    if ! mv "$CUR" "$OLD"; then echo "swap: mv old failed" >&2; exit 11; fi
    if ! mv "$NEW" "$CUR"; then echo "swap: mv new failed, rollback" >&2; mv "$OLD" "$CUR"; exit 12; fi
    "\(openCmd)" -n "$CUR" >/dev/null 2>&1 || true
    i=0
    LIMIT="${QYING_SWAP_WAIT_TICKS:-80}"
    while [ ! -f "$MARK" ]; do i=$((i+1)); if [ $i -gt "$LIMIT" ]; then break; fi; sleep 0.25; done
    if [ -f "$MARK" ]; then rm -rf "$OLD"; exit 0; fi
    echo "swap: new launcher did not report ok, rollback" >&2
    rm -rf "$CUR"; mv "$OLD" "$CUR"; "\(openCmd)" -n "$CUR" >/dev/null 2>&1 || true
    exit 13
    """
    do { try text.write(to: script, atomically: true, encoding: .utf8) } catch { return (nil, "写助手脚本失败") }
    _ = chmod(script.path, 0o755)
    return (script, nil)
}

// MARK: - 更新编排

struct QyUpdateDeps {
    var fetch: (URL, URL) -> Bool
    var stopServices: () -> Void
    var startServices: () -> Void
    var healthCheck: (String) -> Bool
    var acquireGate: () -> Bool
    var releaseGate: () -> Void
    var log: (String) -> Void
    var healthTimeout: Double = 20
}

struct QyUpdateOutcome {
    var ok: Bool
    var message: String
    var mode: String        // patch | full | ""
    var rolledBack: Bool
}

func qyNow() -> Double { return Date().timeIntervalSince1970 }

/// 启动时恢复：处理上次未完成的更新。返回说明（nil 表示无需处理）。
func qyRecoverIfNeeded(appDir: URL, stateDir: URL, deps: QyUpdateDeps) -> String? {
    guard var st = qyStateLoad(stateDir) else { return nil }
    let phase = st.phase
    if phase == "IDLE" || phase == "COMMITTED" || phase == "FAILED" || phase == "LAUNCHER_SWAP" { return nil }
    if qyPreApplyPhases.contains(phase) {
        st.phase = "FAILED"; st.error = "上次更新在 \(phase) 阶段中断（尚未改动程序文件）"
        qyStateSave(stateDir, st)
        try? FileManager.default.removeItem(atPath: st.stagingDir)
        deps.log("recover: pre-apply phase \(phase) -> FAILED")
        return "上次更新在 \(phase) 阶段中断，已中止（未改动程序文件）"
    }
    guard qyRiskyPhases.contains(phase) else { return nil }
    let cur = qyInstalledVersion(appDir: appDir) ?? ""
    deps.log("recover: risky phase \(phase), current=\(cur), expected=\(st.to)")
    if !st.to.isEmpty && qyNormVer(cur) == qyNormVer(st.to) {
        st.phase = "COMMITTED"; st.error = ""
        qyStateSave(stateDir, st)
        return "上次更新已生效（v\(st.to)），已确认提交"
    }
    // 未生效 → 用备份还原
    let b = URL(fileURLWithPath: st.backupDir)
    var restored = false
    if !st.backupDir.isEmpty && FileManager.default.fileExists(atPath: b.path) {
        restored = qyRestoreProgramFiles(from: b, to: appDir)
    }
    st.phase = "FAILED"
    st.error = restored ? "上次更新中断，已从备份恢复" : "上次更新中断，备份还原失败，请手动恢复备份：\(st.backupDir)"
    qyStateSave(stateDir, st)
    try? FileManager.default.removeItem(atPath: st.stagingDir)
    deps.log("recover: restored=\(restored)")
    return st.error
}

/// 执行一次更新（补丁优先，无匹配补丁或补丁不可用时回退完整包）。
func qyRunUpdate(installRoot: URL, appDir: URL, stateDir: URL, backupRoot: URL,
                 manifest: QyManifestV2, current: String, launcherVersion: String,
                 deps: QyUpdateDeps) -> QyUpdateOutcome {
    let fm = FileManager.default
    let log = deps.log
    guard qyLockAcquire(stateDir) else {
        return QyUpdateOutcome(ok: false, message: "另一个更新正在进行，请稍候", mode: "", rolledBack: false)
    }
    defer { qyLockRelease(stateDir) }

    var st = QyUpdateState()
    st.from = qyNormVer(current); st.to = manifest.version; st.pid = getpid()
    st.startedAt = qyNow()
    let staging = stateDir.appendingPathComponent("staging/\(UUID().uuidString.prefix(8))")
    st.stagingDir = staging.path
    try? fm.createDirectory(at: staging, withIntermediateDirectories: true)
    func save(_ phase: String) { st.phase = phase; qyStateSave(stateDir, st) }
    func fail(_ msg: String, rolledBack: Bool = false, releaseGate: Bool = false) -> QyUpdateOutcome {
        st.phase = "FAILED"; st.error = msg; qyStateSave(stateDir, st)
        try? fm.removeItem(at: staging)
        if releaseGate { deps.releaseGate() }
        log("update FAILED: \(msg)")
        return QyUpdateOutcome(ok: false, message: msg, mode: st.mode, rolledBack: rolledBack)
    }

    // 0) 恢复检查
    if let note = qyRecoverIfNeeded(appDir: appDir, stateDir: stateDir, deps: deps) { log("recovered before update: \(note)") }

    // 1) 计划
    let patch = qySelectPatch(manifest, current: current, launcherVersion: launcherVersion)
    let plan: String
    if patch != nil { plan = "patch" }
    else if manifest.full != nil { plan = "full" }
    else if let cand = qyFindPatchIgnoringLauncher(manifest, current: current), let ml = cand.minLauncher {
        return fail("该补丁需要启动器 >= \(ml)（当前 \(launcherVersion)），请先更新启动器或改用完整包")
    }
    else { return fail("清单里没有适用于当前版本 v\(current) 的 macOS 补丁或完整包") }
    st.mode = plan
    save("CHECKING")
    log("plan=\(plan) from=\(st.from) to=\(st.to) launcher=\(launcherVersion)")

    // 2) 下载 + 校验（zip 级）
    let asset = plan == "patch" ? patch!.asset : manifest.full!
    st.assetSha = asset.sha256; st.assetSize = asset.size ?? 0
    save("DOWNLOADING")
    let zip = staging.appendingPathComponent("asset.zip")
    let got = qyDownloadVerified(candidates: asset.urls, dest: zip, expectedSha: asset.sha256, expectedSize: asset.size,
                                 fetch: deps.fetch, log: log)
    if !got.ok { return fail(got.message) }

    // 3) 解压 + 内容校验
    save("VERIFYING")
    let (_, listErr) = qyZipListSafe(zip)
    if let e = listErr { return fail(e) }
    let xdir = staging.appendingPathComponent("x")
    if let e = qyExtractZip(zip, to: xdir) { return fail(e) }

    var patchMeta: QyPatchMeta? = nil
    var srcApp: URL? = nil
    if plan == "patch" {
        let metaURL = xdir.appendingPathComponent("meta/patch_macos.json")
        guard let md = try? Data(contentsOf: metaURL) else { return fail("补丁缺少 meta/patch_macos.json") }
        let (m, err) = qyParsePatchMeta(md)
        guard let meta = m else { return fail(err ?? "补丁元数据无效") }
        if meta.from != st.from { return fail("补丁来源版本不匹配（补丁 from=\(meta.from)，本机 v\(st.from)）") }
        if meta.to != st.to { return fail("补丁目标版本与清单不一致（补丁 to=\(meta.to)，清单 \(st.to)）") }
        if let ml = meta.minLauncher, qyVerCmp(launcherVersion, ml) < 0 {
            return fail("该补丁需要启动器 >= \(ml)（当前 \(launcherVersion)），请先更新启动器或改用完整包")
        }
        if let e = qyVerifyPatchStaging(stagedDir: xdir, meta: meta) { return fail(e) }
        patchMeta = meta
    } else {
        guard let a = qyFindAppDir(in: xdir) else { return fail("完整包里没有找到 app/qingying_web.py") }
        let v = qyInstalledVersion(appDir: a) ?? ""
        if qyNormVer(v) != st.to { return fail("完整包版本（\(v.isEmpty ? "未知" : v)）与清单版本 \(st.to) 不一致") }
        srcApp = a
    }

    // 4) 环境预检 + 备份
    if access(appDir.path, W_OK | X_OK) != 0 { return fail("应用目录不可写：\(appDir.path)") }
    save("BACKING_UP")
    let ts = Int(Date().timeIntervalSince1970)
    let bdir = backupRoot.appendingPathComponent("app-v\(st.from)-to-\(st.to)-\(ts)")
    if !qyBackupProgramFiles(appDir: appDir, to: bdir) { return fail("备份当前程序文件失败，已中止（未改动任何文件）") }
    st.backupDir = bdir.path
    save("BACKING_UP")

    // 5) 更新闸门（与下载/转码任务互斥）
    if !deps.acquireGate() {
        return fail("还有下载 / 转码任务在进行，等它完成后再更新（未改动任何文件）", releaseGate: false)
    }
    // 6) 停服务
    save("STOPPING"); deps.stopServices()
    // 7) 应用
    save("APPLYING")
    var applyErr: String? = nil
    if let meta = patchMeta {
        let (_, err) = qyApplyPatch(installRoot: installRoot, stagedPatchDir: xdir, meta: meta)
        applyErr = err
    } else if let sa = srcApp {
        applyErr = qyApplyFullPackage(srcApp: sa, appDir: appDir)
    }
    func rollback(_ reason: String) -> QyUpdateOutcome {
        log("rollback: \(reason)")
        save("ROLLING_BACK")
        let ok = qyRestoreProgramFiles(from: bdir, to: appDir)
        deps.startServices()
        let msg = ok ? "\(reason)；已回滚到 v\(st.from)" : "\(reason)；回滚失败，备份在 \(bdir.path)"
        st.phase = "FAILED"; st.error = msg; qyStateSave(stateDir, st)
        try? fm.removeItem(at: staging)
        deps.releaseGate()
        return QyUpdateOutcome(ok: false, message: msg, mode: plan, rolledBack: ok)
    }
    if let e = applyErr { return rollback(e) }

    // 8) 重启 + 健康检查
    save("RESTARTING"); deps.startServices()
    save("HEALTH_CHECK")
    let deadline = Date().addingTimeInterval(deps.healthTimeout)
    var healthy = false
    while Date() < deadline {
        if deps.healthCheck(st.to) { healthy = true; break }
        usleep(300_000)
    }
    if !healthy { return rollback("更新后启动自检未通过（没有拿到 v\(st.to)）") }

    // 9) 提交
    save("COMMITTED")
    try? fm.removeItem(at: staging)
    deps.releaseGate()
    pruneBackups(backupRoot)
    log("update OK to \(st.to) mode=\(plan)")
    return QyUpdateOutcome(ok: true, message: "已更新到 v\(st.to)", mode: plan, rolledBack: false)
}

/// 只保留最近 2 份备份
func pruneBackups(_ backupRoot: URL) {
    let fm = FileManager.default
    guard let items = try? fm.contentsOfDirectory(at: backupRoot, includingPropertiesForKeys: [.contentModificationDateKey]) else { return }
    let sorted = items.sorted { a, b in
        let da = (try? a.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? Date.distantPast
        let db = (try? b.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? Date.distantPast
        return da > db
    }
    for (i, u) in sorted.enumerated() where i >= 2 { try? fm.removeItem(at: u) }
}
