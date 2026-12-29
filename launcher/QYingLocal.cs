// QYingLocal.exe · 清影本地启动器（托盘守护）
// 定位：零依赖便携启动器 —— 双击拉起清影（8051 解析 + 8070 页面），打开浏览器；
//       无黑窗，常驻托盘，可打开 / 重启 / 停止并退出 / 查看日志。
// 编译：launcher\build.ps1（.NET Framework 4.8 自带 csc.exe，C# 5 语法）
// 用法：QYingLocal.exe [--no-browser] [--open] [--stop] [--apply-patch <stage目录>]
//   --no-browser  启动但不自动打开浏览器
//   --open        通知已运行的实例打开页面（再次双击默认行为）
//   --stop        通知已运行的实例停止清影并退出（它会自己关掉服务）
//   --apply-patch 停掉服务后应用 update\stage 里的补丁并重新拉起（无托盘模式，供升级脚本兜底）

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using Microsoft.Win32;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("QYing Local")]
[assembly: System.Reflection.AssemblyProduct("QYing Local")]
[assembly: System.Reflection.AssemblyDescription("QYing Local 启动器")]
[assembly: System.Reflection.AssemblyCompany("QYing Local")]
[assembly: System.Reflection.AssemblyFileVersion("1.14.0.0")]
[assembly: System.Reflection.AssemblyInformationalVersion("1.14")]

namespace QYingLocal
{
    internal static class Program
    {
        private const string AppTitle = "清影启动器";
        private const string MutexName = "Local\\QYingLocal_SingleInstance";
        private const string OpenEventName = "Local\\QYingLocal_Open";
        private const string StopEventName = "Local\\QYingLocal_Stop";
        private const string UpdateEventName = "Local\\QYingLocal_Update";
        private const string Url = "http://127.0.0.1:8070";

        [STAThread]
        private static int Main(string[] args)
        {
            Dpi.Enable();
            // v1.6：命令行入口 —— 停掉服务后在无托盘状态下应用补丁并重新拉起
            string applyArg = ArgValue(args, "--apply-patch");
            if (applyArg != null)
            {
                string bd0 = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
                RuntimeInfo rtx = RuntimeInfo.Detect(bd0);
                if (rtx == null) return 2;
                LauncherLog.Init(bd0);
                LauncherLog.Write("命令行更新：应用 " + applyArg);
                ServiceControl.StopAll(rtx);
                bool okA = PatchApplier.Apply(bd0, applyArg, null, false);
                if (okA)
                {
                    try
                    {
                        ProcessStartInfo psiA = new ProcessStartInfo(Path.Combine(bd0, "QYingLocal.exe"), "--no-browser");
                        psiA.WorkingDirectory = bd0;
                        Process.Start(psiA);
                    }
                    catch (Exception ex) { LauncherLog.Write("更新后拉起启动器失败: " + ex.Message); }
                }
                return okA ? 0 : 1;
            }
            bool noBrowser = HasArg(args, "--no-browser");
            bool stopOnly = HasArg(args, "--stop");

            bool createdNew;
            using (Mutex mutex = new Mutex(true, MutexName, out createdNew))
            {
                if (!createdNew)
                {
                    // 已有实例：默认叫它打开页面；--stop 叫它停止并退出
                    if (stopOnly) SignalEvent(StopEventName);
                    else SignalEvent(OpenEventName);
                    return 0;
                }

                string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
                RuntimeInfo rt = RuntimeInfo.Detect(baseDir);
                if (rt == null)
                {
                    MessageBox.Show(
                        "没有找到清影的运行环境。\n\n请确认 QYingLocal.exe 放在：\n" +
                        "  · 免安装包根目录（同目录有 runtime\\python\\python.exe 和 qingying_run.py），或\n" +
                        "  · 开发目录 app\\（同目录有 .venv\\Scripts\\python.exe 和 qingying_dev.py）。",
                        AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }

                LauncherLog.Init(baseDir);
                if (stopOnly)
                {
                    ServiceControl.StopAll(rt);
                    return 0;
                }
                LegacyProtocol.Remove();   // v1.12 起弃用 qingying://：顺手清掉旧注册

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
                Application.ThreadException += delegate(object s, ThreadExceptionEventArgs e)
                {
                    LauncherLog.Write("未处理界面异常: " + e.Exception);
                };
                AppDomain.CurrentDomain.UnhandledException += delegate(object s, UnhandledExceptionEventArgs e)
                {
                    LauncherLog.Write("未处理异常: " + e.ExceptionObject);
                };

                using (EventWaitHandle openEvt = new EventWaitHandle(false, EventResetMode.AutoReset, OpenEventName))
                using (EventWaitHandle stopEvt = new EventWaitHandle(false, EventResetMode.AutoReset, StopEventName))
                using (EventWaitHandle updateEvt = new EventWaitHandle(false, EventResetMode.AutoReset, UpdateEventName))
                {
                    TrayContext ctx = new TrayContext(rt, noBrowser, openEvt, stopEvt, updateEvt);
                    Application.Run(ctx);
                }
                GC.KeepAlive(mutex);
            }
            return 0;
        }

        private static string ArgValue(string[] args, string name)
        {
            for (int i = 0; i + 1 < args.Length; i++)
            {
                if (string.Equals(args[i], name, StringComparison.OrdinalIgnoreCase)) return args[i + 1];
            }
            return null;
        }

        private static bool HasArg(string[] args, string name)
        {
            foreach (string a in args)
            {
                if (string.Equals(a, name, StringComparison.OrdinalIgnoreCase)) return true;
            }
            return false;
        }

        private static void SignalEvent(string name)
        {
            try
            {
                using (EventWaitHandle h = EventWaitHandle.OpenExisting(name))
                {
                    h.Set();
                }
            }
            catch (Exception)
            {
                // 对方刚好退出：忽略
            }
        }
    }

    internal sealed class RuntimeInfo
    {
        public string BaseDir;
        public string ModeName;
        public string PythonPath;
        public string ScriptName;

        public static RuntimeInfo Detect(string baseDir)
        {
            string pkgPy = Path.Combine(baseDir, @"runtime\python\python.exe");
            if (File.Exists(pkgPy) && File.Exists(Path.Combine(baseDir, "qingying_run.py")))
            {
                return new RuntimeInfo
                {
                    BaseDir = baseDir, ModeName = "免安装版", PythonPath = pkgPy, ScriptName = "qingying_run.py"
                };
            }
            string devPy = Path.Combine(baseDir, @".venv\Scripts\python.exe");
            if (File.Exists(devPy) && File.Exists(Path.Combine(baseDir, "qingying_dev.py")))
            {
                return new RuntimeInfo
                {
                    BaseDir = baseDir, ModeName = "开发模式（热重载）", PythonPath = devPy, ScriptName = "qingying_dev.py"
                };
            }
            return null;
        }
    }

    internal static class LauncherLog
    {
        private static readonly object Sync = new object();
        private static string _path = "";

        public static void Init(string baseDir)
        {
            _path = Path.Combine(baseDir, "launcher.log");
        }

        public static string PathName
        {
            get { return _path; }
        }

        public static void Write(string msg)
        {
            lock (Sync)
            {
                try
                {
                    if (_path.Length == 0) return;
                    string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  " + msg + "\r\n";
                    using (FileStream fs = new FileStream(_path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite))
                    {
                        byte[] bytes = new UTF8Encoding(false).GetBytes(line);
                        fs.Write(bytes, 0, bytes.Length);
                    }
                }
                catch (Exception)
                {
                    // 写日志失败不打扰用户
                }
            }
        }

        public static string Tail(string path, int lines)
        {
            try
            {
                if (!File.Exists(path)) return "";
                string[] all = File.ReadAllLines(path, Encoding.UTF8);
                int start = Math.Max(0, all.Length - lines);
                StringBuilder sb = new StringBuilder();
                for (int i = start; i < all.Length; i++)
                {
                    sb.AppendLine(all[i]);
                }
                return sb.ToString().Trim();
            }
            catch (Exception)
            {
                return "";
            }
        }
    }

    // v1.12 起不再使用 qingying:// 协议（用户反馈鸡肋）：启动时清掉 v1.11 注册过的 HKCU 项，避免残留
    internal static class LegacyProtocol
    {
        public static void Remove()
        {
            try
            {
                bool exists = false;
                using (RegistryKey k = Registry.CurrentUser.OpenSubKey(@"Software\Classes\qingying"))
                {
                    exists = k != null;
                }
                if (!exists) return;
                Registry.CurrentUser.DeleteSubKeyTree(@"Software\Classes\qingying", false);
                LauncherLog.Write("已移除旧的 qingying:// 协议注册");
            }
            catch (Exception ex)
            {
                LauncherLog.Write("移除 qingying:// 注册失败: " + ex.Message);
            }
        }
    }

    // 开机自启：写 HKCU\Software\Microsoft\Windows\CurrentVersion\Run（免管理员），命令带 --no-browser 只起托盘；默认关闭
    internal static class AutoStart
    {
        private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        private const string ValueName = "QYingLocal";

        public static string Command()
        {
            string exe = Assembly.GetExecutingAssembly().Location;
            return "\"" + exe + "\" --no-browser";
        }

        public static bool IsOn()
        {
            try
            {
                using (RegistryKey k = Registry.CurrentUser.OpenSubKey(RunKey))
                {
                    if (k == null) return false;
                    string v = k.GetValue(ValueName) as string;
                    if (string.IsNullOrEmpty(v)) return false;
                    return v.Trim().Equals(Command(), StringComparison.OrdinalIgnoreCase);
                }
            }
            catch (Exception) { return false; }
        }

        public static bool Set(bool on)
        {
            try
            {
                using (RegistryKey k = Registry.CurrentUser.CreateSubKey(RunKey))
                {
                    if (k == null) return false;
                    if (on) k.SetValue(ValueName, Command());
                    else if (k.GetValue(ValueName) != null) k.DeleteValue(ValueName, false);
                }
                return IsOn() == on;
            }
            catch (Exception) { return false; }
        }
    }

    // 取页面服务报告的版本号（/api/ping 现在带 version / date）
    internal static class WebInfo
    {
        public static string Version()
        {
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(ServiceControl.Program_Url + "/api/ping");
                req.Proxy = null;
                req.Timeout = 1200;
                req.ReadWriteTimeout = 1200;
                req.KeepAlive = false;
                using (HttpWebResponse res = (HttpWebResponse)req.GetResponse())
                using (StreamReader sr = new StreamReader(res.GetResponseStream(), Encoding.UTF8))
                {
                    string body = sr.ReadToEnd();
                    int i = body.IndexOf("\"version\"", StringComparison.Ordinal);
                    if (i < 0) return "";
                    int colon = body.IndexOf(':', i);
                    if (colon < 0) return "";
                    int q1 = body.IndexOf('"', colon + 1);
                    if (q1 < 0) return "";
                    int q2 = body.IndexOf('"', q1 + 1);
                    if (q2 < 0) return "";
                    return body.Substring(q1 + 1, q2 - q1 - 1);
                }
            }
            catch (Exception) { return ""; }
        }
    }

    internal static class ServiceControl
    {
        public static bool PingWeb()
        {
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(Program_Url + "/api/ping");
                req.Proxy = null;
                req.Timeout = 800;
                req.ReadWriteTimeout = 800;
                req.KeepAlive = false;
                using (HttpWebResponse res = (HttpWebResponse)req.GetResponse())
                {
                    if (res.StatusCode != HttpStatusCode.OK) return false;
                    using (StreamReader sr = new StreamReader(res.GetResponseStream(), Encoding.UTF8))
                    {
                        string body = sr.ReadToEnd();
                        return body.IndexOf("true", StringComparison.OrdinalIgnoreCase) >= 0;
                    }
                }
            }
            catch (Exception)
            {
                return false;
            }
        }

        internal static string Program_Url
        {
            get { return "http://127.0.0.1:8070"; }
        }

        public static void KillTree(Process p)
        {
            if (p == null) return;
            try
            {
                if (!p.HasExited)
                {
                    ProcessStartInfo psi = new ProcessStartInfo("taskkill", "/F /T /PID " + p.Id);
                    psi.UseShellExecute = false;
                    psi.CreateNoWindow = true;
                    using (Process tk = Process.Start(psi))
                    {
                        if (tk != null) tk.WaitForExit(8000);
                    }
                }
            }
            catch (Exception ex)
            {
                LauncherLog.Write("taskkill 失败: " + ex.Message);
            }
            try
            {
                if (!p.HasExited) p.WaitForExit(4000);
            }
            catch (Exception) { }
            try
            {
                if (!p.HasExited) p.Kill();
            }
            catch (Exception) { }
        }

