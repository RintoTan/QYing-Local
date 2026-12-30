// INT-02B-11-A · 启动器更新器协议测试（必须调用真实 QyJson / QyUrl / QyManifest）
//
// 运行环境：Windows + .NET Framework 4.x 自带 csc.exe（与 launcher\build.ps1 相同工具链）。
// 编译（在仓库根目录执行；/main 指定测试入口，QYingLocal.cs 的 Program.Main 不会被使用）：
//   C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:exe /codepage:65001 ^
//     /out:QyUpdaterTests.exe /main:QYingLocal.QyUpdaterTests ^
//     /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll ^
//     /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll ^
//     launcher\QYingLocal.cs scripts\tests\QyUpdaterTests.cs
// 运行：
//   QyUpdaterTests.exe scripts\tests\fixtures\updater\cases.json
// 退出码：0 全部通过；1 有失败；2 夹具无法读取/解析。
//
// 说明：本测试只调用纯静态逻辑（QyJson / QyUrl / QyManifest），不创建窗体、不访问真实网络。
// HTTP 重定向与端口行为由 scripts\tests\test_updater_protocol.py 的等价模型覆盖。

using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace QYingLocal
{
    internal static class QyUpdaterTests
    {
        private static int _pass = 0;
        private static int _fail = 0;
        private static int _cases = 0;

        private static int Main(string[] args)
        {
            string path = args.Length > 0 ? args[0] : Path.Combine("scripts", "tests", "fixtures", "updater", "cases.json");
            string text;
            try { text = File.ReadAllText(path, Encoding.UTF8); }
            catch (Exception ex) { Console.WriteLine("FIXTURE READ FAIL: " + ex.Message); return 2; }
            object rootObj;
            string perr;
            if (!QyJson.TryParse(text, out rootObj, out perr)) { Console.WriteLine("FIXTURE PARSE FAIL: " + perr); return 2; }
            Dictionary<string, object> root = rootObj as Dictionary<string, object>;
            if (root == null) { Console.WriteLine("FIXTURE ROOT NOT OBJECT"); return 2; }

            RunJson(root);
            RunAccessor(root);
            RunUrl(root);
            RunRedirect(root);
            RunManifest(root);
            RunEnvelope(root);
            RunPolicyChecks();
            RunFileOpsChecks();

            Console.WriteLine("SUMMARY cases=" + _cases + " pass=" + _pass + " fail=" + _fail);
            return _fail == 0 ? 0 : 1;
        }

        private static bool Contains(string s, string sub)
        {
            if (s == null) s = "";
            if (sub == null || sub.Length == 0) return true;
            return s.IndexOf(sub, StringComparison.OrdinalIgnoreCase) >= 0;
        }

        private static void Case(string id, bool ok, string desc)
        {
            _cases++;
            if (ok) { _pass++; Console.WriteLine("PASS " + id + "  " + desc); }
            else { _fail++; Console.WriteLine("FAIL " + id + "  " + desc); }
        }

        private static object GetPath(Dictionary<string, object> obj, string path)
        {
            object cur = obj;
            string[] parts = path.Split('.');
            for (int i = 0; i < parts.Length; i++)
            {
                Dictionary<string, object> d = cur as Dictionary<string, object>;
                if (d != null)
                {
                    object next;
                    if (!d.TryGetValue(parts[i], out next)) return null;
                    cur = next;
                    continue;
                }
                List<object> l = cur as List<object>;
                if (l != null)
                {
                    int idx;
                    if (!int.TryParse(parts[i], out idx) || idx < 0 || idx >= l.Count) return null;
                    cur = l[idx];
                    continue;
                }
                return null;
            }
            return cur;
        }

        private static void RunJson(Dictionary<string, object> root)
        {
            List<object> cases = QyJson.OptArr(root, "json_cases");
            for (int i = 0; i < cases.Count; i++)
            {
                Dictionary<string, object> c = (Dictionary<string, object>)cases[i];
                string id = QyJson.GetStr(c, "id");
                string input = QyJson.GetStr(c, "input");
                string expect = QyJson.GetStr(c, "parse");
                object val;
                string err;
                bool ok = QyJson.TryParse(input, out val, out err);
                if (expect == "error")
                {
                    bool pass = !ok && Contains(err, QyJson.OptStr(c, "contains"));
                    Case(id, pass, pass ? "解析拒绝" : "期望解析失败但实际=" + (ok ? "成功" : "err=" + err));
                    continue;
                }
                if (!ok) { Case(id, false, "期望解析成功但失败: " + err); continue; }
                bool all = true;
                string detail = "";
                List<object> checks = QyJson.OptArr(c, "checks");
                if (checks != null)
                {
                    for (int k = 0; k < checks.Count; k++)
                    {
                        Dictionary<string, object> ch = (Dictionary<string, object>)checks[k];
                        string p = QyJson.GetStr(ch, "path");
                        string type = QyJson.GetStr(ch, "type");
                        object got = GetPath((Dictionary<string, object>)val, p);
                        bool good = false;
                        if (type == "str") good = (got is string) && string.Equals((string)got, QyJson.GetStr(ch, "value"), StringComparison.Ordinal);
                        else if (type == "long") good = (got is long) && ((long)got == QyJson.GetLong(ch, "value"));
                        else if (type == "bool") good = (got is bool) && ((bool)got == QyJson.GetBool(ch, "value"));
                        else if (type == "null") good = (got == null);
                        else if (type == "arr") good = (got is List<object>);
                        else if (type == "obj") good = (got is Dictionary<string, object>);
                        if (!good) { all = false; detail += " 检查失败 path=" + p + " type=" + type + "；"; }
                    }
                }
                Case(id, all, all ? "解析与字段检查通过" : detail);
            }
        }

        private static void RunAccessor(Dictionary<string, object> root)
        {
            List<object> cases = QyJson.OptArr(root, "accessor_cases");
            for (int i = 0; i < cases.Count; i++)
            {
                Dictionary<string, object> c = (Dictionary<string, object>)cases[i];
                string id = QyJson.GetStr(c, "id");
                string input = QyJson.GetStr(c, "input");
                string op = QyJson.GetStr(c, "op");
                string key = QyJson.GetStr(c, "key");
                string expect = QyJson.GetStr(c, "expect");
                if (op == "parse")
                {
                    object v0;
                    string e0;
                    bool ok0 = QyJson.TryParse(input, out v0, out e0);
                    bool pass0 = !ok0 && Contains(e0, QyJson.OptStr(c, "contains"));
                    Case(id, pass0, pass0 ? "解析阶段拒绝" : "期望解析失败，实际=" + (ok0 ? "成功" : e0));
                    continue;
                }
                object rootVal;
                string perr;
                if (!QyJson.TryParse(input, out rootVal, out perr)) { Case(id, false, "输入解析失败: " + perr); continue; }
                Dictionary<string, object> d = rootVal as Dictionary<string, object>;
                bool ok = false;
                bool errored = false;
                string e = "";
                string sval = null;
                long lval = 0;
                bool has = false;
                bool nullObj = false;
                try
                {
                    if (op == "getstr") sval = QyJson.GetStr(d, key);
                    else if (op == "getlong") lval = QyJson.GetLong(d, key);
                    else if (op == "optlong") has = QyJson.TryGetOptLong(d, key, out lval);
                    else if (op == "getbool") { ok = QyJson.GetBool(d, key); }
                    else if (op == "getobj") { ok = QyJson.GetObj(d, key) != null; }
                    else if (op == "optobj") { nullObj = QyJson.OptObj(d, key) == null; }
                    else if (op == "optarr") { ok = QyJson.OptArr(d, key) != null; }
                }
                catch (QyJsonException ex) { errored = true; e = ex.Message; }
                if (expect == "error")
                {
                    bool pass = errored && Contains(e, QyJson.OptStr(c, "contains"));
                    Case(id, pass, pass ? "类型错误被拒绝: " + e : "期望类型错误，实际=" + (errored ? e : "未报错"));
                }
                else if (expect == "missing")
                {
                    bool pass = !errored && !has;
                    Case(id, pass, pass ? "缺失返回 false" : "期望缺失，实际 has=" + has + " err=" + e);
                }
                else if (expect == "null")
                {
                    bool pass = !errored && nullObj;
                    Case(id, pass, pass ? "缺失返回 null" : "期望 null, err=" + e);
                }
                else
                {
                    bool pass;
                    if (op == "optlong" || op == "getlong") pass = !errored && has || (!errored && op == "getlong") ;
                    if (op == "optlong") pass = !errored && has && lval == QyJson.GetLong(c, "value");
                    else if (op == "getlong") pass = !errored && lval == QyJson.GetLong(c, "value");
                    else if (op == "getstr") pass = !errored && string.Equals(sval, QyJson.GetStr(c, "value"), StringComparison.Ordinal);
                    else if (op == "getbool") pass = !errored && ok == QyJson.GetBool(c, "value");
                    else pass = !errored;
                    Case(id, pass, pass ? "读取正确" : "读取不符 err=" + e);
                }
            }
        }

        private static QyUrlKind Kind(string s)
        {
            return s == "manifest" ? QyUrlKind.ManifestSource : QyUrlKind.Asset;
        }

        private static void RunUrl(Dictionary<string, object> root)
        {
            List<object> cases = QyJson.OptArr(root, "url_cases");
            for (int i = 0; i < cases.Count; i++)
            {
                Dictionary<string, object> c = (Dictionary<string, object>)cases[i];
                string id = QyJson.GetStr(c, "id");
                string url = QyJson.GetStr(c, "url");
                string kind = QyJson.GetStr(c, "kind");
                string expect = QyJson.GetStr(c, "expect");
                Uri uri;
                string err;
                bool ok = QyUrl.Validate(url, Kind(kind), out uri, out err);
                if (expect == "ok")
                    Case(id, ok, ok ? "允许 " + uri.Host : "期望允许但被拒绝: " + err);
                else
                {
                    bool pass = !ok && Contains(err, QyJson.OptStr(c, "contains"));
                    Case(id, pass, pass ? "拒绝: " + err : "期望拒绝但实际=" + (ok ? "允许" : err));
                }
            }
        }

        private static void RunRedirect(Dictionary<string, object> root)
        {
            List<object> cases = QyJson.OptArr(root, "redirect_cases");
            for (int i = 0; i < cases.Count; i++)
            {
                Dictionary<string, object> c = (Dictionary<string, object>)cases[i];
                string id = QyJson.GetStr(c, "id");
                string cur = QyJson.GetStr(c, "current");
                string loc = QyJson.GetStr(c, "location");
                string kind = QyJson.GetStr(c, "kind");
                long redirects = QyJson.GetLong(c, "redirects");
                string expect = QyJson.GetStr(c, "expect");
                Uri next;
                string err;
                bool ok = QyUrl.ValidateRedirect(cur, loc, Kind(kind), (int)redirects, out next, out err);
                if (expect == "ok")
                {
                    string wantHost = QyJson.OptStr(c, "next_host") ?? "";
                    bool pass = ok && (wantHost.Length == 0 || string.Equals(next.Host, wantHost, StringComparison.Ordinal));
                    Case(id, pass, pass ? "允许重定向 → " + (next == null ? "?" : next.Host) : "期望允许但=" + (ok ? "host " + next.Host : err));
                }
                else
                {
                    bool pass = !ok && Contains(err, QyJson.OptStr(c, "contains"));
                    Case(id, pass, pass ? "拒绝: " + err : "期望拒绝但实际=" + (ok ? "允许 " + next.Host : err));
                }
            }
        }

        private static void RunManifest(Dictionary<string, object> root)
        {
            List<object> cases = QyJson.OptArr(root, "manifest_cases");
            for (int i = 0; i < cases.Count; i++)
            {
                Dictionary<string, object> c = (Dictionary<string, object>)cases[i];
                string id = QyJson.GetStr(c, "id");
                string input = QyJson.GetStr(c, "input");
                string expect = QyJson.GetStr(c, "expect");
                object val;
                string perr;
                if (!QyJson.TryParse(input, out val, out perr)) { Case(id, false, "夹具 JSON 本身无法解析: " + perr); continue; }
                QyManifestInfo info;
                string verr;
                bool ok = QyManifest.TryValidate(val, out info, out verr);
                if (expect == "error")
                {
                    bool pass = !ok && Contains(verr, QyJson.OptStr(c, "contains"));
                    Case(id, pass, pass ? "清单拒绝: " + verr : "期望拒绝，实际=" + (ok ? "通过" : verr));
                    continue;
                }
                if (!ok) { Case(id, false, "期望清单有效但=" + verr); continue; }
                bool all = true;
                string detail = "";
                string wantVer = QyJson.OptStr(c, "version");
                if (wantVer != null && !string.Equals(info.Version, wantVer, StringComparison.Ordinal)) { all = false; detail += " version=" + info.Version; }
                string wantZipSha = QyJson.OptStr(c, "zip_sha");
                if (wantZipSha != null && !string.Equals(info.Zip.Sha256, wantZipSha, StringComparison.Ordinal)) { all = false; detail += " zip_sha 不符"; }
                long wantZipSize = 0;
                if (QyJson.TryGetOptLong(c, "zip_size", out wantZipSize)) { if (info.Zip.Size != wantZipSize) { all = false; detail += " zip_size=" + info.Zip.Size; } }
                long wantPatchCount = 0;
                if (QyJson.TryGetOptLong(c, "patch_count", out wantPatchCount)) { if (info.Patches.Count != wantPatchCount) { all = false; detail += " patch_count=" + info.Patches.Count; } }
                string pfrom = QyJson.OptStr(c, "patch_from");
                if (pfrom != null)
                {
                    QyPatchInfo pi = QyManifest.FindPatch(info, pfrom);
                    if (pi == null) { all = false; detail += " 找不到 from=" + pfrom + " 的补丁"; }
                    else
                    {
                        string psha = QyJson.OptStr(c, "patch_sha");
                        if (psha != null && !string.Equals(pi.Asset.Sha256, psha, StringComparison.Ordinal)) { all = false; detail += " patch_sha 不符"; }
                        string palt = QyJson.OptStr(c, "patch_alt");
                        if (palt != null && !string.Equals(pi.Asset.UrlAlt, palt, StringComparison.Ordinal)) { all = false; detail += " patch_alt 不符"; }
                    }
                }
                string pmiss = QyJson.OptStr(c, "patch_missing");
                if (pmiss != null && QyManifest.FindPatch(info, pmiss) != null) { all = false; detail += " 不应匹配 from=" + pmiss; }
                Case(id, all, all ? "版本 " + info.Version + " · zipSize=" + info.Zip.Size + " · patches=" + info.Patches.Count : detail);
            }
        }

        private static void RunEnvelope(Dictionary<string, object> root)
        {
            List<object> cases = QyJson.OptArr(root, "envelope_cases");
            for (int i = 0; i < cases.Count; i++)
            {
                Dictionary<string, object> c = (Dictionary<string, object>)cases[i];
                string id = QyJson.GetStr(c, "id");
                string input = QyJson.GetStr(c, "input");
                string expect = QyJson.GetStr(c, "expect");
                string mtext;
                string derr;
                if (!QyManifest.DecodeGiteeEnvelope(input, out mtext, out derr))
                {
                    bool pass = expect == "error" && Contains(derr, QyJson.OptStr(c, "contains"));
                    Case(id, pass, pass ? "信封拒绝: " + derr : "信封解码失败: " + derr);
                    continue;
                }
                object val;
                string perr;
                // WIN-04：初始化（短路 && 之后编译器无法证明 TryValidate 一定给 info 赋过值，CS0165）
                QyManifestInfo info = null;
                string verr;
                bool ok = QyJson.TryParse(mtext, out val, out perr) && QyManifest.TryValidate(val, out info, out verr);
                if (expect == "error") { Case(id, false, "期望信封错误但成功"); continue; }
                string want = QyJson.OptStr(c, "version");
                bool pass2 = ok && (want == null || string.Equals(info.Version, want, StringComparison.Ordinal));
                Case(id, pass2, pass2 ? "信封解码 → 有效清单 v" + info.Version : "解码/校验失败");
            }
        }
        private static void RunPolicyChecks()
        {
            Case("P01", QyUpdatePolicy.IsIncompletePhase("apply"), "apply 视为未完成阶段");
            Case("P02", QyUpdatePolicy.IsIncompletePhase("download") && QyUpdatePolicy.IsIncompletePhase("stop") && QyUpdatePolicy.IsIncompletePhase("rollback"), "download/stop/rollback 视为未完成阶段");
            Case("P03", !QyUpdatePolicy.IsIncompletePhase("done") && !QyUpdatePolicy.IsIncompletePhase("failed") && !QyUpdatePolicy.IsIncompletePhase("interrupted") && !QyUpdatePolicy.IsIncompletePhase("restart") && !QyUpdatePolicy.IsIncompletePhase(""), "终止阶段不视为未完成");
            object v;
            string e;
            bool ok = QyJson.TryParse("{\"ok\":true,\"token\":\"abc123\",\"owner\":\"launcher\",\"pid\":42}", out v, out e);
            Dictionary<string, object> d = v as Dictionary<string, object>;
            Case("P04", ok && d != null && QyJson.GetBool(d, "ok") && QyJson.GetStr(d, "token") == "abc123", "更新锁成功响应解析");
            bool ok2 = QyJson.TryParse("{\"ok\":false,\"error\":\"还有下载 / 转码任务在进行，等它完成后再更新\",\"active\":2}", out v, out e);
            Dictionary<string, object> d2 = v as Dictionary<string, object>;
            bool threw = false;
            try { QyJson.GetStr(d2, "token"); }
            catch (QyJsonException) { threw = true; }
            Case("P05", ok2 && d2 != null && !QyJson.GetBool(d2, "ok") && threw, "更新锁失败响应没有 token（按失败处理）");
            bool ok3 = QyJson.TryParse("{\"phase\":\"interrupted\",\"message\":\"上次更新未完成\"}", out v, out e);
            Dictionary<string, object> d3 = v as Dictionary<string, object>;
            Case("P06", ok3 && d3 != null && QyJson.GetStr(d3, "phase") == "interrupted", "恢复状态文件 phase 解析");
        }

        private static void RunFileOpsChecks()
        {
            string root = Path.Combine(Path.GetTempPath(), "qy_11b_" + Guid.NewGuid().ToString("N").Substring(0, 8));
            try
            {
                string baseDir = Path.Combine(root, "base");
                string srcDir = Path.Combine(root, "src");
                Directory.CreateDirectory(Path.Combine(baseDir, "runtime"));
                Directory.CreateDirectory(Path.Combine(baseDir, "static"));
                Directory.CreateDirectory(Path.Combine(baseDir, "vendor-media-parser", "data"));
                Directory.CreateDirectory(Path.Combine(srcDir, "runtime"));
                Directory.CreateDirectory(Path.Combine(srcDir, "static"));
                Directory.CreateDirectory(Path.Combine(srcDir, "vendor-media-parser", "data"));
                File.WriteAllText(Path.Combine(baseDir, "qingying_web.py"), "old");
                File.WriteAllText(Path.Combine(baseDir, "runtime", "runtime.txt"), "oldrt");
                File.WriteAllText(Path.Combine(baseDir, "vendor-media-parser", "data", "keep.txt"), "userdata");
                File.WriteAllText(Path.Combine(srcDir, "qingying_web.py"), "new");
                File.WriteAllText(Path.Combine(srcDir, "runtime", "runtime.txt"), "newrt");
                File.WriteAllText(Path.Combine(srcDir, "static", "new.js"), "newfile");
                File.WriteAllText(Path.Combine(srcDir, "vendor-media-parser", "data", "keep.txt"), "OVERWRITE");
                bool ok = PatchApplier.ApplyFull(baseDir, srcDir, null, true);
                Case("F01", ok && File.ReadAllText(Path.Combine(baseDir, "qingying_web.py")) == "new", "ApplyFull 成功覆盖程序文件");
                Case("F02", File.ReadAllText(Path.Combine(baseDir, "runtime", "runtime.txt")) == "newrt", "新 runtime 已就位");
                Case("F03", File.Exists(Path.Combine(baseDir, "update", "backup", "runtime", "runtime.txt")), "旧 runtime 已移动进备份");
                Case("F04", File.ReadAllText(Path.Combine(baseDir, "vendor-media-parser", "data", "keep.txt")) == "userdata", "用户数据未被覆盖");
                Case("F05", File.Exists(Path.Combine(baseDir, "static", "new.js")), "新增文件已安装");
                bool rb = PatchApplier.Restore(baseDir, Path.Combine(baseDir, "update", "backup"), null);
                Case("F06", rb, "Restore 返回 true");
                Case("F07", File.ReadAllText(Path.Combine(baseDir, "qingying_web.py")) == "old", "旧文件已恢复");
                Case("F08", File.ReadAllText(Path.Combine(baseDir, "runtime", "runtime.txt")) == "oldrt", "旧 runtime 已恢复");
                Case("F09", !File.Exists(Path.Combine(baseDir, "static", "new.js")), "回滚清理新增文件");
                Case("F10", File.ReadAllText(Path.Combine(baseDir, "vendor-media-parser", "data", "keep.txt")) == "userdata", "回滚后用户数据保持");
                Case("F11", !PatchApplier.Restore(baseDir, Path.Combine(root, "nope"), null), "无备份目录时 Restore 返回 false");
            }
            catch (Exception ex) { Case("F00", false, "文件操作测试异常: " + ex.Message); }
            finally { try { if (Directory.Exists(root)) Directory.Delete(root, true); } catch (Exception) { } }
        }
    }
}
