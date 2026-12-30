// WIN-04 · v1.30 RC 受控修复专项测试（URL 路径校验 / ZIP 全条目预检 / state.json 原子写入与崩溃恢复）
//
// 运行环境：Windows + .NET Framework 4.x 自带 csc.exe（与 launcher\build.ps1 相同工具链）。
// 编译（仓库根目录）：
//   csc.exe /nologo /target:exe /codepage:65001 /out:%TEMP%\QyWin04Tests.exe /main:QYingLocal.QyWin04Tests ^
//     /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll ^
//     launcher\QYingLocal.cs scripts\tests\QyWin04Tests.cs
// 运行：
//   %TEMP%\QyWin04Tests.exe launcher\QYingLocal.cs      （第二个参数用于"两条解压流程都先调用预检"的静态核对，可省略）
// 退出码：0 全通过 / 1 有失败。全部测试数据写在 %TEMP% 下的独立目录，不触碰用户目录与仓库。

using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;

namespace QYingLocal
{
    public class QyWin04Tests
    {
        private static int _total = 0, _pass = 0, _fail = 0;

        private static void Case(string id, bool ok, string detail)
        {
            _total++;
            if (ok) _pass++; else _fail++;
            Console.WriteLine((ok ? "PASS " : "FAIL ") + id + "  " + detail);
        }

        private static string Root(string tag)
        {
            string r = Path.Combine(Path.GetTempPath(), "qy_win04_t_" + tag + "_" + Guid.NewGuid().ToString("N").Substring(0, 6));
            Directory.CreateDirectory(r);
            return r;
        }