        public static void StopAll(RuntimeInfo rt)
        {
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo(rt.PythonPath, "\"qingying_run.py\" --stop");
                psi.WorkingDirectory = rt.BaseDir;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";
                using (Process p = Process.Start(psi))
                {
                    if (p == null) return;
                    if (!p.WaitForExit(9000))
                    {
                        try { p.Kill(); } catch (Exception) { }
                    }
                    LauncherLog.Write("清理脚本结束（exit=" + SafeExitCode(p) + "）");
                }
            }
            catch (Exception ex)
            {
                LauncherLog.Write("停止脚本失败: " + ex.Message);
            }
        }

        private static string SafeExitCode(Process p)
        {
            try { return p.ExitCode.ToString(); } catch (Exception) { return "?"; }
        }
    }

    /// <summary>v1.7：更新进度小窗口（无边框、跟随系统深浅色、自绘进度条）</summary>
    internal sealed class UpdForm : Form
    {
        private readonly bool _dark;
        private readonly QyMenuTheme _t;
        private readonly float _s;
        private readonly Color _accent;
        private string _phase = "check";
        private string _message = "";
        private int _percent = -1;

        public UpdForm()
        {
            _dark = Theme.IsDark();
            _t = QyMenuTheme.For(_dark);
            _s = Math.Max(1f, Math.Min(3f, Dpi.CursorScale()));
            _accent = _dark ? Color.FromArgb(255, 107, 61) : Color.FromArgb(255, 90, 42);
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.CenterScreen;
            ShowInTaskbar = false;
            TopMost = true;
            KeyPreview = true;
            BackColor = _t.Bg;
            int w = (int)Math.Round(400 * _s), h = (int)Math.Round(150 * _s);
            Width = w; Height = h;
            try { Region = new Region(QyMenuRenderer.Rounded(new Rectangle(0, 0, w, h), (int)Math.Round(12 * _s))); } catch (Exception) { }
        }

        public void SetPhase(string phase, int percent, string message)
        {
            if (InvokeRequired)
            {
                try { BeginInvoke(new Action<string, int, string>(SetPhase), phase, percent, message); } catch (Exception) { }
                return;
            }
            _phase = phase ?? ""; _percent = percent; _message = message ?? "";
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            g.Clear(_t.Bg);
            int pad = (int)Math.Round(22 * _s);
            string title = (_phase == "done") ? "清影 · 更新完成" : ((_phase == "failed" || _phase == "rollback") ? "清影 · 更新未完成" : "清影 · 正在更新");
            using (Font ft = new Font("Microsoft YaHei UI", 14.5f * _s, FontStyle.Bold, GraphicsUnit.Pixel))
            using (SolidBrush bt = new SolidBrush(_t.Text))
                g.DrawString(title, ft, bt, pad, pad - (int)(2 * _s));
            using (Font fs = new Font("Microsoft YaHei UI", 12f * _s, FontStyle.Regular, GraphicsUnit.Pixel))
            using (SolidBrush bs = new SolidBrush(_t.SubText))
            using (StringFormat sf = new StringFormat())
            {
                sf.Trimming = StringTrimming.EllipsisCharacter;
                sf.FormatFlags = StringFormatFlags.NoWrap;
                g.DrawString(_message, fs, bs, new RectangleF(pad, pad + (int)(34 * _s), Width - pad * 2, (int)(22 * _s)), sf);
            }
            int barY = pad + (int)(70 * _s);
            int barH = (int)Math.Round(8 * _s);
            Rectangle bar = new Rectangle(pad, barY, Width - pad * 2, barH);
            using (GraphicsPath gp = QyMenuRenderer.Rounded(bar, barH / 2))
            using (SolidBrush bg = new SolidBrush(_t.Hover)) g.FillPath(bg, gp);
            int pct = _percent;
            if (pct < 0) pct = (_phase == "done") ? 100 : 12;
            if (pct > 100) pct = 100;
            if (pct > 0)
            {
                int fw = Math.Max(barH, bar.Width * pct / 100);
                Rectangle fill = new Rectangle(bar.X, bar.Y, fw, bar.Height);
                using (GraphicsPath gp2 = QyMenuRenderer.Rounded(fill, barH / 2))
                using (SolidBrush af = new SolidBrush(_phase == "failed" ? Color.FromArgb(229, 72, 77) : _accent)) g.FillPath(af, gp2);
            }
            using (Font fp = new Font("Microsoft YaHei UI", 11f * _s, FontStyle.Regular, GraphicsUnit.Pixel))
            using (SolidBrush bp = new SolidBrush(_t.SubText))
            {
                string txt = (_percent >= 0 ? (_percent + "%") : "") + "  ·  可以关掉这个窗口，更新会在后台继续";
                g.DrawString(txt, fp, bp, pad, barY + barH + (int)(10 * _s));
            }
        }
    }

    /// <summary>v1.6：应用增量补丁 —— 备份旧文件 → 逐个覆盖 → 失败按备份回滚。只动白名单里的源码/前端/扩展文件。</summary>
    internal static class PatchApplier
    {
        /// <summary>v1.8：Apply 时如果补丁带 QYingLocal.exe，不直接覆盖，先暂存在这里；自检通过后由 TrayContext 做改名让位替换</summary>
        public static string StagedExe = "";

        private static readonly string[] AllowDirs = { "static/", "extension/", "tools/", "vendor-media-parser/" };
        private static readonly string[] AllowFiles = { "qingying_web.py", "qingying_run.py", "使用说明.txt", "start.bat", "stop.bat" };
        private static readonly string[] DenyParts = { "vendor-media-parser/data/", "vendor-media-parser/logs/", "vendor-media-parser/.env", "vendor-media-parser/cookies.txt", "__pycache__/", ".env" };

        private static bool IsAllowed(string rel)
        {
            rel = rel.Replace('\\', '/');
            if (rel.Length == 0 || rel.StartsWith("/")) return false;
            foreach (string seg in rel.Split('/')) { if (seg == ".." || seg == ".") return false; }
            if (string.Equals(rel, "QYingLocal.exe", StringComparison.OrdinalIgnoreCase)) return true;
            bool okFile = false;
            foreach (string f in AllowFiles) { if (string.Equals(rel, f, StringComparison.OrdinalIgnoreCase)) { okFile = true; break; } }
            if (!okFile)
            {
                bool okDir = false;
                foreach (string dir in AllowDirs) { if (rel.StartsWith(dir, StringComparison.OrdinalIgnoreCase)) { okDir = true; break; } }
                if (!okDir) return false;
            }
            string low = rel.ToLowerInvariant();
            foreach (string bad in DenyParts) { if (low.IndexOf(bad, StringComparison.OrdinalIgnoreCase) >= 0) return false; }
            return true;
        }

        private static void TryDelete(string path)
        {
            try { if (File.Exists(path)) File.Delete(path); } catch (Exception) { }
        }

        /// <summary>v1.12：全量更新 —— 用解压好的完整包覆盖程序文件；保留用户数据（data / cookies.txt / .env / logs / update）；
        /// 备份将被覆盖的非 runtime 文件，失败可逐个写回。QYingLocal.exe 同样只暂存，由自检通过后改名让位替换。</summary>
        public static bool ApplyFull(string baseDir, string srcDir, Action<string> log, bool keepBackup)
        {
            if (log == null) log = LauncherLog.Write;
            StagedExe = "";
            string baseFull = Path.GetFullPath(baseDir).TrimEnd('\\') + "\\";
            string srcFull = Path.GetFullPath(srcDir).TrimEnd('\\') + "\\";
            if (!Directory.Exists(srcDir)) { log("完整包目录不存在: " + srcDir); return false; }
            string backupDir = Path.Combine(baseDir, @"update\backup");
            string[] preserved = new string[] { "vendor-media-parser/data/", "vendor-media-parser/logs/", "vendor-media-parser/.env",
                                                "vendor-media-parser/cookies.txt", ".env", "cookies.txt", "update/" };
            List<string> done = new List<string>();
            int copied = 0, backed = 0, skipped = 0;
            try
            {
                if (Directory.Exists(backupDir)) Directory.Delete(backupDir, true);
                Directory.CreateDirectory(backupDir);
                foreach (string f in Directory.GetFiles(srcDir, "*", SearchOption.AllDirectories))
                {
                    string rel = f.Substring(srcFull.Length).Replace('\\', '/');
                    string low = rel.ToLowerInvariant();
                    bool skip = false;
                    foreach (string pat in preserved) { if (low == pat || low.StartsWith(pat)) { skip = true; break; } }
                    if (skip) { skipped++; continue; }
                    string dst = Path.GetFullPath(Path.Combine(baseDir, rel.Replace('/', '\\')));
                    if (!dst.StartsWith(baseFull, StringComparison.OrdinalIgnoreCase)) continue;
                    if (string.Equals(rel, "QYingLocal.exe", StringComparison.OrdinalIgnoreCase))
                    {
                        try
                        {
                            string sx = Path.Combine(baseDir, @"update\QYingLocal.new.exe");
                            File.Copy(f, sx, true);
                            StagedExe = sx;
                        }
                        catch (Exception exs) { log("暂存新启动器失败（将保留旧启动器）: " + exs.Message); }
                        continue;
                    }
                    bool isRuntime = low.StartsWith("runtime/");
                    if (File.Exists(dst) && !isRuntime)
                    {
                        string bak = Path.Combine(backupDir, rel.Replace('/', '\\'));
                        Directory.CreateDirectory(Path.GetDirectoryName(bak));
                        File.Copy(dst, bak, true);
                        backed++;
                    }
                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                    File.Copy(f, dst, true);
                    if (!isRuntime) done.Add(rel.Replace('/', '\\'));
                    copied++;
                }
                log("完整包已应用：覆盖 " + copied + " 个文件（备份 " + backed + " 个，保留用户数据跳过 " + skipped + " 个）");
                if (!keepBackup) { try { Directory.Delete(backupDir, true); } catch (Exception) { } }
                return true;
            }
            catch (Exception ex)
            {
                log("完整包应用失败，开始回滚: " + ex.Message);
                foreach (string rel in done)
                {
                    try
                    {
                        string bak = Path.Combine(backupDir, rel);
                        string dst = Path.Combine(baseDir, rel);
                        if (File.Exists(bak)) File.Copy(bak, dst, true);
                    }
                    catch (Exception ex2) { log("回滚失败: " + rel + " · " + ex2.Message); }
                }
                return false;
            }
        }

        /// <summary>用上一次 Apply 留下的备份目录把文件逐个写回（启动自检失败时回滚）。</summary>
        public static bool Restore(string baseDir, string backupDir, Action<string> log)
        {
            if (log == null) log = LauncherLog.Write;
            try
            {
                if (!Directory.Exists(backupDir)) { log("没有可回滚的备份目录: " + backupDir); return false; }
                string full = Path.GetFullPath(backupDir).TrimEnd('\\') + "\\";
                int n = 0;
                foreach (string f in Directory.GetFiles(backupDir, "*", SearchOption.AllDirectories))
                {
                    string rel = f.Substring(full.Length);
                    string dst = Path.Combine(baseDir, rel);
                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                    File.Copy(f, dst, true);
                    n++;
                }
                log("已回滚 " + n + " 个文件");
                return true;
            }
            catch (Exception ex)
            {
                log("回滚失败: " + ex.Message);
                return false;
            }
        }

        public static bool Apply(string baseDir, string stageDir, Action<string> log, bool keepBackup)
        {
            if (log == null) log = LauncherLog.Write;
            StagedExe = "";
            string baseFull = Path.GetFullPath(baseDir).TrimEnd('\\') + "\\";
            string stageFull = Path.GetFullPath(stageDir).TrimEnd('\\') + "\\";
            if (!Directory.Exists(stageDir)) { log("更新包目录不存在: " + stageDir); return false; }

            List<string> files = new List<string>();
            string pend = Path.Combine(baseDir, @"update\pending.txt");
            if (File.Exists(pend))
            {
                foreach (string line in File.ReadAllLines(pend, Encoding.UTF8))
                {
                    if (line.StartsWith("file="))
                    {
                        string rel = line.Substring(5).Trim();
                        if (rel.Length > 0) files.Add(rel.Replace('/', '\\'));
                    }
                }
            }
            if (files.Count == 0)
            {
                foreach (string f in Directory.GetFiles(stageDir, "*", SearchOption.AllDirectories))
                {
                    string rel = f.Substring(stageFull.Length);
                    if (string.Equals(rel, "patch.json", StringComparison.OrdinalIgnoreCase)) continue;
                    files.Add(rel);
                }
            }
            if (files.Count == 0) { log("更新清单为空"); return false; }

            string backupDir = Path.Combine(baseDir, @"update\backup");
            List<string> done = new List<string>();
            try
            {
                if (Directory.Exists(backupDir)) Directory.Delete(backupDir, true);
                Directory.CreateDirectory(backupDir);
                // 先整体校验路径，避免写了一半才发现越界
                foreach (string rel in files)
                {
                    string src = Path.GetFullPath(Path.Combine(stageDir, rel));
                    string dst = Path.GetFullPath(Path.Combine(baseDir, rel));
                    if (!src.StartsWith(stageFull, StringComparison.OrdinalIgnoreCase) ||
                        !dst.StartsWith(baseFull, StringComparison.OrdinalIgnoreCase))
                        throw new Exception("路径越界: " + rel);
                    if (!IsAllowed(rel)) throw new Exception("补丁包含不允许的路径: " + rel);
                    if (!File.Exists(src)) throw new Exception("补丁缺少文件: " + rel);
                }
                // 1) 备份将被覆盖的旧文件
                foreach (string rel in files)
                {
                    string dst = Path.Combine(baseDir, rel);
                    if (File.Exists(dst))
                    {
                        string bak = Path.Combine(backupDir, rel);
                        Directory.CreateDirectory(Path.GetDirectoryName(bak));
                        File.Copy(dst, bak, true);
                    }
                }
                // 2) 覆盖；v1.8 起：QYingLocal.exe 不直接覆盖，暂存为 update\QYingLocal.new.exe，等自检通过后由启动器改名让位再替换
                int copied = 0, stagedExe = 0;
                foreach (string rel in files)
                {
                    string src = Path.Combine(stageDir, rel);
                    if (string.Equals(rel, "QYingLocal.exe", StringComparison.OrdinalIgnoreCase))
                    {
                        try
                        {
                            string sx = Path.Combine(baseDir, @"update\QYingLocal.new.exe");
                            File.Copy(src, sx, true);
                            StagedExe = sx;
                            stagedExe++;
                        }
                        catch (Exception ex) { log("暂存新启动器失败（将保留旧启动器）: " + ex.Message); }
                        continue;
                    }
                    string dst = Path.Combine(baseDir, rel);
                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                    File.Copy(src, dst, true);
                    done.Add(rel);
                    copied++;
                }
                log("补丁已应用：覆盖 " + copied + " 个文件" + (stagedExe > 0 ? "；已暂存新启动器，自检通过后替换" : ""));
                // 3) 清理待安装标记与暂存目录
                TryDelete(Path.Combine(baseDir, @"update\pending.txt"));
                TryDelete(Path.Combine(baseDir, @"update\pending.json"));
                TryDelete(Path.Combine(baseDir, @"update\patch.zip"));
                if (!keepBackup) { try { Directory.Delete(backupDir, true); } catch (Exception) { } }
                try { Directory.Delete(stageDir, true); } catch (Exception) { }
                return true;
            }
            catch (Exception ex)
            {
                log("应用补丁失败，开始回滚: " + ex.Message);
                foreach (string rel in done)
                {
                    try
                    {
                        string bak = Path.Combine(backupDir, rel);
                        string dst = Path.Combine(baseDir, rel);
                        if (File.Exists(bak)) File.Copy(bak, dst, true);
                    }
                    catch (Exception ex2) { log("回滚失败: " + rel + " · " + ex2.Message); }
                }
                return false;
            }
        }
    }

    // DPI：清单里已声明 Per-Monitor V2，这里再做一层兜底 + 取鼠标所在显示器的缩放
    internal static class Dpi
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct POINT { public int X; public int Y; }

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetCursorPos(out POINT pt);

        [DllImport("user32.dll")]
        private static extern IntPtr MonitorFromPoint(POINT pt, uint flags);

        [DllImport("shcore.dll")]
        private static extern int GetDpiForMonitor(IntPtr hmonitor, int dpiType, out uint dpiX, out uint dpiY);

        [DllImport("user32.dll")]
        private static extern uint GetDpiForSystem();

        public static void Enable()
        {
            try { SetProcessDpiAwarenessContext(new IntPtr(-4)); return; } // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            catch (Exception) { }
            try { SetProcessDPIAware(); } catch (Exception) { }
        }

        /// <summary>鼠标所在显示器的缩放倍数（1.0 = 100%）；取不到就退回 1.0。</summary>
        public static float CursorScale()
        {
            try
            {
                POINT pt;
                if (GetCursorPos(out pt))
                {
                    IntPtr mon = MonitorFromPoint(pt, 2); // MONITOR_DEFAULTTONEAREST
                    if (mon != IntPtr.Zero)
                    {
                        uint dx, dy;
                        if (GetDpiForMonitor(mon, 0, out dx, out dy) == 0 && dx >= 48 && dx <= 480)
                            return dx / 96f;
                    }
                }
            }
            catch (Exception) { }
            try
            {
                uint sys = GetDpiForSystem();
                if (sys >= 48 && sys <= 480) return sys / 96f;
            }
            catch (Exception) { }
            return 1f;
        }
    }

    // 跟随 Windows 的「应用深浅色」：注册表 AppsUseLightTheme（0 = 深色，1 = 浅色）
    internal static class Theme
    {
        public static bool IsDark()
        {
            try
            {
                using (RegistryKey k = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"))
                {
                    if (k != null)
                    {
                        object v = k.GetValue("AppsUseLightTheme");
                        if (v is int) return (int)v == 0;
                    }
                }
            }
            catch (Exception) { }
            return false;
        }

        public static bool IsWin11
        {
            get
            {
                try
                {
                    Version v = Environment.OSVersion.Version;
                    return v.Major >= 10 && v.Build >= 22000;
                }
                catch (Exception) { return false; }
            }
        }
    }

    // 托盘菜单配色（v1.10）：深色 = 截图同款哑光墨色，浅色 = 暖白 + 品牌橙
    internal sealed class QyMenuTheme
    {
        public bool Dark;
        public Color Bg, Text, SubText, Hover, Line, Border;

        public static QyMenuTheme For(bool dark)
        {
            QyMenuTheme t = new QyMenuTheme();
            t.Dark = dark;
            if (dark)
            {
                t.Bg = Color.FromArgb(32, 33, 38);         // #202126
                t.Text = Color.FromArgb(242, 242, 244);    // #F2F2F4
                t.SubText = Color.FromArgb(150, 153, 163); // #9699A3
                t.Hover = Color.FromArgb(52, 54, 62);      // #34363E
                t.Line = Color.FromArgb(56, 58, 66);       // #383A42
                t.Border = Color.FromArgb(56, 58, 66);
            }
            else
            {
                t.Bg = Color.FromArgb(252, 251, 248);      // #FCFBF8
                t.Text = Color.FromArgb(22, 23, 27);       // #16171B
                t.SubText = Color.FromArgb(138, 141, 150); // #8A8D96
                t.Hover = Color.FromArgb(255, 235, 224);   // #FFEBE0
                t.Line = Color.FromArgb(231, 227, 218);    // #E7E3DA
                t.Border = Color.FromArgb(228, 224, 215);
            }
            return t;
        }
    }

    internal sealed class QyColorTable : ProfessionalColorTable
    {
        private readonly QyMenuTheme _t;
        public QyColorTable(QyMenuTheme theme) { _t = theme; UseSystemColors = false; }
        public override Color ToolStripDropDownBackground { get { return _t.Bg; } }
        public override Color ImageMarginGradientBegin { get { return _t.Bg; } }
        public override Color ImageMarginGradientMiddle { get { return _t.Bg; } }
        public override Color ImageMarginGradientEnd { get { return _t.Bg; } }
        public override Color MenuBorder { get { return _t.Border; } }
        public override Color MenuItemSelected { get { return _t.Hover; } }
        public override Color MenuItemSelectedGradientBegin { get { return _t.Hover; } }
        public override Color MenuItemSelectedGradientEnd { get { return _t.Hover; } }
        public override Color MenuItemPressedGradientBegin { get { return _t.Hover; } }
        public override Color MenuItemPressedGradientMiddle { get { return _t.Hover; } }
        public override Color MenuItemPressedGradientEnd { get { return _t.Hover; } }
        public override Color MenuItemBorder { get { return _t.Hover; } }
        public override Color SeparatorDark { get { return _t.Line; } }
        public override Color SeparatorLight { get { return _t.Line; } }
    }

    // 托盘菜单自绘（v1.10）：圆角悬停胶囊、内缩细分隔线、禁用行用弱化色（状态行）、无直角边框
    internal sealed class QyMenuRenderer : ToolStripProfessionalRenderer
    {
        private readonly QyMenuTheme _t;
        private readonly float _scale;

        public QyMenuRenderer(QyMenuTheme theme, float scale) : base(new QyColorTable(theme))
        {
            _t = theme;
            _scale = scale < 1f ? 1f : scale;
            RoundedEdges = false;
        }

        protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e)
        {
            using (SolidBrush b = new SolidBrush(_t.Bg))
            {
                e.Graphics.FillRectangle(b, e.AffectedBounds);
            }
        }

        protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e)
        {
            // 圆角 1px 细描边：窗口用 Region 裁了圆角（没有系统阴影），描一圈跟背景同色系的线把轮廓收住
            Rectangle r = new Rectangle(0, 0, e.ToolStrip.Width, e.ToolStrip.Height);
            r.Inflate(-1, -1);
            if (r.Width <= 0 || r.Height <= 0) return;
            SmoothingMode old = e.Graphics.SmoothingMode;
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            using (GraphicsPath p = Rounded(r, (int)Math.Round(11.0 * _scale)))
            using (Pen pen = new Pen(_t.Border, 1f))
            {
                e.Graphics.DrawPath(pen, p);
            }
            e.Graphics.SmoothingMode = old;
        }

        protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
        {
            ToolStripMenuItem mi = e.Item as ToolStripMenuItem;
            if (mi == null || !mi.Enabled || !mi.Selected) return;
            int rad = (int)Math.Round(8.0 * _scale);
            // 悬停胶囊左右各内缩 8：条目本身可能比菜单窗口宽（菜单按 MinimumSize 收窄过），用菜单宽度兜底
            int inset = (int)Math.Round(8.0 * _scale);
            int bound = e.Item.Width;
            if (e.Item.Owner != null && e.Item.Owner.Width > 0) bound = Math.Min(bound, e.Item.Owner.Width);
            Rectangle r = new Rectangle(inset, 0, Math.Max(10, bound - inset * 2), e.Item.Height);
            using (GraphicsPath p = Rounded(r, rad))
            using (SolidBrush b = new SolidBrush(_t.Hover))
            {
                SmoothingMode old = e.Graphics.SmoothingMode;
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                e.Graphics.FillPath(b, p);
                e.Graphics.SmoothingMode = old;
            }
        }

        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            // 自绘文字：横向用条目自己的左内边距（默认的 e.TextRectangle 没算进 Padding，文字会贴边），
            // 纵向在整行高度里居中 → 四周安全边距对称
            int x = e.Item.Padding.Left;
            if (x < 0) x = 0;
            if (e.Item.Tag is Color)
            {
                Color dot = (Color)e.Item.Tag;
                int d = Math.Max(6, (int)Math.Round(6.0 * _scale));
                int cy = e.Item.Height / 2;
                SmoothingMode oldS = e.Graphics.SmoothingMode;
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                using (SolidBrush db = new SolidBrush(dot))
                {
                    e.Graphics.FillEllipse(db, x + (int)Math.Round(1 * _scale), cy - d / 2, d, d);
                }
                e.Graphics.SmoothingMode = oldS;
                x += d + (int)Math.Round(7 * _scale);
            }
            Rectangle r = new Rectangle(x, 0, Math.Max(10, e.Item.Width - x), e.Item.Height);
            Color color = e.Item.Enabled ? _t.Text : _t.SubText;
            TextRenderer.DrawText(e.Graphics, e.Text, e.Item.Font, r, color,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding
                | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis);
        }

        protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e)
        {
            int pad = (int)Math.Round(26.0 * _scale);   // 与条目文字左缘对齐（= 条目左内边距）
            int y = e.Item.Height / 2;
            int right = Math.Max(pad, e.Item.Width - pad);
            using (Pen pen = new Pen(_t.Line, 1f))
            {
                e.Graphics.DrawLine(pen, pad, y, right, y);
            }
        }

        internal static GraphicsPath Rounded(Rectangle r, int radius)
        {
            int d = Math.Max(1, radius * 2);
            if (d > r.Width) d = r.Width;
            if (d > r.Height) d = r.Height;
            GraphicsPath p = new GraphicsPath();
            p.AddArc(r.X, r.Y, d, d, 180, 90);
            p.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            p.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            p.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            p.CloseFigure();
            return p;
        }
    }

    // 「关于清影启动器」= 启动器的小设置面板（启动器 v1.4）：Logo + 版本药丸；清影版本 / 运行模式 / 页面地址 /
    // Python / 日志 五行（标签与值的首行对齐并在行内居中）；开机自启开关（默认关闭）；底部
    // 关闭 / 重启 / 查看日志 / 打开清影。自绘、跟随系统深浅色与 DPI、Region 圆角。
    internal sealed class AboutForm : Form
    {
        internal const string LauncherVersion = "v1.12";
        private const int LogicalW = 452;

        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();
        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam);

        private sealed class Row
        {
            public string Label;
            public string Value;
            public bool Wrap;
            public bool Link;
            public bool Mono;
            public int Y;       // 设备像素
            public int LineH;   // 单行高
            public int Height;
        }

        private readonly RuntimeInfo _rt;
        private readonly string _appVer;
        private readonly string _stateText;
        private readonly Action _openPage;
        private readonly Action _openLog;
        private readonly Action _restart;
        private readonly QyMenuTheme _t;
        private readonly bool _dark;
        private readonly float _s;
        private readonly Color _accent;
        private readonly Color _accentSoft;
        private readonly Color _accentHover;
        private readonly Font _fTitle;
        private readonly Font _fPill;
        private readonly Font _fLabel;
        private readonly Font _fValue;
        private readonly Font _fMono;
        private readonly Font _fBtn;
        private readonly Font _fBtnBold;
        private readonly Bitmap _logo;
        private readonly List<Row> _rows = new List<Row>();
        private int _hPx;
        private int _yDiv1Px;
        private int _yAutoPx;
        private int _yDiv2Px;
        private int _yBtnPx;
        private bool _autoStart;
        private int _hover = -1;

        public AboutForm(RuntimeInfo rt, string stateText, string appVersion, Action openPage, Action openLog, Action restart)
        {
            _rt = rt;
            _stateText = stateText ?? "";
            _appVer = appVersion ?? "";
            _openPage = openPage;
            _openLog = openLog;
            _restart = restart;

            _dark = Theme.IsDark();
            _t = QyMenuTheme.For(_dark);
            _s = Math.Max(1f, Math.Min(3f, Dpi.CursorScale()));
            _accent = _dark ? Color.FromArgb(255, 107, 61) : Color.FromArgb(255, 90, 42);
            _accentSoft = Blend(_t.Bg, _accent, 0.16);
            _accentHover = Blend(_accent, Color.White, 0.12);

            _fTitle = MakeFont(17f, FontStyle.Bold);
            _fPill = MakeFont(11f, FontStyle.Bold);
            _fLabel = MakeFont(11.5f, FontStyle.Regular);
            _fValue = MakeFont(12.5f, FontStyle.Regular);
            _fMono = MakeMono(11f);
            _fBtn = MakeFont(12.5f, FontStyle.Regular);
            _fBtnBold = MakeFont(12.5f, FontStyle.Bold);
            _logo = LoadLogo(Px(38));
            _autoStart = AutoStart.IsOn();

            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            KeyPreview = true;
            Text = "关于清影启动器";
            BackColor = _t.Bg;
            DoubleBuffered = true;

            BuildLayout();
            ClientSize = new Size(Px(LogicalW), _hPx);
            Rectangle wa = Screen.FromPoint(Cursor.Position).WorkingArea;
            Location = new Point(wa.X + (wa.Width - Width) / 2, wa.Y + (wa.Height - Height) / 2);
        }

        private int Px(float logical) { return (int)Math.Round(logical * _s); }

        private Font MakeFont(float px, FontStyle style)
        {
            return new Font("Microsoft YaHei UI", px * _s, style, GraphicsUnit.Pixel);
        }

        private Font MakeMono(float px)
        {
            try { return new Font("Consolas", px * _s, FontStyle.Regular, GraphicsUnit.Pixel); }
            catch (Exception) { return new Font("Courier New", px * _s, FontStyle.Regular, GraphicsUnit.Pixel); }
        }

        private static Bitmap LoadLogo(int size)
        {
            try
            {
                using (Stream st = Assembly.GetExecutingAssembly().GetManifestResourceStream("QYingLocal.app.ico"))
                {
                    if (st != null)
                    {
                        using (Icon ic = new Icon(st, new Size(size, size)))
                        {
                            return ic.ToBitmap();
                        }
                    }
                }
            }
            catch (Exception) { }
            try
            {
                using (Icon ic = Icon.ExtractAssociatedIcon(Application.ExecutablePath))
                {
                    if (ic != null) return ic.ToBitmap();
                }
            }
            catch (Exception) { }
            return null;
        }

        private static Color Blend(Color a, Color b, double t)
        {
            return Color.FromArgb(
                (int)Math.Round(a.R + (b.R - a.R) * t),
                (int)Math.Round(a.G + (b.G - a.G) * t),
                (int)Math.Round(a.B + (b.B - a.B) * t));
        }

        /// <summary>按实际行数量出行高与总高（全部设备像素）：值可能折行，标签与值首行对齐。</summary>
        private void BuildLayout()
        {
            int valX = Px(100);
            int valW = Px(LogicalW) - Px(24) - valX;
            string ver = string.IsNullOrEmpty(_appVer) ? ("未检测到 · " + _stateText) : ("v" + _appVer + " · " + _stateText);
            _rows.Clear();
            _rows.Add(new Row { Label = "清影版本", Value = ver });
            _rows.Add(new Row { Label = "运行模式", Value = _rt.ModeName });
            _rows.Add(new Row { Label = "页面地址", Value = "http://127.0.0.1:8070", Link = true });
            _rows.Add(new Row { Label = "Python", Value = _rt.PythonPath, Wrap = true, Mono = true });
            _rows.Add(new Row { Label = "日志", Value = LauncherLog.PathName, Wrap = true, Mono = true });

            int y = Px(84);
            using (Graphics g = Graphics.FromHwnd(IntPtr.Zero))
            {
                foreach (Row r in _rows)
                {
                    Font f = r.Mono ? _fMono : _fValue;
                    int lh = TextRenderer.MeasureText(g, "清影Ag", f, new Size(1000, 1000),
                        TextFormatFlags.NoPadding | TextFormatFlags.SingleLine).Height;
                    r.LineH = lh;
                    if (r.Wrap)
                    {
                        string val = string.IsNullOrEmpty(r.Value) ? " " : r.Value;
                        Size sz = TextRenderer.MeasureText(g, val, f, new Size(valW, Px(3000)),
                            TextFormatFlags.WordBreak | TextFormatFlags.NoPadding);
                        int lines = Math.Max(1, (int)Math.Ceiling(sz.Height / (double)lh));
                        r.Height = lines * lh + Px(1);
                    }
                    else
                    {
                        r.Height = lh;
                    }
                    r.Y = y;
                    y += r.Height + Px(11);
                }
            }
            _yDiv1Px = Px(72);
            _yAutoPx = y + Px(2);
            _yDiv2Px = _yAutoPx + Px(32) + Px(14);
            _yBtnPx = _yDiv2Px + Px(14);
            _hPx = _yBtnPx + Px(36) + Px(20);
        }

        private Rectangle RClose { get { return new Rectangle(Px(LogicalW - 24 - 28), Px(17), Px(28), Px(28)); } }
        private Rectangle RLink { get { return new Rectangle(Px(100), _rows[2].Y, Px(200), _rows[2].LineH); } }
        private Rectangle RAuto { get { return new Rectangle(Px(24), _yAutoPx, Px(LogicalW - 48), Px(32)); } }

        private Rectangle BtnRect(int idx)
        {
            // 从右到左：打开清影(104) 查看日志(88) 重启(66) 关闭(56)，间距 10/8/8
            int y = _yBtnPx;
            int xOpen = Px(LogicalW) - Px(24) - Px(104);
            if (idx == 3) return new Rectangle(xOpen, y, Px(104), Px(36));
            int xLog = xOpen - Px(10) - Px(88);
            if (idx == 2) return new Rectangle(xLog, y, Px(88), Px(36));
            int xRestart = xLog - Px(8) - Px(66);
            if (idx == 1) return new Rectangle(xRestart, y, Px(66), Px(36));
            int xClose = xRestart - Px(8) - Px(56);
            return new Rectangle(xClose, y, Px(56), Px(36));
        }

        private int HitTest(Point p)
        {
            if (RClose.Contains(p)) return 0;
            if (BtnRect(3).Contains(p)) return 1;   // 打开清影
            if (BtnRect(2).Contains(p)) return 2;   // 查看日志
            if (BtnRect(0).Contains(p)) return 3;   // 关闭
            if (RLink.Contains(p)) return 4;        // 页面地址
            if (BtnRect(1).Contains(p)) return 5;   // 重启
            if (RAuto.Contains(p)) return 6;        // 开机自启
            return -1;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (SolidBrush bg = new SolidBrush(_t.Bg)) g.FillRectangle(bg, ClientRectangle);

            // 头部：Logo + 标题 + 版本药丸
            if (_logo != null) g.DrawImage(_logo, new Rectangle(Px(24), Px(21), Px(38), Px(38)));
            Rectangle tr = new Rectangle(Px(74), Px(20), Px(240), Px(28));
            TextRenderer.DrawText(g, "清影启动器", _fTitle, tr, _t.Text,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.SingleLine);
            int titleW = TextRenderer.MeasureText(g, "清影启动器", _fTitle, new Size(1000, 100), TextFormatFlags.NoPadding).Width;
            Size pillTxt = TextRenderer.MeasureText(g, LauncherVersion, _fPill, new Size(200, 100), TextFormatFlags.NoPadding);
            Rectangle pill = new Rectangle(Px(74) + titleW + Px(8), Px(24), pillTxt.Width + Px(14), Px(21));
            using (GraphicsPath p = QyMenuRenderer.Rounded(pill, Px(10)))
            using (SolidBrush b = new SolidBrush(_accentSoft))
            {
                g.FillPath(b, p);
            }
            TextRenderer.DrawText(g, LauncherVersion, _fPill, pill, _accent,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.SingleLine);

            // 关闭 X
            Rectangle rc = RClose;
            if (_hover == 0)
            {
                using (GraphicsPath p = QyMenuRenderer.Rounded(rc, Px(8)))
                using (SolidBrush b = new SolidBrush(_t.Hover))
                {
                    g.FillPath(b, p);
                }
            }
            using (Pen pen = new Pen(_hover == 0 ? _t.Text : _t.SubText, Math.Max(1.2f, 1.6f * _s)))
            {
                int m = Px(9);
                g.DrawLine(pen, rc.Left + m, rc.Top + m, rc.Right - m, rc.Bottom - m);
                g.DrawLine(pen, rc.Right - m, rc.Top + m, rc.Left + m, rc.Bottom - m);
            }

            // 分隔线
            using (Pen line = new Pen(_t.Line, 1f))
            {
                g.DrawLine(line, Px(24), _yDiv1Px, Px(LogicalW - 24), _yDiv1Px);
                g.DrawLine(line, Px(24), _yDiv2Px, Px(LogicalW - 24), _yDiv2Px);
            }

            // 信息行：标签在「首行高度」里上下居中，与值的首行同中心
            int valX = Px(100);
            int valW = Px(LogicalW) - Px(24) - valX;
            foreach (Row r in _rows)
            {
                Rectangle lr = new Rectangle(Px(24), r.Y, Px(64), r.LineH);
                TextRenderer.DrawText(g, r.Label, _fLabel, lr, _t.SubText,
                    TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.SingleLine);
                Font f = r.Mono ? _fMono : _fValue;
                if (r.Wrap)
                {
                    Rectangle vr = new Rectangle(valX, r.Y, valW, r.Height);
                    TextRenderer.DrawText(g, r.Value ?? "", f, vr, _t.Text,
                        TextFormatFlags.Left | TextFormatFlags.Top | TextFormatFlags.WordBreak | TextFormatFlags.NoPadding);
                }
                else
                {
                    Color c = r.Link ? _accent : _t.Text;
                    Rectangle vr = new Rectangle(valX, r.Y, valW, r.LineH);
                    TextRenderer.DrawText(g, r.Value ?? "", f, vr, c,
                        TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis);
                    if (r.Link)
                    {
                        Size sz = TextRenderer.MeasureText(g, r.Value ?? "", f, new Size(1000, 100), TextFormatFlags.NoPadding);
                        using (Pen pen = new Pen(c, 1f))
                        {
                            int yy = r.Y + r.LineH - Px(2);
                            g.DrawLine(pen, valX, yy, valX + Math.Min(sz.Width, valW), yy);
                        }
                    }
                }
            }

            // 开机自启一行：标签 + 状态 + 开关
            TextRenderer.DrawText(g, "开机自启", _fLabel, new Rectangle(Px(24), _yAutoPx, Px(64), Px(32)), _t.SubText,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.SingleLine);
            Rectangle vrAuto = new Rectangle(valX, _yAutoPx, valW - Px(52), Px(32));
            TextRenderer.DrawText(g, _autoStart ? "已开启" : "已关闭", _fValue, vrAuto, _t.Text,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis);
            Rectangle sw = new Rectangle(Px(LogicalW - 24 - 40), _yAutoPx + Px(5), Px(40), Px(22));
            DrawSwitch(g, sw, _autoStart, _hover == 6);

            // 底部按钮
            DrawButton(g, BtnRect(0), "关闭", _hover == 3, 0);
            DrawButton(g, BtnRect(1), "重启", _hover == 5, 1);
            DrawButton(g, BtnRect(2), "查看日志", _hover == 2, 1);
            DrawButton(g, BtnRect(3), "打开清影", _hover == 1, 2);
        }

        private void DrawSwitch(Graphics g, Rectangle r, bool on, bool hover)
        {
            Color track = on ? (hover ? _accentHover : _accent) : Blend(_t.Bg, _t.SubText, 0.42);
            using (GraphicsPath p = QyMenuRenderer.Rounded(r, r.Height / 2))
            using (SolidBrush b = new SolidBrush(track))
            {
                g.FillPath(b, p);
            }
            int knob = r.Height - Px(4);
            int kx = on ? r.Right - knob - Px(2) : r.Left + Px(2);
            using (GraphicsPath p = QyMenuRenderer.Rounded(new Rectangle(kx, r.Top + Px(2), knob, knob), knob / 2))
            using (SolidBrush b = new SolidBrush(Color.White))
            {
                g.FillPath(b, p);
            }
        }

        private void DrawButton(Graphics g, Rectangle r, string text, bool hover, int kind)
        {
            int rad = Px(10);
            if (kind == 2)
            {
                using (GraphicsPath p = QyMenuRenderer.Rounded(r, rad))
                using (SolidBrush b = new SolidBrush(hover ? _accentHover : _accent))
                {
                    g.FillPath(b, p);
                }
                TextRenderer.DrawText(g, text, _fBtnBold, r, Color.White,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.SingleLine);
                return;
            }
            if (hover)
            {
                using (GraphicsPath p = QyMenuRenderer.Rounded(r, rad))
                using (SolidBrush b = new SolidBrush(_t.Hover))
                {
                    g.FillPath(b, p);
                }
            }
            if (kind == 1)
            {
                Rectangle rr = r;
                rr.Inflate(-1, -1);
                using (GraphicsPath p = QyMenuRenderer.Rounded(rr, rad))
                using (Pen pen = new Pen(_t.Line, 1f))
                {
                    g.DrawPath(pen, p);
                }
            }
            TextRenderer.DrawText(g, text, _fBtn, r, kind == 0 ? (hover ? _t.Text : _t.SubText) : _t.Text,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding | TextFormatFlags.SingleLine);
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            int h = HitTest(e.Location);
            if (h != _hover)
            {
                _hover = h;
                Cursor = h >= 0 ? Cursors.Hand : Cursors.Default;
                Invalidate();
            }
            base.OnMouseMove(e);
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            if (_hover != -1)
            {
                _hover = -1;
                Invalidate();
            }
            base.OnMouseLeave(e);
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left)
            {
                int h = HitTest(e.Location);
                if (h == 0 || h == 3) { Close(); return; }
                if (h == 1) { Close(); if (_openPage != null) _openPage(); return; }
                if (h == 2) { if (_openLog != null) _openLog(); return; }
                if (h == 4) { if (_openPage != null) _openPage(); return; }
                if (h == 5) { Close(); if (_restart != null) _restart(); return; }
                if (h == 6)
                {
                    AutoStart.Set(!_autoStart);
                    _autoStart = AutoStart.IsOn();
                    Invalidate();
                    return;
                }
                if (e.Y < _yDiv1Px)
                {
                    ReleaseCapture();
                    SendMessage(Handle, 0xA1, (IntPtr)2, IntPtr.Zero);
                    return;
                }
            }
            base.OnMouseDown(e);
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Escape || e.KeyCode == Keys.Enter)
            {
                Close();
                e.Handled = true;
                return;
            }
            base.OnKeyDown(e);
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            try { Activate(); Focus(); } catch (Exception) { }
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            try
            {
                // 实测 DWM 圆角对无边框 Form 不生效（角落仍是直角），统一用 Region 圆角，半径 14×scale
                using (GraphicsPath p = QyMenuRenderer.Rounded(new Rectangle(0, 0, Width, Height), Px(14)))
                {
                    Region = new Region(p);
                }
            }
            catch (Exception) { }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                try { if (_logo != null) _logo.Dispose(); } catch (Exception) { }
                try { _fTitle.Dispose(); } catch (Exception) { }
                try { _fPill.Dispose(); } catch (Exception) { }
                try { _fLabel.Dispose(); } catch (Exception) { }
                try { _fValue.Dispose(); } catch (Exception) { }
                try { _fMono.Dispose(); } catch (Exception) { }
                try { _fBtn.Dispose(); } catch (Exception) { }
                try { _fBtnBold.Dispose(); } catch (Exception) { }
            }
            base.Dispose(disposing);
        }
    }

    internal sealed class TrayContext : ApplicationContext
    {
        private const string Title = "清影启动器";
        private const string Url = "http://127.0.0.1:8070";

        private readonly RuntimeInfo _rt;
        private readonly bool _noBrowser;
        private readonly EventWaitHandle _openEvt;
        private readonly EventWaitHandle _stopEvt;
        private readonly EventWaitHandle _updateEvt;   // v1.6：后端 /api/update/patch/apply 发信号过来
        private readonly Form _ui;
        private readonly Icon _icon;
        private Stream _iconStream;

        private NotifyIcon _tray;
        private ContextMenuStrip _menu;
        private ToolStripMenuItem _statusItem;
        private ToolStripMenuItem _openItem;
        private ToolStripMenuItem _extItem;
        private ToolStripMenuItem _actionItem;
        private ToolStripMenuItem _stopExitItem;
        private ToolStripMenuItem _logItem;
        private ToolStripMenuItem _updateItem;
        private ToolStripMenuItem _batchItem;
        private UpdForm _updForm;
        private bool _nativeBusy;
        private string _targetVer = "";
        private const string DefaultUpdateUrl = "https://raw.githubusercontent.com/RintoTan/QYing-Local/refs/heads/main/version.json";
        private ToolStripMenuItem _aboutItem;
        private Font _fontItem;
        private Font _fontBold;
        private Font _fontStatus;
        private float _scale = 1f;
        private QyMenuTheme _theme;
        private bool _themeDark;
        private System.Windows.Forms.Timer _timer;
        private RegisteredWaitHandle _openReg;
        private RegisteredWaitHandle _stopReg;
        private RegisteredWaitHandle _updateReg;

        private Process _child;
        private volatile bool _expectedExit;
        private volatile string _state = "starting";
        private bool _pinging;
        private int _pingFails;
        private bool _balloonShown;
        private bool _disposed;
        private volatile bool _stopRequested;

        public TrayContext(RuntimeInfo rt, bool noBrowser, EventWaitHandle openEvt, EventWaitHandle stopEvt, EventWaitHandle updateEvt)
        {
            _rt = rt;
            _noBrowser = noBrowser;
            _openEvt = openEvt;
            _stopEvt = stopEvt;
            _updateEvt = updateEvt;
            WriteLauncherCaps(rt.BaseDir);

            LauncherLog.Write("========== QYingLocal 启动 ==========");
            LauncherLog.Write("模式: " + rt.ModeName + " | Python: " + rt.PythonPath);

            // 隐藏的 UI 线程消息宿主（用于后台线程回到界面线程）
            _ui = new Form();
            _ui.ShowInTaskbar = false;
            _ui.FormBorderStyle = FormBorderStyle.None;
            _ui.StartPosition = FormStartPosition.Manual;
            _ui.Location = new Point(-32000, -32000);
            _ui.Size = new Size(1, 1);
            IntPtr unused = _ui.Handle;

            _icon = LoadIcon();
            BuildMenu();
            // 每次弹出前：按鼠标所在显示器的 DPI + 当前系统深浅色 重新排一下菜单
            _menu.Opening += delegate { RefreshMenuLook(); };
            _tray = new NotifyIcon();
            _tray.Icon = _icon;
            _tray.Text = "清影 · 正在启动…";
            _tray.ContextMenuStrip = _menu;
            _tray.Visible = true;
            _tray.DoubleClick += delegate { OpenOrStart(); };
            _tray.BalloonTipClicked += delegate
            {
                if (_state == "running") OpenBrowserNow();
            };

            _timer = new System.Windows.Forms.Timer();
            _timer.Interval = 2500;
            _timer.Tick += delegate { CheckStatusAsync(); };
            _timer.Start();

            _openReg = ThreadPool.RegisterWaitForSingleObject(_openEvt,
                delegate(object s, bool timedOut) { PostUi(delegate { OpenOrStart(); }); }, null, Timeout.Infinite, false);
            _stopReg = ThreadPool.RegisterWaitForSingleObject(_stopEvt,
                delegate(object s, bool timedOut) { PostUi(delegate { StopAndExit(); }); }, null, Timeout.Infinite, false);
            _updateReg = ThreadPool.RegisterWaitForSingleObject(_updateEvt,
                delegate(object s, bool timedOut) { PostUi(delegate { ApplyUpdateAndRestart(); }); }, null, Timeout.Infinite, false);

            SetState("starting", null);
            Thread t = new Thread(delegate() { DoStart(true); });
            t.IsBackground = true;
            t.Start();
        }

        private Icon LoadIcon()
        {
            try
            {
                _iconStream = Assembly.GetExecutingAssembly().GetManifestResourceStream("QYingLocal.app.ico");
                if (_iconStream != null) return new Icon(_iconStream);
            }
            catch (Exception ex)
            {
                LauncherLog.Write("加载内嵌图标失败: " + ex.Message);
            }
            try
            {
                Icon exeIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (exeIcon != null) return exeIcon;
            }
            catch (Exception) { }
            return SystemIcons.Application;
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);

        private static bool IsWin11
        {
            get
            {
                try
                {
                    Version v = Environment.OSVersion.Version;
                    return v.Major >= 10 && v.Build >= 22000;
                }
                catch (Exception) { return false; }
            }
        }

        private void BuildMenu()
        {
            _themeDark = Theme.IsDark();
            _theme = QyMenuTheme.For(_themeDark);

            _menu = new ContextMenuStrip();
            _menu.ShowImageMargin = false;   // 去掉左侧空槽，文字贴齐
            _menu.ShowCheckMargin = false;
            _menu.DropShadowEnabled = true;
            _menu.HandleCreated += delegate { ApplyWindowChrome(); };
            _menu.Resize += delegate { UpdateMenuRegion(); };

            _statusItem = new ToolStripMenuItem("正在启动…");
            _statusItem.Tag = StateDot("starting");
            _statusItem.Enabled = false;
            _openItem = new ToolStripMenuItem("打开清影");
            _openItem.Click += delegate { OpenBrowserNow(); };
            _extItem = new ToolStripMenuItem("浏览器扩展…");
            _extItem.Click += delegate { OpenExtPage(); };
            _actionItem = new ToolStripMenuItem("重启清影");
            _actionItem.Click += delegate
            {
                if (_state == "stopped") StartAsync(true);
                else if (_state == "running") Restart();
            };
            _stopExitItem = new ToolStripMenuItem("退出（会停止服务）");
            _stopExitItem.Click += delegate
            {
                // v1.14：退出前明确代价，默认按钮 = 保持运行（No）
                DialogResult r = MessageBox.Show(_ui,
                    "退出会停止清影服务，网页里的解析和下载都不能用了。\n要继续用请选择「否」（保持运行），要退出请选择「是」。",
                    Title, MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2);
                if (r == DialogResult.Yes) StopAndExit();
            };
            _logItem = new ToolStripMenuItem("查看日志");
            _logItem.Click += delegate { OpenLog(); };
            _aboutItem = new ToolStripMenuItem("关于启动器");
            _aboutItem.Click += delegate { ShowAbout(); };
            _updateItem = new ToolStripMenuItem("检查更新…");
            _updateItem.Click += delegate { ApplyUpdateAndRestart(); };
            _batchItem = new ToolStripMenuItem("批量解析…");
            _batchItem.Click += delegate
            {
                try { Process.Start("http://127.0.0.1:8070/batch"); } catch (Exception) { }
            };

            // v1.7：顺序按参考图调整 —— 打开清影 / 查看日志 / 关于启动器 / 浏览器扩展… / 检查更新… / 重启清影 / 停止并退出
            _menu.Items.Add(_statusItem);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_openItem);
            _menu.Items.Add(_batchItem);
            _menu.Items.Add(_logItem);
            _menu.Items.Add(_aboutItem);
            _menu.Items.Add(_extItem);
            _menu.Items.Add(_updateItem);
            _menu.Items.Add(_actionItem);
            _menu.Items.Add(_stopExitItem);

            ApplyMenuScale(Dpi.CursorScale());
            ApplyMenuTheme(_themeDark);
            UpdateMenuMinWidth();
        }

        /// <summary>按 DPI 缩放排菜单：字号、左右内边距、行高、分隔线都乘缩放倍数（px 单位，避免字体被系统二次拉伸）。</summary>
        private void ApplyMenuScale(float s)
        {
            if (s < 1f) s = 1f;
            if (s > 3f) s = 3f;
            _scale = s;

            float pxItem = (float)Math.Round(13.0 * s);
            float pxStatus = (float)Math.Round(11.5 * s);
            Font oldItem = _fontItem, oldBold = _fontBold, oldStatus = _fontStatus;
            try
            {
                _fontItem = new Font("Microsoft YaHei UI", pxItem, FontStyle.Regular, GraphicsUnit.Pixel);
            }
            catch (Exception)
            {
                _fontItem = new Font(SystemFonts.MenuFont.FontFamily, pxItem, FontStyle.Regular, GraphicsUnit.Pixel);
            }
            _fontBold = new Font(_fontItem, FontStyle.Bold);
            _fontStatus = new Font(_fontItem.FontFamily, pxStatus, FontStyle.Regular, GraphicsUnit.Pixel);

            _menu.Font = _fontItem;
            int img = (int)Math.Round(16.0 * s);
            _menu.ImageScalingSize = new Size(img, img);
            // 安全边距（参考系统深色菜单）：容器四周 8、条目左右再留 20（文字离边框 28），
            // 行高 = 字号高 + 上下 8.5，状态行与分隔线同步收紧，整体左右对称不贴边
            int edge = (int)Math.Round(8.0 * s);
            int gap = (int)Math.Round(8.0 * s);
            _menu.Padding = new Padding(edge, gap, edge, gap);

            int padH = (int)Math.Round(26.0 * s);
            int padV = (int)Math.Round(8.5 * s);
            int padStatusV = (int)Math.Round(3.0 * s);
            int itemGap = (int)Math.Round(1.0 * s);
            int sepGap = (int)Math.Round(6.5 * s);
            int outerGap = (int)Math.Round(8.0 * s);   // 菜单顶/底安全边距（ContextMenuStrip 的 Padding 会被它自己重置，用首尾条目 Margin 兜）
            foreach (ToolStripItem it in _menu.Items)
            {
                ToolStripMenuItem mi = it as ToolStripMenuItem;
                if (mi != null)
                {
                    bool isStatus = ReferenceEquals(mi, _statusItem);
                    mi.Font = isStatus ? _fontStatus : (ReferenceEquals(mi, _openItem) ? _fontBold : _fontItem);
                    mi.Padding = isStatus
                        ? new Padding(padH, padStatusV, padH, padStatusV)
                        : new Padding(padH, padV, padH, padV);
                    if (isStatus) mi.Margin = new Padding(0, outerGap, 0, itemGap);
                    else if (ReferenceEquals(mi, _stopExitItem)) mi.Margin = new Padding(0, itemGap, 0, outerGap);
                    else mi.Margin = new Padding(0, itemGap, 0, itemGap);
                    mi.ForeColor = isStatus ? _theme.SubText : _theme.Text;
                    continue;
                }
                if (it is ToolStripSeparator)
                {
                    it.Margin = new Padding(0, sepGap, 0, sepGap);
                }
            }

            if (oldItem != null) { try { oldItem.Dispose(); } catch (Exception) { } }
            LauncherLog.Write("托盘菜单排版：DPI 缩放 " + s.ToString("0.00") + "（条目 " + pxItem.ToString("0") + "px / 状态行 " + pxStatus.ToString("0.#") + "px）");
            if (oldBold != null) { try { oldBold.Dispose(); } catch (Exception) { } }
            if (oldStatus != null) { try { oldStatus.Dispose(); } catch (Exception) { } }
        }

        /// <summary>换主题：重设渲染器 + 底色 + 每行文字色；窗口圆角/深色边框提示一并更新。</summary>
        private void ApplyMenuTheme(bool dark)
        {
            _themeDark = dark;
            _theme = QyMenuTheme.For(dark);
            _menu.BackColor = _theme.Bg;
            _menu.Renderer = new QyMenuRenderer(_theme, _scale);
            foreach (ToolStripItem it in _menu.Items)
            {
                ToolStripMenuItem mi = it as ToolStripMenuItem;
                if (mi == null) continue;
                mi.ForeColor = ReferenceEquals(mi, _statusItem) ? _theme.SubText : _theme.Text;
            }
            if (_menu.IsHandleCreated) ApplyWindowChrome();
            LauncherLog.Write("托盘菜单主题：" + (dark ? "深色" : "浅色") + "（跟随系统 AppsUseLightTheme）");
        }

        /// <summary>ToolStripDropDownMenu 自算的宽度不含条目左右 Padding（实测窗口比条目窄 ~59px，文字贴边），
        /// 这里按「最宽文字 + 两侧条目内边距 + 两侧菜单外边距」兜一个最小宽度；状态行文字变化后也要重算。</summary>
        private void UpdateMenuMinWidth()
        {
            try
            {
                // ContextMenuStrip 会在内部把 Padding 重置成左 8 右 1 之类的默认值，这里在每次弹出前重新设回「四周对称」
                int edge = (int)Math.Round(8.0 * _scale);
                int gap = (int)Math.Round(8.0 * _scale);
                _menu.Padding = new Padding(edge, gap, edge, gap);
                int widest = 0;
                using (Graphics g = Graphics.FromHwnd(IntPtr.Zero))
                {
                    foreach (ToolStripItem it in _menu.Items)
                    {
                        ToolStripMenuItem mi = it as ToolStripMenuItem;
                        if (mi == null) continue;
                        // 用 TextRenderer 的实测宽度（GetPreferredSize 会把宽算多 50 多 px，导致右边空一大块）
                        int tw = TextRenderer.MeasureText(g, mi.Text, mi.Font, new Size(2000, 100),
                            TextFormatFlags.NoPadding | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix).Width;
                        if (tw > widest) widest = tw;
                    }
                }
                int needW = widest + (int)Math.Round(26.0 * _scale) * 2 + 4;   // 最宽文字 + 左右各 26 的内边距 + 边框
                if (_menu.MinimumSize.Width != needW) _menu.MinimumSize = new Size(needW, 0);
            }
            catch (Exception) { }
        }

        /// <summary>弹出前检查：DPI 变了吗 / 系统深浅色变了吗；变了才重排，避免每次右键都重建。</summary>
        private void RefreshMenuLook()
        {
            try { _statusItem.Tag = StateDot(_state); } catch (Exception) { }
            try
            {
                UpdateMenuMinWidth();
                float s = Dpi.CursorScale();
                bool dark = Theme.IsDark();
                bool scaleChanged = Math.Abs(s - _scale) >= 0.02f;
                bool themeChanged = dark != _themeDark;
                if (!scaleChanged && !themeChanged) return;
                if (scaleChanged)
                {
                    LauncherLog.Write("DPI 缩放变化：" + _scale.ToString("0.00") + " → " + s.ToString("0.00") + "，重排托盘菜单");
                    ApplyMenuScale(s);
                    UpdateMenuRegion();
                }
                if (themeChanged)
                {
                    ApplyMenuTheme(dark);
                }
            }
            catch (Exception ex)
            {
                LauncherLog.Write("重排菜单失败: " + ex.Message);
            }
        }

        /// <summary>窗口圆角：统一用 Region 裁圆角（实测 DWM 圆角对无边框弹出窗体不稳定），再描 1px 细边。</summary>
        private void ApplyWindowChrome()
        {
            if (_menu == null || !_menu.IsHandleCreated) return;
            try
            {
                if (IsWin11)
                {
                    int round = 2; // DWMWCP_ROUND（再兜一层，失败也无所谓）
                    DwmSetWindowAttribute(_menu.Handle, 33, ref round, sizeof(int));
                    int dark = _themeDark ? 1 : 0;
                    DwmSetWindowAttribute(_menu.Handle, 20, ref dark, sizeof(int)); // DWMWA_USE_IMMERSIVE_DARK_MODE
                }
            }
            catch (Exception) { }
            UpdateMenuRegion();
        }

        private void UpdateMenuRegion()
        {
            if (_menu == null || _menu.Width <= 0 || _menu.Height <= 0) return;
            try
            {
                int rad = (int)Math.Round(12.0 * _scale);
                using (GraphicsPath p = QyMenuRenderer.Rounded(new Rectangle(0, 0, _menu.Width, _menu.Height), rad))
                {
                    _menu.Region = new Region(p);
                }
            }
            catch (Exception) { }
        }

        private void PostUi(MethodInvoker action)
        {
            try
            {
                if (_disposed) return;
                if (_ui != null && _ui.IsHandleCreated && !_ui.IsDisposed) _ui.BeginInvoke(action);
                else action();
            }
            catch (Exception)
            {
                // 窗口正在销毁时忽略
            }
        }

        private static Color StateDot(string state)
        {
            bool dark = Theme.IsDark();
            if (state == "running") return dark ? Color.FromArgb(61, 214, 140) : Color.FromArgb(14, 159, 110);
            if (state == "stopped") return dark ? Color.FromArgb(142, 146, 157) : Color.FromArgb(138, 141, 150);
            return dark ? Color.FromArgb(240, 180, 90) : Color.FromArgb(183, 121, 31);   // 启动 / 停止 / 重启 / 更新
        }

        private void SetState(string state, string extra)
        {
            _state = state;
            if (state == "running")
            {
                _tray.Text = "清影 · 运行中 · 127.0.0.1:8070";
                _statusItem.Text = "运行中 · 127.0.0.1:8070" + (string.IsNullOrEmpty(extra) ? "" : "（" + extra + "）");
                _statusItem.Tag = StateDot("running");
                _openItem.Enabled = true;
                _actionItem.Text = "重启清影";
                _actionItem.Enabled = true;
                _stopExitItem.Enabled = true;
            }
            else if (state == "starting")
            {
                _tray.Text = "清影 · 正在启动…";
                _statusItem.Text = "正在启动…";
                _statusItem.Tag = StateDot("starting");
                _openItem.Enabled = false;
                _actionItem.Text = "重启清影";
                _actionItem.Enabled = false;
            }
            else if (state == "stopping")
            {
                _tray.Text = "清影 · 正在停止…";
                _statusItem.Text = string.IsNullOrEmpty(extra) ? "正在停止…" : extra;
                _statusItem.Tag = StateDot("stopping");
                _openItem.Enabled = false;
                _actionItem.Enabled = false;
                _stopExitItem.Enabled = false;
            }
            else
            {
                _tray.Text = "清影 · 已停止";
                _statusItem.Text = "已停止";
                _statusItem.Tag = StateDot("stopped");
                _openItem.Enabled = false;
                _actionItem.Text = "启动清影";
                _actionItem.Enabled = true;
                _stopExitItem.Enabled = true;
            }
        }

        private void StartAsync(bool openAfter)
        {
            Thread t = new Thread(delegate() { DoStart(openAfter); });
            t.IsBackground = true;
            t.Start();
        }

        private void DoStart(bool openAfter)
        {
            try
            {
                if (ServiceControl.PingWeb())
                {
                    LauncherLog.Write("8070 已在运行，直接复用（不重复启动）");
                    PostUi(delegate
                    {
                        if (_state == "stopping") return;
                        SetState("running", "已在运行");
                        if (openAfter && !_noBrowser) OpenBrowserNow();
                        ShowBalloon("清影已在运行", "已为你打开页面（127.0.0.1:8070）。");
                    });
                    return;
                }

                PostUi(delegate { if (_state != "stopping") SetState("starting", null); });
                _expectedExit = false;
                Process p = StartChild();
                bool ready = false;
                bool exited = false;
                Stopwatch sw = Stopwatch.StartNew();
                while (sw.ElapsedMilliseconds < 45000)
                {
                    if (p.HasExited) { exited = true; break; }
                    if (ServiceControl.PingWeb()) { ready = true; break; }
                    Thread.Sleep(350);
                }

                if (_expectedExit) return; // 启动途中被用户停止

                if (ready)
                {
                    LauncherLog.Write("启动就绪（耗时 " + sw.ElapsedMilliseconds + " ms）");
                    PostUi(delegate
                    {
                        if (_state == "stopping") return;
                        SetState("running", null);
                        if (openAfter && !_noBrowser) OpenBrowserNow();
                        ShowBalloon("清影已启动", "清影已在托盘运行，关掉网页不影响，别退出这个图标。");
                    });
                }
                else
                {
                    LauncherLog.Write(exited ? "启动失败：子进程提前退出" : "启动失败：等待 8070 超时");
                    Process failed = _child;
                    _child = null;
                    ServiceControl.KillTree(failed);
                    PostUi(delegate
                    {
                        if (_expectedExit) return;
                        SetState("stopped", null);
                        string tail = LauncherLog.Tail(LauncherLog.PathName, 14);
                        string msg = exited
                            ? "清影启动失败：后台进程提前退出了。"
                            : "清影启动超时：45 秒内页面服务（8070）没有就绪。";
                        msg += "\n\n日志：" + LauncherLog.PathName;
                        if (tail.Length > 0) msg += "\n\n---- 日志末尾 ----\n" + tail;
                        MessageBox.Show(_ui, msg, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
                    });
                }
            }
            catch (Exception ex)
            {
                LauncherLog.Write("启动异常: " + ex);
                PostUi(delegate
                {
                    if (_expectedExit) return;
                    SetState("stopped", null);
                    MessageBox.Show(_ui, "启动清影时出错：\n" + ex.Message + "\n\n日志：" + LauncherLog.PathName,
                        Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
                });
            }
        }

        private Process StartChild()
        {
            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = _rt.PythonPath;
            psi.Arguments = "\"" + _rt.ScriptName + "\"";
            psi.WorkingDirectory = _rt.BaseDir;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            psi.StandardOutputEncoding = Encoding.UTF8;
            psi.StandardErrorEncoding = Encoding.UTF8;
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            psi.EnvironmentVariables["QINGYING_NO_BROWSER"] = "1";

            Process p = new Process();
            p.StartInfo = psi;
            p.EnableRaisingEvents = true;
            p.OutputDataReceived += delegate(object s, DataReceivedEventArgs e)
            {
                if (e.Data != null) LauncherLog.Write("[py] " + e.Data);
            };
            p.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e)
            {
                if (e.Data != null) LauncherLog.Write("[py!] " + e.Data);
            };
            p.Exited += OnChildExited;
            p.Start();
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            _child = p;
            LauncherLog.Write("已启动子进程 pid=" + p.Id + "：" + _rt.PythonPath + " " + _rt.ScriptName);
            return p;
        }

        private void OnChildExited(object sender, EventArgs e)
        {
            Process p = (Process)sender;
            int code = -1;
            try { code = p.ExitCode; } catch (Exception) { }
            LauncherLog.Write("子进程退出 pid=" + p.Id + " code=" + code);
            if (_expectedExit) return;
            if (_state == "starting") return; // 启动流程会统一处理
            PostUi(delegate
            {
                if (_state != "running") return;
                _child = null;
                SetState("stopped", null);
                ShowBalloon("清影已停止", "后台服务意外退出（退出码 " + code + "）。右键托盘可重新启动或查看日志。");
            });
        }

        private void CheckStatusAsync()
        {
            if (_pinging || _disposed) return;
            if (_state == "starting" || _state == "stopping" || _state == "restarting") return;
            _pinging = true;
            ThreadPool.QueueUserWorkItem(delegate
            {
                bool ok = ServiceControl.PingWeb();
                PostUi(delegate
                {
                    _pinging = false;
                    if (_disposed) return;
                    if (_state == "running" && !ok)
                    {
                        _pingFails++;
                        if (_pingFails >= 2)
                        {
                            LauncherLog.Write("检测到 8070 无响应，标记为已停止");
                            _pingFails = 0;
                            _child = null;
                            SetState("stopped", null);
                        }
                    }
                    else if (ok)
                    {
                        _pingFails = 0;
                        if (_state == "stopped")
                        {
                            LauncherLog.Write("检测到外部启动的页面服务，标记为运行中");
                            SetState("running", "外部启动");
                        }
                    }
                });
            });
        }

        private void OpenOrStart()
        {
            if (_state == "running")
            {
                OpenBrowserNow();
            }
            else if (_state == "stopped")
            {
                StartAsync(true);
            }
            else
            {
                ShowBalloon("请稍等", "清影正在启动中…");
            }
        }

        private void Restart()
        {
            if (_state == "starting" || _state == "stopping" || _state == "restarting") return;
            _state = "restarting";
            _statusItem.Text = "正在重启…";
            _statusItem.Tag = StateDot("restarting");
            _tray.Text = "清影 · 正在重启…";
            _openItem.Enabled = false;
            _actionItem.Enabled = false;
            LauncherLog.Write("重启清影…");
            Thread t = new Thread(delegate()
            {
                _expectedExit = true;
                Process p = _child;
                _child = null;
                ServiceControl.KillTree(p);
                ServiceControl.StopAll(_rt);
                Thread.Sleep(400);
                _expectedExit = false;
                DoStart(true);
            });
            t.IsBackground = true;
            t.Start();
        }

        // ================= v1.7：启动器原生更新（自己下载 / 校验 / 安装 / 重启） =================

        private static void WriteLauncherCaps(string baseDir)
        {
            try
            {
                string dir = Path.Combine(baseDir, "update");
                Directory.CreateDirectory(dir);
                File.WriteAllText(Path.Combine(dir, "launcher.json"),
                    "{\"version\":\"" + AboutForm.LauncherVersion + "\",\"native_update\":true,\"full_update\":true,\"pid\":" + Process.GetCurrentProcess().Id + "}",
                    new UTF8Encoding(false));
                try { string oldx = Path.Combine(baseDir, "QYingLocal.old.exe"); if (File.Exists(oldx)) File.Delete(oldx); } catch (Exception) { }
            }
            catch (Exception) { }
        }

        private void WriteUpdateState(string phase, int percent, string ver, string message)
        {
            try
            {
                string dir = Path.Combine(_rt.BaseDir, "update");
                Directory.CreateDirectory(dir);
                string msg = (message ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"");
                string json = "{\"phase\":\"" + phase + "\",\"percent\":" + percent + ",\"version\":\"" + (ver ?? "") +
                              "\",\"message\":\"" + msg + "\",\"at\":" + (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds + "}";
                string tmp = Path.Combine(dir, "state.json.tmp");
                File.WriteAllText(tmp, json, new UTF8Encoding(false));
                if (File.Exists(Path.Combine(dir, "state.json"))) File.Delete(Path.Combine(dir, "state.json"));
                File.Move(tmp, Path.Combine(dir, "state.json"));
            }
            catch (Exception) { }
        }

        private static string HttpGetText(string url, int timeoutMs, out int status)
        {
            status = 0;
            try
            {
                System.Net.ServicePointManager.SecurityProtocol = (System.Net.SecurityProtocolType)3072;
                System.Net.HttpWebRequest req = (System.Net.HttpWebRequest)System.Net.WebRequest.Create(url);
                req.UserAgent = "QYingLocal/1.7";
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
                using (System.Net.HttpWebResponse resp = (System.Net.HttpWebResponse)req.GetResponse())
                using (Stream s = resp.GetResponseStream())
                using (StreamReader r = new StreamReader(s, Encoding.UTF8))
                {
                    status = (int)resp.StatusCode;
                    return r.ReadToEnd();
                }
            }
            catch (System.Net.WebException we)
            {
                System.Net.HttpWebResponse wr = we.Response as System.Net.HttpWebResponse;
                if (wr != null) status = (int)wr.StatusCode;
                return null;
            }
            catch (Exception) { return null; }
        }

        /// <summary>v1.9：可指定 Accept 的 GET（GitHub contents API 用 application/vnd.github.raw 直接返回文件内容）</summary>
        private static string HttpGetTextAccept(string url, string accept, int timeoutMs, out int status)
        {
            status = 0;
            try
            {
                System.Net.ServicePointManager.SecurityProtocol = (System.Net.SecurityProtocolType)3072;
                System.Net.HttpWebRequest req = (System.Net.HttpWebRequest)System.Net.WebRequest.Create(url);
                req.UserAgent = "QYingLocal/1.9";
                if (!string.IsNullOrEmpty(accept)) req.Accept = accept;
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
                using (System.Net.HttpWebResponse resp = (System.Net.HttpWebResponse)req.GetResponse())
                using (Stream s = resp.GetResponseStream())
                using (StreamReader r = new StreamReader(s, Encoding.UTF8))
                {
                    status = (int)resp.StatusCode;
                    return r.ReadToEnd();
                }
            }
            catch (System.Net.WebException we)
            {
                System.Net.HttpWebResponse wr = we.Response as System.Net.HttpWebResponse;
                if (wr != null) status = (int)wr.StatusCode;
                return null;
            }
            catch (Exception) { return null; }
        }

        private static string JsonStr(string json, string key)
        {
            if (json == null) return null;
            System.Text.RegularExpressions.Match m = System.Text.RegularExpressions.Regex.Match(
                json, "\"" + System.Text.RegularExpressions.Regex.Escape(key) + "\"\\s*:\\s*\"([^\"]*)\"");
            return m.Success ? m.Groups[1].Value : null;
        }

        private static int JsonNum(string json, string key)
        {
            if (json == null) return 0;
            System.Text.RegularExpressions.Match m = System.Text.RegularExpressions.Regex.Match(
                json, "\"" + System.Text.RegularExpressions.Regex.Escape(key) + "\"\\s*:\\s*(\\d+)");
            int v = 0;
            return (m.Success && int.TryParse(m.Groups[1].Value, out v)) ? v : 0;
        }

        private static int CompareVer(string a, string b)
        {
            string[] pa = (a ?? "").Trim().Split('.');
            string[] pb = (b ?? "").Trim().Split('.');
            int n = Math.Max(pa.Length, pb.Length);
            for (int i = 0; i < n; i++)
            {
                int x = 0, y = 0;
                if (i < pa.Length) int.TryParse(pa[i], out x);
                if (i < pb.Length) int.TryParse(pb[i], out y);
                if (x != y) return x < y ? -1 : 1;
            }
            return 0;
        }

        private static System.Net.IWebProxy ReadProxy(string baseDir)
        {
            try
            {
                string[] cands = new string[] { Path.Combine(baseDir, @"vendor-media-parser\.env"), Path.Combine(baseDir, ".env") };
                foreach (string p in cands)
                {
                    if (!File.Exists(p)) continue;
                    foreach (string line in File.ReadAllLines(p, Encoding.UTF8))
                    {
                        string t = line.Trim();
                        if (t.Length == 0 || t.StartsWith("#")) continue;
                        int i = t.IndexOf('=');
                        if (i <= 0) continue;
                        string k = t.Substring(0, i).Trim().ToUpperInvariant();
                        if (k == "QINGYING_PROXY" || k == "HTTPS_PROXY" || k == "ALL_PROXY")
                        {
                            string v = t.Substring(i + 1).Trim().Trim('"').Trim('\'');
                            if (v.Length > 0) return new System.Net.WebProxy(v);
                        }
                    }
                }
            }
            catch (Exception) { }
            return null;
        }

        private static string Sha256File(string path)
        {
            using (System.Security.Cryptography.SHA256 sha = System.Security.Cryptography.SHA256.Create())
            using (FileStream fs = File.OpenRead(path))
            {
                byte[] h = sha.ComputeHash(fs);
                StringBuilder sb = new StringBuilder(64);
                foreach (byte x in h) sb.Append(x.ToString("x2"));
                return sb.ToString();
            }
        }

        private delegate void DownloadProgress(int percent, long got, long total);

        private static bool DownloadPatch(string url, string dest, System.Net.IWebProxy proxy, DownloadProgress progress)
        {
            try
            {
                System.Net.ServicePointManager.SecurityProtocol = (System.Net.SecurityProtocolType)3072;
                System.Net.HttpWebRequest req = (System.Net.HttpWebRequest)System.Net.WebRequest.Create(url);
                req.UserAgent = "QYingLocal/1.7";
                req.Timeout = 30000;
                req.ReadWriteTimeout = 30000;
                if (proxy != null) req.Proxy = proxy;
                using (System.Net.HttpWebResponse resp = (System.Net.HttpWebResponse)req.GetResponse())
                using (Stream s = resp.GetResponseStream())
                using (FileStream fs = new FileStream(dest, FileMode.Create, FileAccess.Write))
                {
                    long total = resp.ContentLength;
                    byte[] buf = new byte[64 * 1024];
                    int n; long got = 0; int last = -1;
                    while ((n = s.Read(buf, 0, buf.Length)) > 0)
                    {
                        fs.Write(buf, 0, n);
                        got += n;
                        int pct = total > 0 ? (int)(got * 100 / total) : 0;
                        if (pct != last)
                        {
                            last = pct;
                            if (progress != null) progress(pct, got, total);
                        }
                    }
                }
                return true;
            }
            catch (Exception ex)
            {
                LauncherLog.Write("补丁下载失败: " + ex.Message);
                return false;
            }
        }

        private static bool VerifyPatchFiles(string stage, string pjson)
        {
            System.Text.RegularExpressions.MatchCollection ms = System.Text.RegularExpressions.Regex.Matches(
                pjson, "\"path\"\\s*:\\s*\"([^\"]+)\"[\\s\\S]*?\"sha256\"\\s*:\\s*\"([0-9a-f]{64})\"");
            if (ms.Count == 0) return false;
            foreach (System.Text.RegularExpressions.Match m in ms)
            {
                string full = Path.Combine(stage, m.Groups[1].Value.Replace('/', '\\'));
                if (!File.Exists(full)) return false;
                if (Sha256File(full) != m.Groups[2].Value.ToLowerInvariant()) return false;
            }
            return true;
        }

        private void TryDeletePath(string path)
        {
            try { if (File.Exists(path)) File.Delete(path); } catch (Exception) { }
            try { if (Directory.Exists(path)) Directory.Delete(path, true); } catch (Exception) { }
        }

        private void UpdShow(string phase, int percent, string message)
        {
            WriteUpdateState(phase, percent, _targetVer, message);
            UpdForm f = _updForm;
            if (f != null && !f.IsDisposed) f.SetPhase(phase, percent, message);
        }

        private void CloseUpdLater(int ms)
        {
            Thread t = new Thread(delegate()
            {
                try { Thread.Sleep(ms); } catch (Exception) { }
                PostUi(delegate { if (_updForm != null && !_updForm.IsDisposed) _updForm.Close(); });
            });
            t.IsBackground = true;
            t.Start();
        }

        private void FailUpdate(string msg)
        {
            LauncherLog.Write("更新未完成: " + msg);
            UpdShow("failed", -1, msg);
            CloseUpdLater(4000);
        }

        /// <summary>v1.7：收到页面事件或点了托盘「检查更新…」→ 打开更新窗口，由启动器自己完成下载 / 校验 / 安装 / 重启</summary>
        private void ApplyUpdateAndRestart()
        {
            if (_nativeBusy) return;
            if (_state == "starting" || _state == "stopping" || _state == "restarting" || _state == "updating") return;
            _nativeBusy = true;
            try
            {
                if (_updForm == null || _updForm.IsDisposed) _updForm = new UpdForm();
                _updForm.SetPhase("check", -1, "正在读取更新源…");
                _updForm.Show();
                _updForm.BringToFront();
            }
            catch (Exception) { }
            LauncherLog.Write("开始检查更新（启动器原生）");
            Thread t = new Thread(RunNativeUpdate);
            t.IsBackground = true;
            t.Start();
        }

        private void RunNativeUpdate()
        {
            string baseDir = _rt.BaseDir;
            string upd = Path.Combine(baseDir, "update");
            string stage = Path.Combine(upd, "stage");
            string zip = Path.Combine(upd, "patch.zip");
            try { Directory.CreateDirectory(upd); } catch (Exception) { }
            try
            {
                UpdShow("check", -1, "正在读取更新源…");
                string urlSrc = Environment.GetEnvironmentVariable("QINGYING_UPDATE_URL");
                if (string.IsNullOrEmpty(urlSrc)) urlSrc = DefaultUpdateUrl;
                int code0;
                string vjson = HttpGetText(urlSrc, 12000, out code0);
                if (vjson == null) { FailUpdate("连不上更新源（HTTP " + code0 + "），检查网络或代理后再试。"); return; }
                string latest = JsonStr(vjson, "version") ?? "";
                int pingCode;
                string ping = HttpGetText("http://127.0.0.1:8070/api/ping", 4000, out pingCode);
                string cur = ping != null ? (JsonStr(ping, "version") ?? "") : "";
                // v1.9：raw CDN 可能缓存旧 version.json；若 raw 的版本不比当前新，再问 GitHub API（不走 raw 缓存），取更高的
                if (urlSrc.IndexOf("RintoTan/QYing-Local") >= 0 && cur.Length > 0 && CompareVer(latest, cur) <= 0)
                {
                    int codeA;
                    string vjson2 = HttpGetTextAccept("https://api.github.com/repos/RintoTan/QYing-Local/contents/version.json",
                        "application/vnd.github.raw", 12000, out codeA);
                    if (vjson2 != null)
                    {
                        string latest2 = JsonStr(vjson2, "version") ?? "";
                        if (latest2.Length > 0 && CompareVer(latest2, latest) > 0) { vjson = vjson2; latest = latest2; }
                    }
                }
                _targetVer = latest;
                if (latest.Length == 0) { FailUpdate("更新源内容格式不对（缺少 version）。"); return; }
                if (cur.Length == 0) { FailUpdate("页面服务没有响应，无法确定当前版本，先等清影启动完成再试。"); return; }
                if (CompareVer(latest, cur) <= 0)
                {
                    UpdShow("done", 100, "已是最新版本 v" + cur);
                    CloseUpdLater(1600);
                    return;
                }
                // v1.8：先在多基线 patches[] 里找 from == 当前版本；找不到再用顶层 patch
                string pblock = "";
                int ai = vjson.IndexOf("\"patches\"");
                if (ai >= 0)
                {
                    int ab = vjson.IndexOf('[', ai);
                    int ae = ab >= 0 ? vjson.IndexOf(']', ab) : -1;
                    if (ab > 0 && ae > ab)
                    {
                        string arr = vjson.Substring(ab, ae - ab + 1);
                        foreach (System.Text.RegularExpressions.Match mm in System.Text.RegularExpressions.Regex.Matches(arr, "\\{[^{}]*\\}"))
                        {
                            if ((JsonStr(mm.Value, "from") ?? "") == cur) { pblock = mm.Value; break; }
                        }
                    }
                }
                if (pblock.Length == 0)
                {
                    int pi = vjson.IndexOf("\"patch\":");
                    pblock = pi >= 0 ? vjson.Substring(pi) : "";
                }
                string purl = JsonStr(pblock, "url") ?? "";
                string psha = (JsonStr(pblock, "sha256") ?? "").ToLowerInvariant();
                string pfrom = JsonStr(pblock, "from") ?? "";
                if (purl.Length == 0 || psha.Length != 64 || pfrom != cur)
                {
                    // v1.12 全量模式：落后超过 5 个版本 / 跨大版本 / require_full / runtime 变了 / 启动器太旧
                    // → 更新清单没有匹配本版本的补丁，改为下载完整包替换（保留登录态、cookies、下载记录、缓存）
                    int zi = vjson.IndexOf("\"zip\"");
                    string zblock = zi >= 0 ? vjson.Substring(zi) : "";
                    string zurl = JsonStr(zblock, "url") ?? "";
                    string zsha = (JsonStr(zblock, "sha256") ?? "").ToLowerInvariant();
                    if (zurl.Length == 0 || zsha.Length != 64)
                    {
                        FailUpdate("v" + latest + " 需要完整包更新，但更新清单缺少完整包地址或校验值；请到页面「更新与诊断」点「前往下载」。");
                        return;
                    }
                    System.Net.IWebProxy zproxy = ReadProxy(baseDir);
                    string zfile = Path.Combine(upd, "full.zip");
                    string zdir = Path.Combine(upd, "full");
                    long zmb = JsonNum(zblock, "size");
                    string zsizeTxt = zmb > 0 ? ("约 " + Math.Max(1, zmb / 1048576) + " MB") : "完整包";
                    UpdShow("download", 0, "该版本需完整包更新：正在下载 v" + latest + "（" + zsizeTxt + "）…");
                    if (!DownloadPatch(zurl, zfile, zproxy, delegate(int pct, long got, long total)
                        {
                            long tot = total > 0 ? total : got;
                            UpdShow("download", pct, "正在下载完整包 " + pct + "%（" + (got / 1048576) + " / " + (tot / 1048576) + " MB）");
                        }))
                    {
                        FailUpdate("完整包下载失败：检查网络 / 代理后重试。");
                        return;
                    }
                    UpdShow("verify", 100, "正在校验完整包 sha256…");
                    if (Sha256File(zfile) != zsha) { TryDeletePath(zfile); FailUpdate("完整包校验不通过（sha256 不一致），已丢弃。"); return; }
                    TryDeletePath(zdir);
                    Directory.CreateDirectory(zdir);
                    System.IO.Compression.ZipFile.ExtractToDirectory(zfile, zdir);
                    // 完整包可能是「根目录直接放文件」也可能是「清影-Windows-免安装/…」带一层顶层文件夹
                    string zroot = zdir;
                    if (!File.Exists(Path.Combine(zdir, "qingying_web.py")))
                    {
                        foreach (string sd in Directory.GetDirectories(zdir))
                        {
                            if (File.Exists(Path.Combine(sd, "qingying_web.py"))) { zroot = sd; break; }
                        }
                    }
                    if (!File.Exists(Path.Combine(zroot, "qingying_web.py")) || !File.Exists(Path.Combine(zroot, @"static\index.html")))
                    {
                        TryDeletePath(zdir);
                        TryDeletePath(zfile);
                        FailUpdate("完整包结构不对（缺少 qingying_web.py / static），已放弃，原版本不受影响。");
                        return;
                    }
                    UpdShow("stop", 100, "正在停止清影服务…");
                    try
                    {
                        _expectedExit = true;
                        Process pz = _child; _child = null;
                        ServiceControl.KillTree(pz);
                    }
                    catch (Exception) { }
                    ServiceControl.StopAll(_rt);
                    Thread.Sleep(700);
                    _expectedExit = false;
                    UpdShow("apply", 100, "正在替换为 v" + latest + " 的程序文件（保留登录态与下载记录）…");
                    bool fullOk = false;
                    try { fullOk = PatchApplier.ApplyFull(baseDir, zroot, null, true); }
                    catch (Exception zex1) { LauncherLog.Write("完整包替换异常: " + zex1.Message); }
                    if (!fullOk)
                    {
                        PatchApplier.Restore(baseDir, Path.Combine(upd, "backup"), null);
                        DoStart(true);
                        FailUpdate("完整包安装失败，已恢复原版本并重新启动（详见启动器日志）。");
                        return;
                    }
                    UpdShow("start", 100, "正在启动 v" + latest + "…");
                    DoStart(true);
                    bool zHealthy = false;
                    for (int zi2 = 0; zi2 < 25; zi2++)
                    {
                        Thread.Sleep(1000);
                        int zc; string zpj = HttpGetText("http://127.0.0.1:8070/api/ping", 2500, out zc);
                        if (zpj != null && (JsonStr(zpj, "version") ?? "") == latest) { zHealthy = true; break; }
                    }
                    if (!zHealthy)
                    {
                        LauncherLog.Write("完整包更新后自检失败，回滚");
                        UpdShow("rollback", 100, "新版本没有正常启动，正在回滚到 v" + cur + "…");
                        try { ServiceControl.KillTree(_child); } catch (Exception) { }
                        try { ServiceControl.StopAll(_rt); } catch (Exception) { }
                        PatchApplier.Restore(baseDir, Path.Combine(upd, "backup"), null);
                        DoStart(true);
                        FailUpdate("v" + latest + " 启动失败，已回滚到 v" + cur + "（详见启动器日志）。");
                        return;
                    }
                    bool zExeNote = false;
                    string zStaged = PatchApplier.StagedExe;
                    if (!string.IsNullOrEmpty(zStaged) && File.Exists(zStaged))
                    {
                        try
                        {
                            string zCurExe = System.Reflection.Assembly.GetExecutingAssembly().Location;
                            string zOldExe = Path.Combine(baseDir, "QYingLocal.old.exe");
                            TryDeletePath(zOldExe);
                            File.Move(zCurExe, zOldExe);
                            File.Move(zStaged, zCurExe);
                            LauncherLog.Write("启动器已替换为新版，重新拉起");
                            UpdShow("restart", 100, "启动器已更新，正在重新载入…");
                            ProcessStartInfo zpsi = new ProcessStartInfo("cmd.exe", "/c timeout /t 2 >nul & start \"\" \"" + zCurExe + "\" --no-browser");
                            zpsi.CreateNoWindow = true;
                            zpsi.UseShellExecute = false;
                            zpsi.WindowStyle = ProcessWindowStyle.Hidden;
                            Process.Start(zpsi);
                            Thread.Sleep(400);
                            PostUi(delegate { try { _tray.Visible = false; if (_updForm != null && !_updForm.IsDisposed) _updForm.Close(); } catch (Exception) { } Application.Exit(); });
                            return;
                        }
                        catch (Exception zex2) { LauncherLog.Write("替换启动器失败（保留旧启动器）: " + zex2.Message); zExeNote = true; }
                    }
                    TryDeletePath(Path.Combine(upd, "backup"));
                    TryDeletePath(zdir);
                    TryDeletePath(zfile);
                    TryDeletePath(Path.Combine(upd, "pending.txt"));
                    TryDeletePath(Path.Combine(upd, "pending.json"));
                    LauncherLog.Write("已全量更新到 v" + latest);
                    UpdShow("done", 100, "已更新到 v" + latest + (zExeNote ? "（启动器仍是旧版）" : ""));
                    CloseUpdLater(2600);
                    return;
                }
                System.Net.IWebProxy proxy = ReadProxy(baseDir);
                UpdShow("download", 0, "正在下载 v" + latest + " 的增量补丁…");
                if (!DownloadPatch(purl, zip, proxy, delegate(int pct, long got, long total)
                    {
                        long tot = total > 0 ? total : got;
                        UpdShow("download", pct, "正在下载补丁 " + pct + "%（" + (got / 1024) + " / " + (tot / 1024) + " KB）");
                    }))
                {
                    FailUpdate("补丁下载失败：检查网络 / 代理后重试。");
                    return;
                }
                UpdShow("verify", 100, "正在校验 sha256…");
                if (Sha256File(zip) != psha) { TryDeletePath(zip); FailUpdate("补丁校验不通过（sha256 不一致），已丢弃。"); return; }
                TryDeletePath(stage);
                Directory.CreateDirectory(stage);
                System.IO.Compression.ZipFile.ExtractToDirectory(zip, stage);
                string pjson = File.ReadAllText(Path.Combine(stage, "patch.json"), Encoding.UTF8);
                if ((JsonStr(pjson, "version") ?? "") != latest || (JsonStr(pjson, "from") ?? "") != cur)
                {
                    TryDeletePath(stage); FailUpdate("补丁清单版本不匹配，已丢弃。"); return;
                }
                UpdShow("verify", 100, "正在校验补丁里的文件…");
                if (!VerifyPatchFiles(stage, pjson)) { TryDeletePath(stage); FailUpdate("补丁内有文件校验失败，已丢弃。"); return; }
                TryDeletePath(Path.Combine(stage, "patch.json"));

                UpdShow("stop", 100, "正在停止清影服务…");
                try
                {
                    _expectedExit = true;
                    Process p = _child; _child = null;
                    ServiceControl.KillTree(p);
                }
                catch (Exception) { }
                ServiceControl.StopAll(_rt);
                Thread.Sleep(700);
                _expectedExit = false;

                UpdShow("apply", 100, "正在安装 v" + latest + "…");
                bool ok = false;
                try { ok = PatchApplier.Apply(baseDir, stage, null, true); }
                catch (Exception ex) { LauncherLog.Write("应用补丁异常: " + ex.Message); }
                if (!ok)
                {
                    PatchApplier.Restore(baseDir, Path.Combine(upd, "backup"), null);
                    DoStart(true);
                    FailUpdate("安装失败，已恢复原版本并重新启动（详见启动器日志）。");
                    return;
                }
                UpdShow("start", 100, "正在启动 v" + latest + "…");
                DoStart(true);
                bool healthy = false;
                for (int i = 0; i < 20; i++)
                {
                    Thread.Sleep(1000);
                    int c2;
                    string pj = HttpGetText("http://127.0.0.1:8070/api/ping", 2500, out c2);
                    if (pj != null && (JsonStr(pj, "version") ?? "") == latest) { healthy = true; break; }
                }
                if (!healthy)
                {
                    LauncherLog.Write("新版本启动自检失败，回滚到 v" + cur);
                    UpdShow("rollback", 100, "新版本没有正常启动，正在回滚到 v" + cur + "…");
                    try { ServiceControl.KillTree(_child); } catch (Exception) { }
                    try { ServiceControl.StopAll(_rt); } catch (Exception) { }
                    PatchApplier.Restore(baseDir, Path.Combine(upd, "backup"), null);
                    DoStart(true);
                    FailUpdate("v" + latest + " 启动失败，已回滚到 v" + cur + "（详见启动器日志）。");
                    return;
                }
                // v1.8：新版本自检通过 → 若补丁带了新启动器，改名让位 + 写入新 exe + 延迟拉起新启动器
                bool exeNote = false;
                string stagedExe = PatchApplier.StagedExe;
                if (!string.IsNullOrEmpty(stagedExe) && File.Exists(stagedExe))
                {
                    try
                    {
                        string curExe = System.Reflection.Assembly.GetExecutingAssembly().Location;
                        string oldExe = Path.Combine(baseDir, "QYingLocal.old.exe");
                        TryDeletePath(oldExe);
                        File.Move(curExe, oldExe);
                        File.Move(stagedExe, curExe);
                        LauncherLog.Write("启动器已替换为新版，重新拉起");
                        UpdShow("restart", 100, "启动器已更新，正在重新载入…");
                        ProcessStartInfo psi = new ProcessStartInfo("cmd.exe", "/c timeout /t 2 >nul & start \"\" \"" + curExe + "\" --no-browser");
                        psi.CreateNoWindow = true;
                        psi.UseShellExecute = false;
                        psi.WindowStyle = ProcessWindowStyle.Hidden;
                        Process.Start(psi);
                        Thread.Sleep(400);
                        PostUi(delegate { try { _tray.Visible = false; if (_updForm != null && !_updForm.IsDisposed) _updForm.Close(); } catch (Exception) { } Application.Exit(); });
                        return;
                    }
                    catch (Exception ex2)
                    {
                        LauncherLog.Write("替换启动器失败（继续使用旧启动器）: " + ex2.Message);
                        exeNote = true;
                    }
                }
                TryDeletePath(Path.Combine(upd, "backup"));
                TryDeletePath(Path.Combine(upd, "pending.txt"));
                TryDeletePath(Path.Combine(upd, "pending.json"));
                TryDeletePath(Path.Combine(upd, "patch.zip"));
                LauncherLog.Write("已更新到 v" + latest);
                UpdShow("done", 100, "已更新到 v" + latest + (exeNote ? "（启动器仍是旧版）" : ""));
                CloseUpdLater(2200);
            }
            catch (Exception ex)
            {
                LauncherLog.Write("更新异常: " + ex);
                FailUpdate("更新出错：" + ex.Message);
            }
            finally
            {
                _nativeBusy = false;
            }
        }

        private void StopAndExit()
        {
            if (_stopRequested) return;
            _stopRequested = true;
            PostUi(delegate { SetState("stopping", null); });
            Thread t = new Thread(delegate()
            {
                _expectedExit = true;
                Process p = _child;
                _child = null;
                ServiceControl.KillTree(p);
                ServiceControl.StopAll(_rt);
                LauncherLog.Write("已停止并退出");
                PostUi(delegate
                {
                    _disposed = true;
                    try { if (_timer != null) _timer.Stop(); } catch (Exception) { }
                    try { if (_tray != null) _tray.Visible = false; } catch (Exception) { }
                    ExitThread();
                });
            });
            t.IsBackground = true;
            t.Start();
        }

        private void OpenBrowserNow()
        {
            OpenUrl(Url, "打开清影");
        }

        private void OpenExtPage()
        {
            OpenUrl(Url + "/#ext", "浏览器扩展");
        }

        private void OpenUrl(string url, string what)
        {
            if (!ServiceControl.PingWeb())
            {
                ShowBalloon("清影还没就绪", "服务还没起来，等几秒再点「" + what + "」。");
                return;
            }
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo(url);
                psi.UseShellExecute = true;
                Process.Start(psi);
                LauncherLog.Write("已打开浏览器 " + url);
            }
            catch (Exception ex)
            {
                LauncherLog.Write("打开浏览器失败: " + ex.Message);
                ShowBalloon("请手动打开", "浏览器没能自动打开，请访问 " + url);
            }
        }

        private void ShowBalloon(string title, string text)
        {
            if (_balloonShown && title == "清影已启动") return;
            if (title == "清影已启动") _balloonShown = true;
            try
            {
                if (_tray != null) _tray.ShowBalloonTip(3500, title, text, ToolTipIcon.Info);
            }
            catch (Exception) { }
        }

        private void OpenLog()
        {
            // v1.13：不再跳记事本，改为启动器内置日志窗口（启动器 / web.log / parser.log，1.5 秒自动刷新）
            try
            {
                if (!File.Exists(LauncherLog.PathName)) LauncherLog.Write("（打开日志时文件尚不存在，自动创建）");
                string baseDir = _rt != null ? _rt.BaseDir : AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
                string[] names = new string[] { "启动器 launcher.log", "页面 web.log", "解析 parser.log" };
                string[] paths = new string[] { LauncherLog.PathName, Path.Combine(baseDir, "web.log"), Path.Combine(baseDir, "parser.log") };
                using (LogForm f = new LogForm(names, paths, Title))
                {
                    f.ShowDialog(_ui);
                }
            }
            catch (Exception ex)
            {
                MessageBox.Show(_ui, "打开日志失败：" + ex.Message + "\n" + LauncherLog.PathName,
                    Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private void ShowAbout()
        {
            string state = "已停止";
            if (_state == "running") state = "运行中";
            else if (_state == "starting") state = "正在启动";
            else if (_state == "restarting") state = "正在重启";
            else if (_state == "stopping") state = "正在停止";
            string appVer = WebInfo.Version();
            // 关于窗口打开期间由它自己读时钟主题，和托盘菜单各自按当时的系统深浅色
            using (AboutForm f = new AboutForm(_rt, state, appVer,
                delegate { OpenUrl(Url, "打开清影"); },
                delegate { OpenLog(); },
                delegate
                {
                    if (_state == "running") Restart();
                    else if (_state == "stopped") StartAsync(true);
                    else ShowBalloon("请稍等", "清影正在启动或重启中…");
                }))
            {
                f.ShowDialog(_ui);
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                _disposed = true;
                try { if (_openReg != null) _openReg.Unregister(null); } catch (Exception) { }
                try { if (_stopReg != null) _stopReg.Unregister(null); } catch (Exception) { }
                try { if (_timer != null) _timer.Dispose(); } catch (Exception) { }
                try { if (_tray != null) { _tray.Visible = false; _tray.Dispose(); } } catch (Exception) { }
                try { if (_menu != null) _menu.Dispose(); } catch (Exception) { }
                try { if (_fontItem != null) _fontItem.Dispose(); } catch (Exception) { }
                try { if (_fontBold != null) _fontBold.Dispose(); } catch (Exception) { }
                try { if (_fontStatus != null) _fontStatus.Dispose(); } catch (Exception) { }
                try { if (_icon != null) _icon.Dispose(); } catch (Exception) { }
                try { if (_iconStream != null) _iconStream.Dispose(); } catch (Exception) { }
                try { if (_ui != null) _ui.Dispose(); } catch (Exception) { }
            }
            base.Dispose(disposing);
        }
    }

    // v1.13：启动器内置日志窗口（替代记事本）。只读、自动滚动到底部，每 1.5 秒追读新增内容。
    internal sealed class LogForm : Form
    {
        private readonly string[] _names;
        private readonly string[] _paths;
        private ComboBox _pick;
        private TextBox _box;
        private System.Windows.Forms.Timer _timer;
        private long _pos;

        public LogForm(string[] names, string[] paths, string appTitle)
        {
            _names = names;
            _paths = paths;
            Text = appTitle + " · 日志";
            Font = new Font("Microsoft YaHei UI", 9F);
            ClientSize = new Size(860, 580);
            MinimumSize = new Size(600, 380);
            StartPosition = FormStartPosition.CenterParent;
            ShowInTaskbar = false;
            MinimizeBox = false;

            Panel top = new Panel();
            top.Dock = DockStyle.Top;
            top.Height = 44;
            _pick = new ComboBox();
            _pick.DropDownStyle = ComboBoxStyle.DropDownList;
            _pick.Items.AddRange(_names);
            _pick.SelectedIndex = 0;
            _pick.Location = new Point(12, 10);
            _pick.Width = 230;
            _pick.SelectedIndexChanged += delegate { ReloadAll(); };
            Button btnRefresh = new Button();
            btnRefresh.Text = "刷新";
            btnRefresh.Location = new Point(252, 8);
            btnRefresh.Size = new Size(72, 28);
            btnRefresh.FlatStyle = FlatStyle.System;
            btnRefresh.Click += delegate { ReloadAll(); };
            Button btnOpen = new Button();
            btnOpen.Text = "在文件夹中显示";
            btnOpen.Location = new Point(332, 8);
            btnOpen.Size = new Size(132, 28);
            btnOpen.FlatStyle = FlatStyle.System;
            btnOpen.Click += delegate
            {
                try
                {
                    string p = _paths[_pick.SelectedIndex];
                    if (File.Exists(p)) Process.Start("explorer.exe", "/select,\"" + p + "\"");
                    else Process.Start("explorer.exe", Path.GetDirectoryName(p));
                }
                catch (Exception) { }
            };
            Label hint = new Label();
            hint.Text = "每 1.5 秒自动刷新 · 只显示末尾 200 KB";
            hint.AutoSize = true;
            hint.ForeColor = Color.FromArgb(130, 132, 138);
            hint.Location = new Point(478, 14);
            top.Controls.Add(_pick);
            top.Controls.Add(btnRefresh);
            top.Controls.Add(btnOpen);
            top.Controls.Add(hint);

            _box = new TextBox();
            _box.Multiline = true;
            _box.ReadOnly = true;
            _box.WordWrap = false;
            _box.ScrollBars = ScrollBars.Both;
            _box.Dock = DockStyle.Fill;
            _box.BorderStyle = BorderStyle.None;
            _box.Font = new Font("Consolas", 9.5F);
            _box.BackColor = Color.FromArgb(250, 249, 246);
            _box.ForeColor = Color.FromArgb(24, 25, 29);

            Controls.Add(_box);
            Controls.Add(top);

            Shown += delegate
            {
                ReloadAll();
                _timer = new System.Windows.Forms.Timer();
                _timer.Interval = 1500;
                _timer.Tick += delegate { Tail(); };
                _timer.Start();
            };
            FormClosed += delegate
            {
                if (_timer != null) { _timer.Stop(); _timer.Dispose(); _timer = null; }
            };
        }

        private void ReloadAll()
        {
            try
            {
                string p = _paths[_pick.SelectedIndex];
                _box.Text = ReadTail(p, 200000);
                _pos = File.Exists(p) ? new FileInfo(p).Length : 0;
                _box.SelectionStart = _box.TextLength;
                _box.ScrollToCaret();
            }
            catch (Exception ex)
            {
                _box.Text = "（读取日志失败：" + ex.Message + "）";
            }
        }

        private void Tail()
        {
            try
            {
                string p = _paths[_pick.SelectedIndex];
                if (!File.Exists(p)) return;
                long len = new FileInfo(p).Length;
                if (len < _pos) { ReloadAll(); return; }
                if (len == _pos) return;
                using (FileStream fs = new FileStream(p, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    fs.Seek(_pos, SeekOrigin.Begin);
                    using (StreamReader sr = new StreamReader(fs, Encoding.UTF8))
                    {
                        string add = sr.ReadToEnd();
                        _pos = fs.Position;
                        if (add.Length > 0)
                        {
                            _box.AppendText(add);
                            _box.SelectionStart = _box.TextLength;
                            _box.ScrollToCaret();
                        }
                    }
                }
            }
            catch (Exception) { }
        }

        private static string ReadTail(string path, int maxChars)
        {
            if (!File.Exists(path)) return "（暂无日志：" + path + "）";
            using (FileStream fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            {
                long len = fs.Length;
                long start = len > maxChars ? len - maxChars : 0;
                fs.Seek(start, SeekOrigin.Begin);
                using (StreamReader sr = new StreamReader(fs, Encoding.UTF8))
                {
                    string s = sr.ReadToEnd();
                    return s.Length == 0 ? "（日志为空）" : s;
                }
            }
        }
    }
}