        private static void W(string path, string text)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path, text, new UTF8Encoding(false));
        }

        private static bool UrlOk(string url, QyUrlKind kind, out string err)
        {
            Uri u;
            return QyUrl.Validate(url, kind, out u, out err);
        }

        private static string MakeZip(string dir, string name, string[] entries)
        {
            string p = Path.Combine(dir, name);
            using (FileStream fs = new FileStream(p, FileMode.Create))
            using (ZipArchive za = new ZipArchive(fs, ZipArchiveMode.Create))
            {
                for (int i = 0; i < entries.Length; i++)
                {
                    ZipArchiveEntry e = za.CreateEntry(entries[i]);
                    if (entries[i].EndsWith("/", StringComparison.Ordinal)) continue;   // 目录条目：不写内容
                    using (Stream s = e.Open())
                    {
                        byte[] b = Encoding.UTF8.GetBytes("content-" + i + "-" + entries[i]);
                        s.Write(b, 0, b.Length);
                    }
                }
            }
            return p;
        }

        private static int CountFiles(string dir)
        {
            if (!Directory.Exists(dir)) return 0;
            return Directory.GetFiles(dir, "*", SearchOption.AllDirectories).Length;
        }

        private static string ReadState(string upd)
        {
            string p = Path.Combine(upd, "state.json");
            if (!File.Exists(p)) return "";
            return File.ReadAllText(p, Encoding.UTF8);
        }

        private static bool StatePhase(string upd, string phase)
        {
            string s = ReadState(upd);
            if (s.Length == 0) return false;
            object v; string e;
            if (!QyJson.TryParse(s, out v, out e)) return false;
            Dictionary<string, object> d = v as Dictionary<string, object>;
            return d != null && QyJson.OptStr(d, "phase") == phase;
        }

        // TrayContext 私有静态方法（反射调用，执行的是启动器真实代码）
        private static MethodInfo _check;
        private static MethodInfo _wrec;
        private static MethodInfo _watom;

        private static void Bind()
        {
            BindingFlags bf = BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public;
            _check = typeof(TrayContext).GetMethod("CheckIncompleteUpdate", bf, null, new Type[] { typeof(string) }, null);
            _wrec = typeof(TrayContext).GetMethod("WriteRecoveryStateFile", bf, null, new Type[] { typeof(string), typeof(string), typeof(string) }, null);
            _watom = typeof(TrayContext).GetMethod("WriteStateFileAtomic", bf, null, new Type[] { typeof(string), typeof(string), typeof(string).MakeByRefType() }, null);
        }

        private static string Check(string baseDir)
        {
            return (string)_check.Invoke(null, new object[] { baseDir });
        }

        private static bool WriteAtomic(string upd, string json, out string err)
        {
            object[] args = new object[] { upd, json, null };
            bool ok = (bool)_watom.Invoke(null, args);
            err = (string)args[2];
            return ok;
        }

        public static int Main(string[] args)
        {
            Bind();
            Console.WriteLine("methods: check=" + (_check != null) + " writeRec=" + (_wrec != null) + " atomicWrite=" + (_watom != null));
            TmpBasics();
            UrlTests();
            ZipTests(args.Length > 0 ? args[0] : null);
            StateTests();
            Console.WriteLine("SUMMARY cases=" + _total + " pass=" + _pass + " fail=" + _fail);
            return _fail == 0 ? 0 : 1;
        }

        private static void TmpBasics()
        {
            Case("T01", QyZip.PrecheckEntryName("qingying_web.py", Path.Combine(Path.GetTempPath(), "qy_root")) == "", "合法文件名通过");
        }

        // ---------------- URL 路径校验（U21/M30 回归 + 边界） ----------------
        private static void UrlTests()
        {
            string e;
            Case("UW01", !UrlOk("https://github.com/../secret/a.zip", QyUrlKind.Asset, out e) && e.IndexOf("上级目录") >= 0, "U21 原型：/../ → 拒绝（" + e + "）");
            Case("UW02", !UrlOk("https://github.com/a/../../secret.zip", QyUrlKind.Asset, out e), "嵌套 ../.. → 拒绝（" + e + "）");
            Case("UW03", !UrlOk("https://github.com/./a.zip", QyUrlKind.Asset, out e), "当前目录段 . → 拒绝（" + e + "）");
            Case("UW04", !UrlOk("https://github.com/a/../b.zip", QyUrlKind.Asset, out e), "中间 .. 段 → 拒绝（" + e + "）");
            Case("UW05", !UrlOk("https://github.com/%2e%2e/secret/a.zip", QyUrlKind.Asset, out e), "编码 %2e%2e → 拒绝（" + e + "）");
            Case("UW06", !UrlOk("https://github.com/a/%2E%2E/b.zip", QyUrlKind.Asset, out e), "大写 %2E%2E → 拒绝（" + e + "）");
            Case("UW07", !UrlOk("https://github.com/a%2f..%2fb.zip", QyUrlKind.Asset, out e), "编码分隔符 %2f → 拒绝（" + e + "）");
            Case("UW08", !UrlOk("https://github.com/a%5c..%5cb.zip", QyUrlKind.Asset, out e), "编码反斜杠 %5c → 拒绝（" + e + "）");
            Case("UW09", !UrlOk("https://github.com/a\\b.zip", QyUrlKind.Asset, out e), "原始反斜杠 → 拒绝（" + e + "）");
            Case("UW10", UrlOk("https://github.com/RintoTan/QYing-Local/releases/download/v1.27/QYing-Local-v1.27-windows-portable.zip", QyUrlKind.Asset, out e), "合法 GitHub Release 资产 → 通过");
            Case("UW11", UrlOk("https://github.com/RintoTan/QYing-Local/releases/latest/download/QYing-Local-v1.27-windows-portable.zip", QyUrlKind.Asset, out e), "合法 latest/download → 通过");
            Case("UW12", UrlOk("https://gitee.com/rinto-tan/qying-local/releases/download/v1.27/x.zip", QyUrlKind.Asset, out e), "合法 Gitee 附件 → 通过");
            Case("UW13", UrlOk("https://github.com/a/b.zip?next=../../x", QyUrlKind.Asset, out e), "query 里出现 ../ 不影响 → 通过");
            Case("UW14", UrlOk("https://github.com/a/b.zip#../frag", QyUrlKind.Asset, out e), "fragment 里出现 ../ 不影响 → 通过");
            Case("UW15", UrlOk("https://github.com/a/v1.30..rc1.zip", QyUrlKind.Asset, out e), "文件名里的连续点 → 通过");
            Case("UW16", UrlOk("https://github.com/a/...zip", QyUrlKind.Asset, out e), "文件名三个点 → 通过");
            Case("UW17", !UrlOk("https://evil.example/a.zip", QyUrlKind.Asset, out e), "非白名单主机 → 拒绝（" + e + "）");
            Case("UW18", !UrlOk("http://github.com/a.zip", QyUrlKind.Asset, out e), "非 https → 拒绝（" + e + "）");
            Case("UW19", UrlOk("https://raw.githubusercontent.com/RintoTan/QYing-Local/main/version.json", QyUrlKind.ManifestSource, out e), "合法 raw 清单地址 → 通过");
            Case("UW20", UrlOk("https://api.github.com/repos/RintoTan/QYing-Local/contents/version.json", QyUrlKind.ManifestSource, out e), "合法 API 清单地址 → 通过");
            Case("UW21", !UrlOk("https://github.com/a/%2e%2e", QyUrlKind.Asset, out e), "结尾编码 .. → 拒绝（" + e + "）");
            Case("UW22", !UrlOk("https://github.com/a/..", QyUrlKind.Asset, out e), "结尾原始 .. → 拒绝（" + e + "）");
            Uri u0;
            Case("UW23", QyUrl.Validate("https://github.com/a/./b.zip", QyUrlKind.Asset, out u0, out e) == false, "路径中含 . 段 → 拒绝");
        }

        // ---------------- ZIP 全条目预检 ----------------
        private static void ZipTests(string srcPath)
        {
            string baseDir = Root("zip");
            string e;
            string destA = Path.Combine(baseDir, "destA");
            string za = MakeZip(baseDir, "legal.zip", new string[] { "qingying_web.py", "static/index.html", "static/assets/app.js", "static/assets/sub/" });
            bool okA = QyZip.Precheck(za, destA, out e);
            Case("Z01", okA, "合法 ZIP（含嵌套目录/目录条目）预检通过（" + e + "）");
            if (okA)
            {
                try
                {
                    Directory.CreateDirectory(destA);
                    ZipFile.ExtractToDirectory(za, destA);
                    Case("Z02", File.Exists(Path.Combine(destA, "static", "assets", "app.js")) && File.Exists(Path.Combine(destA, "qingying_web.py")), "合法 ZIP 解压后文件齐全");
                }
                catch (Exception ex2) { Case("Z02", false, "解压异常: " + ex2.GetType().Name + " " + ex2.Message); }
            }
            else Case("Z02", false, "合法 ZIP 未通过预检");

            string destB = Path.Combine(baseDir, "destB");
            string zb = MakeZip(baseDir, "evil_first.zip", new string[] { "../evil.txt", "ok.txt" });
            Case("Z03", !QyZip.Precheck(zb, destB, out e) && CountFiles(destB) == 0 && !Directory.Exists(destB), "恶意条目在第一项：预检拒绝且目标目录零写入（" + e + "）");

            string destC = Path.Combine(baseDir, "destC");
            string zc = MakeZip(baseDir, "evil_last.zip", new string[] { "ok.txt", "sub/a.txt", "..\\evil.txt" });
            Case("Z04", !QyZip.Precheck(zc, destC, out e) && CountFiles(destC) == 0 && !Directory.Exists(destC), "恶意条目在最后一项：预检拒绝（合法条目也未被写入）（" + e + "）");

            string destD = Path.Combine(baseDir, "destD");
            string zd = MakeZip(baseDir, "evil_mixed.zip", new string[] { "a.txt", "..\\../evil2.txt" });
            Case("Z05", !QyZip.Precheck(zd, destD, out e) && CountFiles(destD) == 0, "混合分隔符 ..\\../ → 拒绝（" + e + "）");

            string destE = Path.Combine(baseDir, "destE");
            string ze1 = MakeZip(baseDir, "abs_drive.zip", new string[] { "C:\\evil.txt" });
            Case("Z06", !QyZip.Precheck(ze1, destE, out e), "盘符绝对路径 C:\\ → 拒绝（" + e + "）");
            string ze2 = MakeZip(baseDir, "drive_rel.zip", new string[] { "C:evil.txt" });
            Case("Z07", !QyZip.Precheck(ze2, destE, out e), "盘符相对 C:evil.txt → 拒绝（" + e + "）");
            string ze3 = MakeZip(baseDir, "abs_root.zip", new string[] { "/evil.txt" });
            Case("Z08", !QyZip.Precheck(ze3, destE, out e), "绝对路径 /evil.txt → 拒绝（" + e + "）");
            string ze4 = MakeZip(baseDir, "abs_bs.zip", new string[] { "\\evil.txt" });
            Case("Z09", !QyZip.Precheck(ze4, destE, out e), "反斜杠开头 \\evil.txt → 拒绝（" + e + "）");
            string ze5 = MakeZip(baseDir, "unc.zip", new string[] { "\\\\server\\share\\evil.txt" });
            Case("Z10", !QyZip.Precheck(ze5, destE, out e), "UNC 路径 \\\\server\\share → 拒绝（" + e + "）");
            Case("Z11", CountFiles(destE) == 0 && !Directory.Exists(destE), "以上 5 个恶意包均未创建目标目录");

            string destF = Path.Combine(baseDir, "destF");
            string zf = MakeZip(baseDir, "nested_ok.zip", new string[] { "runtime/python/python.exe", "runtime/runtime_version.txt", "Sub/Dir/File.TXT" });
            Case("Z12", QyZip.Precheck(zf, destF, out e), "合法多级嵌套 + 大小写混合 → 通过");

            string destG = Path.Combine(baseDir, "destG");
            Case("Z13", QyZip.PrecheckEntryName("destG_evil/x.txt", destG).Length == 0, "含相似前缀的普通相对路径 → 仍按相对路径接受（不误判越界）");
            Case("Z14", QyZip.PrecheckEntryName("..\\destG_evil\\x.txt", destG).Length > 0, "相对 .. 指向兄弟目录 → 拒绝");
            Case("Z15", QyZip.PrecheckEntryName("a/../../destG_evil/x.txt", destG).Length > 0, "多级 .. 指向兄弟目录 → 拒绝");
            Case("Z16", QyZip.PrecheckEntryName("a/./b.txt", destG).Length > 0, "路径中 . 段 → 拒绝");
            Case("Z17", QyZip.PrecheckEntryName("...txt", destG).Length == 0, "三个点开头的正常文件名 → 通过");

            string bad = Path.Combine(baseDir, "not_a_zip.zip");
            File.WriteAllText(bad, "this is not a zip");
            Case("Z18", !QyZip.Precheck(bad, Path.Combine(baseDir, "destH"), out e) && e.IndexOf("无法读取") >= 0, "损坏/非 ZIP 文件 → 预检拒绝（" + e + "）");

            string empty = Path.Combine(baseDir, "empty.zip");
            using (FileStream fs = new FileStream(empty, FileMode.Create)) { using (ZipArchive za0 = new ZipArchive(fs, ZipArchiveMode.Create)) { } }
            Case("Z19", !QyZip.Precheck(empty, Path.Combine(baseDir, "destI"), out e), "空 ZIP → 预检拒绝（" + e + "）");

            if (srcPath != null && File.Exists(srcPath))
            {
                string src = File.ReadAllText(srcPath, Encoding.UTF8);
                int cntP = Cnt(src, "QyZip.Precheck(");
                int cntE = Cnt(src, "ZipFile.ExtractToDirectory(");
                Case("Z20", cntP >= 2 && cntE == 2, "源码静态核对：QyZip.Precheck 调用 " + cntP + " 处，ExtractToDirectory 调用 " + cntE + " 处（两条流程各 1 次预检 + 1 次解压）");
                int iPatch = src.IndexOf("补丁包预检未通过", StringComparison.Ordinal);
                int iFull = src.IndexOf("完整包预检未通过", StringComparison.Ordinal);
                int iExt1 = src.IndexOf("ZipFile.ExtractToDirectory(zip, stage)", StringComparison.Ordinal);
                int iExt2 = src.IndexOf("ZipFile.ExtractToDirectory(zfile, zdir)", StringComparison.Ordinal);
                Case("Z21", iPatch > 0 && iFull > 0 && iExt1 > iPatch && iExt2 > iFull, "源码静态核对：两处预检代码都位于对应 ExtractToDirectory 之前");
            }
        }

        private static int Cnt(string s, string sub)
        {
            int n = 0, i = 0;
            while (true)
            {
                int p = s.IndexOf(sub, i, StringComparison.Ordinal);
                if (p < 0) break;
                n++; i = p + sub.Length;
            }
            return n;
        }

        // ---------------- state.json 原子写入与崩溃恢复 ----------------
        private static void StateTests()
        {
            // S01/S02 原子写入：新建 / 覆盖
            string d1 = Root("s01"); string upd1 = Path.Combine(d1, "update"); string err;
            bool w1 = WriteAtomic(upd1, "{\"phase\":\"apply\",\"percent\":1}", out err);
            Case("S01", w1 && StatePhase(upd1, "apply") && !File.Exists(Path.Combine(upd1, "state.json.tmp")), "原子写入（新建）：成功、无 tmp 残留");
            bool w2 = WriteAtomic(upd1, "{\"phase\":\"done\",\"percent\":100}", out err);
            Case("S02", w2 && StatePhase(upd1, "done") && !File.Exists(Path.Combine(upd1, "state.json.tmp")), "原子写入（覆盖已有）：File.Replace 成功、内容更新、无 tmp 残留");

            // S03 目标被独占打开：旧状态保持、返回 false、tmp 残留可诊断
            string d3 = Root("s03"); string upd3 = Path.Combine(d3, "update");
            Directory.CreateDirectory(upd3);
            W(Path.Combine(upd3, "state.json"), "{\"phase\":\"apply\"}");
            bool w3;
            using (FileStream fs = new FileStream(Path.Combine(upd3, "state.json"), FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                w3 = WriteAtomic(upd3, "{\"phase\":\"done\"}", out err);
                Case("S03", !w3 && err.Length > 0 && StatePhase(upd3, "apply") && File.Exists(Path.Combine(upd3, "state.json.tmp")), "目标被独占：替换失败且旧状态未被破坏（" + err.Substring(0, Math.Min(40, err.Length)) + "）");
            }

            // S04 == WIN-03 A1：apply 中断 + runtime 缺失 + 备份存在
            string b1 = Root("s04");
            W(Path.Combine(b1, "update", "backup", "runtime", "rt.txt"), "old-rt");
            W(Path.Combine(b1, "update", "state.json"), "{\"phase\":\"apply\",\"percent\":100,\"message\":\"x\"}");
            string r1 = Check(b1);
            Case("S04", r1.Length > 0 && File.Exists(Path.Combine(b1, "runtime", "rt.txt")) && StatePhase(Path.Combine(b1, "update"), "interrupted") && !File.Exists(Path.Combine(b1, "update", "state.json.tmp")), "A1 复测：apply 中断 → runtime 恢复 + 写 interrupted（" + r1.Substring(0, Math.Min(36, r1.Length)) + "）");
            string r1b = Check(b1);
            Case("S05", r1b.Length == 0 && File.Exists(Path.Combine(b1, "runtime", "rt.txt")), "恢复后再次启动不重复回滚（第二次返回空、runtime 仍在）");

            // S06 == A2：phase=done → 清理 staged 与 full，保留 backup，返回空
            string b2 = Root("s06");
            W(Path.Combine(b2, "update", "state.json"), "{\"phase\":\"done\"}");
            W(Path.Combine(b2, "runtime", "rt.txt"), "cur");   // done 状态对应的正常现场：runtime 存在
            W(Path.Combine(b2, "update", "QYingLocal.new.exe"), "x");
            W(Path.Combine(b2, "update", "full", "qingying_web.py"), "x");
            W(Path.Combine(b2, "update", "backup", "runtime", "rt.txt"), "x");
            string r2 = Check(b2);
            Case("S06", r2.Length == 0 && !File.Exists(Path.Combine(b2, "update", "QYingLocal.new.exe")) && !Directory.Exists(Path.Combine(b2, "update", "full")) && Directory.Exists(Path.Combine(b2, "update", "backup")), "A2 复测：done → 不恢复、清理 staged/full、保留 backup");

            // S07 == A3：state.json 损坏 + 备份存在 + runtime 缺失
            string b3 = Root("s07");
            W(Path.Combine(b3, "update", "state.json"), "{not json");
            W(Path.Combine(b3, "update", "backup", "runtime", "rt.txt"), "x");
            W(Path.Combine(b3, "update", "QYingLocal.new.exe"), "x");
            string r3 = Check(b3);
            Case("S07", r3.Length > 0 && r3.IndexOf("损坏") >= 0 && File.Exists(Path.Combine(b3, "runtime", "rt.txt")) && StatePhase(Path.Combine(b3, "update"), "interrupted") && File.Exists(Path.Combine(b3, "update", "QYingLocal.new.exe")), "A3 复测：损坏状态 → 识别为未完成、恢复 runtime、staged 保留（" + r3.Substring(0, Math.Min(40, r3.Length)) + "）");

            // S08 == A4：只有 state.json.tmp（崩溃在 Delete→Move 之间）
            string b4 = Root("s08");
            W(Path.Combine(b4, "update", "state.json.tmp"), "{\"phase\":\"apply\"}");
            W(Path.Combine(b4, "update", "backup", "runtime", "rt.txt"), "x");
            string r4 = Check(b4);
            Case("S08", r4.Length > 0 && r4.IndexOf("state.json.tmp") >= 0 && File.Exists(Path.Combine(b4, "runtime", "rt.txt")) && StatePhase(Path.Combine(b4, "update"), "interrupted"), "A4 复测：只有 tmp → 识别为未完成、恢复 runtime（" + r4.Substring(0, Math.Min(40, r4.Length)) + "）");

            // S09 状态缺失、无 tmp、无 staged、runtime 缺失但备份在
            string b5 = Root("s09");
            W(Path.Combine(b5, "update", "backup", "runtime", "rt.txt"), "x");
            string r5 = Check(b5);
            Case("S09", r5.Length > 0 && File.Exists(Path.Combine(b5, "runtime", "rt.txt")), "状态缺失 + runtime 缺失 + 备份在 → 按现场证据恢复（" + r5.Substring(0, Math.Min(40, r5.Length)) + "）");

            // S10 状态缺失、无任何更新痕迹 → 不是未完成；清理 stale full
            string b6 = Root("s10");
            W(Path.Combine(b6, "update", "full", "a.txt"), "x");
            string r6 = Check(b6);
            Case("S10", r6.Length == 0 && !Directory.Exists(Path.Combine(b6, "update", "full")), "无任何未完成痕迹 → 返回空并按原逻辑清理 update\\full");

            // S11 phase=done 但 runtime 缺失 + 备份在（状态与现场矛盾）
            string b7 = Root("s11");
            W(Path.Combine(b7, "update", "state.json"), "{\"phase\":\"done\"}");
            W(Path.Combine(b7, "update", "backup", "runtime", "rt.txt"), "x");
            string r7 = Check(b7);
            Case("S11", r7.Length > 0 && File.Exists(Path.Combine(b7, "runtime", "rt.txt")) && StatePhase(Path.Combine(b7, "update"), "interrupted"), "状态 done 但 runtime 缺失而备份在 → 仍恢复（" + r7.Substring(0, Math.Min(44, r7.Length)) + "）");

            // S12 A6：显式写 interrupted 状态（原子、无 tmp 残留）
            string b8 = Root("s12"); string upd8 = Path.Combine(b8, "update"); Directory.CreateDirectory(upd8);
            _wrec.Invoke(null, new object[] { upd8, "interrupted", "hello \"q\"" });
            Case("S12", StatePhase(upd8, "interrupted") && !File.Exists(Path.Combine(upd8, "state.json.tmp")) && ReadState(upd8).IndexOf("hello \\\"q\\\"", StringComparison.Ordinal) >= 0, "WriteRecoveryStateFile：原子写入、转义正确、无 tmp");

            // S13 apply 且 backup 与 runtime 均存在 → 不移动 runtime，提示保留 backup
            string b9 = Root("s13");
            W(Path.Combine(b9, "update", "state.json"), "{\"phase\":\"apply\"}");
            W(Path.Combine(b9, "update", "backup", "runtime", "rt.txt"), "old");
            W(Path.Combine(b9, "runtime", "rt.txt"), "cur");
            string r9 = Check(b9);
            Case("S13", r9.Length > 0 && File.ReadAllText(Path.Combine(b9, "runtime", "rt.txt")) == "cur" && Directory.Exists(Path.Combine(b9, "update", "backup", "runtime")) && r9.IndexOf("backup") >= 0, "backup 与 runtime 均存在：不覆盖 runtime，保留 backup 并提示");

            // S14 state.json 为 done 但残留 tmp 写着 apply → 按未完成处理
            string b10 = Root("s14");
            W(Path.Combine(b10, "update", "state.json"), "{\"phase\":\"done\"}");
            W(Path.Combine(b10, "update", "state.json.tmp"), "{\"phase\":\"apply\"}");
            string r10 = Check(b10);
            Case("S14", r10.Length > 0 && r10.IndexOf("state.json.tmp") >= 0 && StatePhase(Path.Combine(b10, "update"), "interrupted"), "done + 残留 tmp(apply) → 按未完成处理（" + r10.Substring(0, Math.Min(44, r10.Length)) + "）");

            // S15 终止态 interrupted + runtime 存在 + 无备份 → 返回空、tmp 清理
            string b11 = Root("s15");
            W(Path.Combine(b11, "update", "state.json"), "{\"phase\":\"interrupted\"}");
            W(Path.Combine(b11, "update", "state.json.tmp"), "{\"phase\":\"done\"}");
            W(Path.Combine(b11, "runtime", "rt.txt"), "cur");
            string r11 = Check(b11);
            Case("S15", r11.Length == 0 && !File.Exists(Path.Combine(b11, "update", "state.json.tmp")), "终止态：返回空并清掉无害残留 tmp");
        }
    }
}
