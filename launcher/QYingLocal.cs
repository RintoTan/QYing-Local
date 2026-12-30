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
using System.Globalization;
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

        // WIN-05F-I F5-NEW-1：单实例互斥锁句柄（由 UI 主线程持有；自替换时须由同一线程 ReleaseMutex + Dispose 完成移交）
        internal static Mutex InstanceMutex;

        internal static bool ReleaseInstanceLock()
        {
            try
            {
                Mutex m = InstanceMutex;
                if (m == null) return false;
                InstanceMutex = null;
                m.ReleaseMutex();
                m.Dispose();
                return true;
            }
            catch (Exception ex)
            {
                try { LauncherLog.Write("释放单实例锁失败: " + ex.Message); } catch (Exception) { }
                return false;
            }
        }

        // WIN-05F-I F5-NEW-2：从遗留备份（QYingLocal.old.exe / QYingLocal.prev.exe）启动时，
        // 若主 exe 缺失或明显不可用（<64KB，损坏/半截文件），先恢复主 exe 再拉起；幂等，正常启动不触发。
        private static bool TryHealFromBackup()
        {
            try
            {
                string self = System.Reflection.Assembly.GetExecutingAssembly().Location;
                string name = Path.GetFileName(self) ?? "";
                string low = name.ToLowerInvariant();
                if (low != "qyinglocal.old.exe" && low != "qyinglocal.prev.exe") return false;
                string dir = Path.GetDirectoryName(self);
                if (string.IsNullOrEmpty(dir)) return false;
                string main = Path.Combine(dir, "QYingLocal.exe");
                bool mainBad = !File.Exists(main) || (new FileInfo(main).Length < 65536);
                if (!mainBad) return false;
                if (new FileInfo(self).Length < 65536) return false;
                string moved = "";
                try
                {
                    if (File.Exists(main))
                    {
                        moved = main + ".bad-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
                        File.Move(main, moved);
                    }
                }
                catch (Exception ex)
                {
                    try { File.AppendAllText(Path.Combine(dir, "launcher.log"), DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  启动前恢复失败：无法移走异常主启动器（保留现场）: " + ex.Message + "\r\n", Encoding.UTF8); } catch (Exception) { }
                    return false;
                }
                File.Copy(self, main, true);
                try { File.AppendAllText(Path.Combine(dir, "launcher.log"), DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  启动前恢复：已从 " + name + " 恢复主启动器" + (moved.Length > 0 ? "（异常文件移走为 " + Path.GetFileName(moved) + "）" : "") + "\r\n", Encoding.UTF8); } catch (Exception) { }
                ProcessStartInfo psi = new ProcessStartInfo(main, "--no-browser");
                psi.WorkingDirectory = dir;
                psi.UseShellExecute = false;
                Process.Start(psi);
                return true;
            }
            catch (Exception ex)
            {
                try { LauncherLog.Write("启动前恢复异常: " + ex.Message); } catch (Exception) { }
                return false;
            }
        }

        [STAThread]
        private static int Main(string[] args)
        {
            Dpi.Enable();
            // WIN-05F-I F5-NEW-2：若本次是从遗留备份启动且主 exe 已损坏，自愈后交给新进程，本进程直接退出
            try { if (TryHealFromBackup()) return 0; } catch (Exception) { }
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
                InstanceMutex = mutex;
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
                QyProtocol.Ensure();        // WIN-05F UI-02：注册网页离线横幅用的 qying:// 协议（HKCU）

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

    // WIN-05F UI-02（F-00R/B）：网页离线横幅的「重新启动清影」按钮用的是 qying://start（app/static/index.html:5233），
    // 而 v1.12 起启动器只删旧的 qingying(两个 ying) 注册、从未注册 qying(一个 ying)——按钮因此静默无反应。
    // 这里在启动时把 qying:// 注册到当前用户 HKCU（不需要管理员）：命令固定为「本 exe + "%1"」，
    // 协议参数只当作「打开/唤醒」信号，不做任何命令执行或路径拼接；与 macOS 启动器的 qying:// 方案保持一致。
    internal static class QyProtocol
    {
        private const string KeyPath = @"Software\Classes\qying";
        private const string CmdPath = @"Software\Classes\qying\shell\open\command";

        public static void Ensure()
        {
            try
            {
                string exe = Assembly.GetExecutingAssembly().Location;
                string cmd = "\"" + exe + "\" \"%1\"";
                bool changed = false;
                using (RegistryKey k = Registry.CurrentUser.CreateSubKey(KeyPath))
                {
                    if (k == null) return;
                    if ((k.GetValue("") as string) != "URL:清影 QYing Local 协议")
                    {
                        k.SetValue("", "URL:清影 QYing Local 协议");
                        changed = true;
                    }
                    k.SetValue("URL Protocol", "");
                }
                using (RegistryKey c = Registry.CurrentUser.CreateSubKey(CmdPath))
                {
                    if (c == null) return;
                    if ((c.GetValue("") as string) != cmd)
                    {
                        c.SetValue("", cmd);
                        changed = true;
                    }
                }
                if (changed) LauncherLog.Write("已注册 qying:// 协议（HKCU\\Software\\Classes\\qying）");
            }
            catch (Exception ex)
            {
                LauncherLog.Write("注册 qying:// 协议失败: " + ex.Message);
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
        private Bitmap _iconBmp;   // WIN-05F-J UI-03：窗口左上角品牌图标（来自内嵌 app.ico）
        // WIN-05F-N UI-04：标题带拖动（复用 AboutForm 已有的系统标题栏拖动做法）
        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();
        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam);

        public UpdForm()
        {
            _dark = Theme.IsDark();
            _t = QyMenuTheme.For(_dark);
            _s = Math.Max(1f, Math.Min(3f, Dpi.CursorScale()));
            _accent = _dark ? Color.FromArgb(255, 107, 61) : Color.FromArgb(255, 90, 42);
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.CenterScreen;
            ShowInTaskbar = true;          // WIN-05F UI-01：任务栏有按钮，才可被 Windows 正常最小化/还原
            TopMost = false;               // UI-01：不再强制置顶（避免抢焦点/闪动）
            KeyPreview = true;
            BackColor = _t.Bg;
            // UI-01：双缓冲 + 自绘，消除进度每次 Invalidate 的全窗闪烁
            SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
            DoubleBuffered = true;
            int w = (int)Math.Round(400 * _s), h = (int)Math.Round(150 * _s);
            Width = w; Height = h;
            try { Region = new Region(QyMenuRenderer.Rounded(new Rectangle(0, 0, w, h), (int)Math.Round(12 * _s))); } catch (Exception) { }
            // WIN-05F-J UI-03：窗口/任务栏/Alt+Tab 使用与主程序一致的品牌图标（内嵌 app.ico）
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
            try
            {
                using (Stream st = Assembly.GetExecutingAssembly().GetManifestResourceStream("QYingLocal.app.ico"))
                {
                    if (st != null)
                    {
                        using (Icon ic = new Icon(st, new Size((int)Math.Round(22 * _s), (int)Math.Round(22 * _s))))
                        {
                            _iconBmp = ic.ToBitmap();
                        }
                    }
                }
            }
            catch (Exception) { }
        }

        // WIN-05F UI-01：窗口右上角两个按钮（自绘）：最小化「–」、关闭「×」；关闭只隐藏，不取消更新。
        private bool _hoverMin, _hoverClose;

        private Rectangle MinRect()
        {
            int s = (int)Math.Round(30 * _s);
            return new Rectangle(Width - s * 2 - (int)(8 * _s), (int)(8 * _s), s, s);
        }

        private Rectangle CloseRect()
        {
            int s = (int)Math.Round(30 * _s);
            return new Rectangle(Width - s - (int)(8 * _s), (int)(8 * _s), s, s);
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            base.OnMouseMove(e);
            bool hMin = MinRect().Contains(e.Location), hClose = CloseRect().Contains(e.Location);
            if (hMin != _hoverMin || hClose != _hoverClose)
            {
                _hoverMin = hMin; _hoverClose = hClose;
                Cursor = (hMin || hClose) ? Cursors.Hand : Cursors.Default;
                Invalidate(new Rectangle(Width - (int)(80 * _s), 0, (int)(80 * _s), (int)(48 * _s)));
            }
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            base.OnMouseLeave(e);
            if (_hoverMin || _hoverClose) { _hoverMin = false; _hoverClose = false; Cursor = Cursors.Default; Invalidate(); }
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            base.OnMouseDown(e);
            if (e.Button != MouseButtons.Left) return;
            if (CloseRect().Contains(e.Location))
            {
                // 只隐藏窗口：更新继续跑；再次触发更新入口时会重新显示（见 ApplyUpdateAndRestart）
                Hide();
                return;
            }
            if (MinRect().Contains(e.Location))
            {
                WindowState = FormWindowState.Minimized;   // 正常最小化：任务栏点回来即可，更新不中断
                return;
            }
            // WIN-05F-N UI-04：标题带（Logo / 标题文字 / 空白区域）支持左键拖动；关闭/最小化按钮已在上方优先处理
            if (e.Y <= (int)(44 * _s))
            {
                try { ReleaseCapture(); SendMessage(Handle, 0xA1, (IntPtr)2, IntPtr.Zero); } catch (Exception) { }
                return;
            }
        }

        private void DrawChrome(Graphics g)
        {
            using (Font fb = new Font("Segoe UI Symbol", 10f * _s, FontStyle.Regular, GraphicsUnit.Pixel))
            using (SolidBrush bb = new SolidBrush(_t.SubText))
            using (SolidBrush hb = new SolidBrush(_t.Hover))
            {
                Rectangle mr = MinRect(), cr = CloseRect();
                if (_hoverMin) g.FillRectangle(hb, mr);
                if (_hoverClose) g.FillRectangle(hb, cr);
                StringFormat cf = new StringFormat();
                cf.Alignment = StringAlignment.Center;
                cf.LineAlignment = StringAlignment.Center;
                g.DrawString("–", fb, bb, new RectangleF(mr.X, mr.Y - (int)(1 * _s), mr.Width, mr.Height), cf);
                g.DrawString("✕", fb, bb, new RectangleF(cr.X, cr.Y, cr.Width, cr.Height), cf);
                cf.Dispose();
            }
        }

        public void SetPhase(string phase, int percent, string message)
        {
            if (InvokeRequired)
            {
                try { BeginInvoke(new Action<string, int, string>(SetPhase), phase, percent, message); } catch (Exception) { }
                return;
            }
            _phase = phase ?? ""; _percent = percent; _message = message ?? "";
            // WIN-05-FIX D3：失败 / 回滚时按换行后的文字高度把窗口长高，完整原因直接显示在窗口里
            try
            {
                int need;
                using (Graphics mg = CreateGraphics()) need = NeededHeight(mg);
                if (need != Height)
                {
                    Height = need;
                    Region = new Region(QyMenuRenderer.Rounded(new Rectangle(0, 0, Width, Height), (int)Math.Round(12 * _s)));
                }
            }
            catch (Exception) { }
            Invalidate();
        }

        private const int MsgMaxLines = 8;

        private bool IsFailPhase
        {
            get { return _phase == "failed" || _phase == "rollback"; }
        }

        private Font MsgFont()
        {
            return new Font("Microsoft YaHei UI", 12f * _s, FontStyle.Regular, GraphicsUnit.Pixel);
        }

        private int MsgLineHeight()
        {
            using (Font fs = MsgFont()) return Math.Max(1, (int)Math.Ceiling(fs.GetHeight()));
        }

        /// <summary>正文区高度：正常阶段单行（22 逻辑像素）；失败 / 回滚阶段用 GDI+ MeasureString 实测换行高度
        /// （与 DrawString 同一套换行引擎；TextRenderer 是 GDI 度量，行距不同会把最后一行挤成省略号），最多 8 行。</summary>
        private int MsgHeight(Graphics g)
        {
            int single = (int)(22 * _s);
            if (!IsFailPhase) return single;
            int pad = (int)Math.Round(22 * _s);
            using (Font fs = MsgFont())
            {
                SizeF sz = g.MeasureString(_message, fs, Math.Max(40, Width - pad * 2));
                int maxH = MsgLineHeight() * MsgMaxLines + 4;
                return Math.Max(single, Math.Min((int)Math.Ceiling(sz.Height) + 4, maxH));
            }
        }

        private int NeededHeight(Graphics g)
        {
            int pad = (int)Math.Round(22 * _s);
            int h = pad + (int)(34 * _s) + MsgHeight(g) + (int)(14 * _s) + (int)Math.Round(8 * _s)
                    + (int)(10 * _s) + (int)(20 * _s) + pad;
            return Math.Max((int)Math.Round(150 * _s), h);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            g.Clear(_t.Bg);
            int pad = (int)Math.Round(22 * _s);
            string title = (_phase == "done") ? "清影 · 更新完成" : (IsFailPhase ? "清影 · 更新未完成" : "清影 · 正在更新");
            int titleX = pad;
            if (_iconBmp != null)
            {
                try { g.DrawImage(_iconBmp, pad, pad - (int)(1 * _s), _iconBmp.Width, _iconBmp.Height); titleX = pad + _iconBmp.Width + (int)(8 * _s); } catch (Exception) { }
            }
            using (Font ft = new Font("Microsoft YaHei UI", 14.5f * _s, FontStyle.Bold, GraphicsUnit.Pixel))
            using (SolidBrush bt = new SolidBrush(_t.Text))
                g.DrawString(title, ft, bt, titleX, pad - (int)(2 * _s));
            int msgTop = pad + (int)(34 * _s);
            int msgH = MsgHeight(g);
            using (Font fs = MsgFont())
            using (SolidBrush bs = new SolidBrush(_t.SubText))
            using (StringFormat sf = new StringFormat())
            {
                sf.Trimming = StringTrimming.EllipsisCharacter;
                // WIN-05-FIX D3：失败阶段自动换行，完整原因显示在窗口里（超过 8 行才省略，完整文本仍在 launcher.log）
                sf.FormatFlags = IsFailPhase ? 0 : StringFormatFlags.NoWrap;
                g.DrawString(_message, fs, bs, new RectangleF(pad, msgTop, Width - pad * 2, msgH), sf);
            }
            int barY = msgTop + msgH + (int)(14 * _s);
            int barH = (int)Math.Round(8 * _s);
            Rectangle bar = new Rectangle(pad, barY, Width - pad * 2, barH);
            using (GraphicsPath gp = QyMenuRenderer.Rounded(bar, barH / 2))
            using (SolidBrush bg = new SolidBrush(_t.Hover)) g.FillPath(bg, gp);
            int pct = _percent;
            // WIN-05-FIX D2：失败阶段不再画「假进度」（原实现固定画 12% 红条）；没有进行中的更新就只留底色
            if (pct < 0) pct = (_phase == "done") ? 100 : (IsFailPhase ? 0 : 12);
            if (pct > 100) pct = 100;
            if (pct > 0)
            {
                int fw = Math.Max(barH, bar.Width * pct / 100);
                Rectangle fill = new Rectangle(bar.X, bar.Y, fw, bar.Height);
                using (GraphicsPath gp2 = QyMenuRenderer.Rounded(fill, barH / 2))
                using (SolidBrush af = new SolidBrush(IsFailPhase ? Color.FromArgb(229, 72, 77) : _accent)) g.FillPath(af, gp2);
            }
            using (Font fp = new Font("Microsoft YaHei UI", 11f * _s, FontStyle.Regular, GraphicsUnit.Pixel))
            using (SolidBrush bp = new SolidBrush(_t.SubText))
            {
                // WIN-05-FIX D2：底部说明按阶段区分 —— 失败时不再说「更新会在后台继续」
                string foot = IsFailPhase ? "更新失败 · 窗口稍后自动关闭；完整记录见托盘菜单「查看日志」"
                            : (_phase == "done" ? "更新完成 · 窗口稍后自动关闭"
                            : "可以关掉这个窗口，更新会在后台继续");
                string txt = (_percent >= 0 ? (_percent + "%  ·  ") : "") + foot;
                g.DrawString(txt, fp, bp, pad, barY + barH + (int)(10 * _s));
            }
            DrawChrome(g);   // WIN-05F UI-01：右上角 最小化 / 关闭（关闭=隐藏）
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

        public static bool IsAllowed(string rel)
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

        private const string NewFilesRecord = "_qy_new_files.txt";

        /// <summary>用户数据与更新器自身目录：完整包覆盖与回滚清理都绝不触碰。</summary>
        private static bool IsPreservedPath(string rel)
        {
            string low = (rel ?? "").Replace('\\', '/').ToLowerInvariant();
            string[] preserved = new string[] { "vendor-media-parser/data/", "vendor-media-parser/logs/", "vendor-media-parser/.env",
                                                "vendor-media-parser/cookies.txt", ".env", "cookies.txt", "update/" };
            foreach (string pat in preserved)
            {
                if (low == pat || low.StartsWith(pat)) return true;
            }
            return false;
        }

        /// <summary>记录“安装前不存在”的新增文件（相对路径，逐行落盘），供失败回滚时删除。仅写入备份目录内部。</summary>
        private static void AppendNewFileRecord(string backupDir, string rel)
        {
            try
            {
                string p = Path.Combine(backupDir, NewFilesRecord);
                byte[] b = new UTF8Encoding(false).GetBytes(rel.Replace('\\', '/') + "\n");
                using (FileStream fs = new FileStream(p, FileMode.Append, FileAccess.Write, FileShare.Read))
                {
                    fs.Write(b, 0, b.Length);
                    fs.Flush();
                }
            }
            catch (Exception ex) { LauncherLog.Write("记录新增文件失败: " + rel + " · " + ex.Message); }
        }

        private static List<string> ReadNewFileRecords(string backupDir)
        {
            List<string> list = new List<string>();
            try
            {
                string p = Path.Combine(backupDir, NewFilesRecord);
                if (!File.Exists(p)) return list;
                foreach (string line in File.ReadAllLines(p, Encoding.UTF8))
                {
                    string rel = line.Trim();
                    if (rel.Length > 0) list.Add(rel);
                }
            }
            catch (Exception) { }
            return list;
        }

        /// <summary>删除本次安装新增的文件（限定在 baseDir 内，跳过用户数据与 update 目录）。</summary>
        private static int DeleteInstalledNewFiles(string baseDir, string backupDir, Action<string> log)
        {
            int n = 0;
            string baseFull = Path.GetFullPath(baseDir).TrimEnd('\\') + "\\";
            List<string> recs = ReadNewFileRecords(backupDir);
            foreach (string raw in recs)
            {
                string rel = raw.Replace('\\', '/');
                if (rel.Length == 0) continue;
                string low = rel.ToLowerInvariant();
                if (low.StartsWith("update/") || IsPreservedPath(rel)) continue;
                string full;
                try { full = Path.GetFullPath(Path.Combine(baseDir, rel.Replace('/', '\\'))); }
                catch (Exception) { continue; }
                if (!full.StartsWith(baseFull, StringComparison.OrdinalIgnoreCase)) continue;
                try
                {
                    if (File.Exists(full)) { File.Delete(full); n++; log("回滚清理新增文件: " + rel); }
                }
                catch (Exception ex) { log("清理新增文件失败: " + rel + " · " + ex.Message); }
            }
            return n;
        }

        private static void RestoreCopiedFiles(string baseDir, string backupDir, List<string> done, Action<string> log)
        {
            foreach (string rel in done)
            {
                try
                {
                    string bak = Path.Combine(backupDir, rel);
                    string dst = Path.Combine(baseDir, rel);
                    if (File.Exists(bak)) File.Copy(bak, dst, true);
                    else if (File.Exists(dst)) File.Delete(dst);
                }
                catch (Exception ex2) { log("回滚失败: " + rel + " · " + ex2.Message); }
            }
        }

        /// <summary>
        /// runtime 目录回滚：把 update\backup\runtime 移回 baseDir\runtime（目标若为半覆盖的新 runtime 先整目录删除）。
        /// movedOut=false 表示本次并未移动旧 runtime（旧版本没有 runtime 或包内无 runtime）。
        /// 失败时保留备份目录并返回 false，由调用方明确报告，绝不宣称已恢复。
        /// </summary>
        private static bool RestoreRuntimeDir(string baseDir, string backupDir, bool movedOut, bool hadOld, Action<string> log)
        {
            string runtimeDir = Path.Combine(baseDir, "runtime");
            string runtimeBak = Path.Combine(backupDir, "runtime");
            if (movedOut && Directory.Exists(runtimeBak))
            {
                try
                {
                    if (Directory.Exists(runtimeDir)) Directory.Delete(runtimeDir, true);
                    Directory.Move(runtimeBak, runtimeDir);
                    log("已恢复旧 runtime 目录");
                    return true;
                }
                catch (Exception ex)
                {
                    log("恢复旧 runtime 失败: " + ex.Message + "（备份保留在 " + runtimeBak + "）");
                    return false;
                }
            }
            if (!movedOut && !hadOld && Directory.Exists(runtimeDir))
            {
                try { Directory.Delete(runtimeDir, true); log("已清理新增的 runtime 目录"); }
                catch (Exception ex) { log("清理新增 runtime 失败: " + ex.Message); return false; }
            }
            return true;
        }

        /// <summary>v1.12/v1.28：全量更新 —— 先备份旧 runtime（整目录同卷移动），再覆盖程序文件；保留用户数据；
        /// 备份失败立即终止；失败时恢复旧文件、删除新增文件、移回旧 runtime。QYingLocal.exe 只暂存，自检通过后替换。</summary>
        public static bool ApplyFull(string baseDir, string srcDir, Action<string> log, bool keepBackup)
        {
            if (log == null) log = LauncherLog.Write;
            StagedExe = "";
            string baseFull = Path.GetFullPath(baseDir).TrimEnd('\\') + "\\";
            string srcFull = Path.GetFullPath(srcDir).TrimEnd('\\') + "\\";
            if (!Directory.Exists(srcDir)) { log("完整包目录不存在: " + srcDir); return false; }
            string backupDir = Path.Combine(baseDir, @"update\backup");
            string runtimeDir = Path.Combine(baseDir, "runtime");
            string runtimeBak = Path.Combine(backupDir, "runtime");
            bool runtimeHadOld = Directory.Exists(runtimeDir);
            bool runtimeMovedOut = false;
            List<string> done = new List<string>();
            int copied = 0, backed = 0, skipped = 0;
            try
            {
                if (Directory.Exists(backupDir)) Directory.Delete(backupDir, true);
                Directory.CreateDirectory(backupDir);
            }
            catch (Exception ex)
            {
                log("准备备份目录失败，已终止更新（未改动任何程序文件）: " + ex.Message);
                return false;
            }
            // v1.28：旧 runtime 必须先成功移动进备份目录，才允许覆盖任何文件
            if (runtimeHadOld && Directory.Exists(Path.Combine(srcDir, "runtime")))
            {
                try
                {
                    Directory.Move(runtimeDir, runtimeBak);
                    runtimeMovedOut = true;
                    log("已备份旧 runtime → update\\backup\\runtime");
                }
                catch (Exception ex)
                {
                    log("备份旧 runtime 失败，已终止更新（未覆盖任何程序文件）: " + ex.Message);
                    return false;
                }
            }
            try
            {
                foreach (string f in Directory.GetFiles(srcDir, "*", SearchOption.AllDirectories))
                {
                    string rel = f.Substring(srcFull.Length).Replace('\\', '/');
                    string low = rel.ToLowerInvariant();
                    if (IsPreservedPath(rel)) { skipped++; continue; }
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
                    bool existed = File.Exists(dst);
                    if (existed && !isRuntime)
                    {
                        string bak = Path.Combine(backupDir, rel.Replace('/', '\\'));
                        Directory.CreateDirectory(Path.GetDirectoryName(bak));
                        File.Copy(dst, bak, true);
                        backed++;
                    }
                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                    File.Copy(f, dst, true);
                    if (!isRuntime)
                    {
                        done.Add(rel.Replace('/', '\\'));
                        if (!existed) AppendNewFileRecord(backupDir, rel);
                    }
                    copied++;
                }
                log("完整包已应用：覆盖 " + copied + " 个文件（备份 " + backed + " 个，保留用户数据跳过 " + skipped + " 个）");
                if (!keepBackup) { try { Directory.Delete(backupDir, true); } catch (Exception) { } }
                return true;
            }
            catch (Exception ex)
            {
                log("完整包应用失败，开始回滚: " + ex.Message);
                RestoreCopiedFiles(baseDir, backupDir, done, log);
                DeleteInstalledNewFiles(baseDir, backupDir, log);
                bool rbOk = RestoreRuntimeDir(baseDir, backupDir, runtimeMovedOut, runtimeHadOld, log);
                if (!rbOk) log("警告：完整包回滚不完整，旧 runtime 或文件未完全恢复，请保留 update\\backup 并人工处理");
                return false;
            }
        }

        /// <summary>用备份目录恢复：备份文件逐个写回、删除本次新增文件、旧 runtime 整目录移回。返回 false 表示至少一项失败。</summary>
        public static bool Restore(string baseDir, string backupDir, Action<string> log)
        {
            if (log == null) log = LauncherLog.Write;
            try
            {
                if (!Directory.Exists(backupDir)) { log("没有可回滚的备份目录: " + backupDir); return false; }
                string full = Path.GetFullPath(backupDir).TrimEnd('\\') + "\\";
                string baseFull = Path.GetFullPath(baseDir).TrimEnd('\\') + "\\";
                int n = 0;
                foreach (string f in Directory.GetFiles(backupDir, "*", SearchOption.AllDirectories))
                {
                    string rel = f.Substring(full.Length);
                    string low = rel.Replace('\\', '/').ToLowerInvariant();
                    if (low == NewFilesRecord) continue;
                    if (low == "runtime" || low.StartsWith("runtime\\") || low.StartsWith("runtime/")) continue;   // 目录单独移动
                    if (IsPreservedPath(rel)) continue;
                    string dst = Path.Combine(baseDir, rel);
                    string dstFull = Path.GetFullPath(dst);
                    if (!dstFull.StartsWith(baseFull, StringComparison.OrdinalIgnoreCase)) continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                    File.Copy(f, dst, true);
                    n++;
                }
                int removed = DeleteInstalledNewFiles(baseDir, backupDir, log);
                bool runtimeOk = RestoreRuntimeDir(baseDir, backupDir, true, true, log);
                if (!runtimeOk) return false;
                log("已回滚 " + n + " 个文件" + (removed > 0 ? "，清理 " + removed + " 个新增文件" : ""));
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
                    bool existed = File.Exists(dst);
                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                    File.Copy(src, dst, true);
                    done.Add(rel);
                    if (!existed) AppendNewFileRecord(backupDir, rel);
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
                RestoreCopiedFiles(baseDir, backupDir, done, log);
                DeleteInstalledNewFiles(baseDir, backupDir, log);
                TryDelete(Path.Combine(baseDir, @"update\QYingLocal.new.exe"));
                return false;
            }
        }
    }

    // ===================== INT-02B-11-A：严格 JSON 解析器（无第三方依赖，C# 5 / .NET 4.8） =====================

    /// <summary>更新阶段判定（纯函数，供崩溃恢复与 C# 测试共用）。</summary>
    internal static class QyUpdatePolicy
    {
        /// <summary>这些阶段代表“更新已经开始并可能改动文件”，启动时发现即视为上次更新未完成。</summary>
        public static bool IsIncompletePhase(string phase)
        {
            return phase == "check" || phase == "download" || phase == "verify" || phase == "stop"
                || phase == "apply" || phase == "start" || phase == "rollback"
                || phase == "unzip";   // WIN-05F-K K1：解压阶段落盘后可被恢复逻辑识别
        }

        /// <summary>终止阶段：done / failed / interrupted / restart（启动器已重载成功并退出旧进程）。</summary>
        public static bool IsTerminalPhase(string phase)
        {
            return phase == "done" || phase == "failed" || phase == "interrupted" || phase == "restart";
        }
    }

    internal sealed class QyJsonException : Exception
    {
        public QyJsonException(string message) : base(message) { }
    }

    /// <summary>严格 JSON 解析：拒绝重复键、尾随内容、非法转义、控制字符、越界整数、过深嵌套；字段名区分大小写。</summary>
    internal static class QyJson
    {
        public const int MaxDepth = 32;
        public const int MaxInputLength = 4 * 1024 * 1024;

        public static object Parse(string text)
        {
            if (text == null) throw new QyJsonException("内容为空");
            if (text.Length > MaxInputLength) throw new QyJsonException("JSON 内容过长");
            if (text.Length > 0 && text[0] == '\uFEFF') text = text.Substring(1);
            Parser p = new Parser(text);
            return p.ParseRoot();
        }

        public static bool TryParse(string text, out object value, out string error)
        {
            value = null; error = "";
            try { value = Parse(text); return true; }
            catch (QyJsonException ex) { error = ex.Message; return false; }
        }

        private static object Require(Dictionary<string, object> obj, string key)
        {
            if (obj == null) throw new QyJsonException("对象为空");
            object v;
            if (!obj.TryGetValue(key, out v)) throw new QyJsonException("缺少字段: " + key);
            return v;
        }

        public static bool HasKey(Dictionary<string, object> obj, string key)
        {
            return obj != null && obj.ContainsKey(key);
        }

        public static string GetStr(Dictionary<string, object> obj, string key)
        {
            object v = Require(obj, key);
            string s = v as string;
            if (s == null) throw new QyJsonException("字段 " + key + " 必须是字符串");
            return s;
        }

        public static string OptStr(Dictionary<string, object> obj, string key)
        {
            object v;
            if (obj == null || !obj.TryGetValue(key, out v)) return null;
            string s = v as string;
            if (s == null) throw new QyJsonException("字段 " + key + " 必须是字符串");
            return s;
        }

        public static long GetLong(Dictionary<string, object> obj, string key)
        {
            object v = Require(obj, key);
            if (!(v is long)) throw new QyJsonException("字段 " + key + " 必须是整数");
            return (long)v;
        }

        /// <summary>可选整数字段：不存在返回 false；存在但不是整数（含越界、小数、字符串）抛异常。</summary>
        public static bool TryGetOptLong(Dictionary<string, object> obj, string key, out long value)
        {
            value = 0;
            object v;
            if (obj == null || !obj.TryGetValue(key, out v)) return false;
            if (v is long) { value = (long)v; return true; }
            throw new QyJsonException("字段 " + key + " 必须是整数");
        }

        public static bool GetBool(Dictionary<string, object> obj, string key)
        {
            object v = Require(obj, key);
            if (!(v is bool)) throw new QyJsonException("字段 " + key + " 必须是布尔值");
            return (bool)v;
        }

        public static Dictionary<string, object> GetObj(Dictionary<string, object> obj, string key)
        {
            object v = Require(obj, key);
            Dictionary<string, object> d = v as Dictionary<string, object>;
            if (d == null) throw new QyJsonException("字段 " + key + " 必须是对象");
            return d;
        }

        public static Dictionary<string, object> OptObj(Dictionary<string, object> obj, string key)
        {
            object v;
            if (obj == null || !obj.TryGetValue(key, out v)) return null;
            Dictionary<string, object> d = v as Dictionary<string, object>;
            if (d == null) throw new QyJsonException("字段 " + key + " 必须是对象");
            return d;
        }

        public static List<object> OptArr(Dictionary<string, object> obj, string key)
        {
            object v;
            if (obj == null || !obj.TryGetValue(key, out v)) return null;
            List<object> l = v as List<object>;
            if (l == null) throw new QyJsonException("字段 " + key + " 必须是数组");
            return l;
        }

        private sealed class Parser
        {
            private readonly string _s;
            private int _i;
            private int _depth;

            public Parser(string s) { _s = s; _i = 0; _depth = 0; }

            public object ParseRoot()
            {
                SkipWs();
                object v = ParseValue();
                SkipWs();
                if (_i != _s.Length) throw new QyJsonException("JSON 末尾存在多余内容（位置 " + _i + "）");
                return v;
            }

            private void SkipWs()
            {
                while (_i < _s.Length)
                {
                    char c = _s[_i];
                    if (c == ' ' || c == '\t' || c == '\n' || c == '\r') { _i++; continue; }
                    break;
                }
            }

            private object ParseValue()
            {
                if (_i >= _s.Length) throw new QyJsonException("JSON 意外结束");
                char c = _s[_i];
                if (c == '{') return ParseObject();
                if (c == '[') return ParseArray();
                if (c == '"') return ParseString();
                if (c == 't') return ParseLiteral("true", true);
                if (c == 'f') return ParseLiteral("false", false);
                if (c == 'n') return ParseLiteral("null", null);
                if (c == '-' || (c >= '0' && c <= '9')) return ParseNumber();
                throw new QyJsonException("JSON 出现非法字符 '" + c + "'（位置 " + _i + "）");
            }

            private object ParseLiteral(string lit, object val)
            {
                if (_i + lit.Length > _s.Length || string.CompareOrdinal(_s, _i, lit, 0, lit.Length) != 0)
                    throw new QyJsonException("非法字面量（位置 " + _i + "）");
                _i += lit.Length;
                return val;
            }

            private Dictionary<string, object> ParseObject()
            {
                _depth++;
                if (_depth > MaxDepth) throw new QyJsonException("JSON 嵌套层级过深");
                Dictionary<string, object> d = new Dictionary<string, object>(StringComparer.Ordinal);
                _i++;
                SkipWs();
                if (_i < _s.Length && _s[_i] == '}') { _i++; _depth--; return d; }
                while (true)
                {
                    SkipWs();
                    if (_i >= _s.Length || _s[_i] != '"') throw new QyJsonException("对象的键必须是字符串（位置 " + _i + "）");
                    string key = ParseString();
                    if (d.ContainsKey(key)) throw new QyJsonException("JSON 存在重复的键: " + key);
                    SkipWs();
                    if (_i >= _s.Length || _s[_i] != ':') throw new QyJsonException("键后缺少冒号（位置 " + _i + "）");
                    _i++;
                    SkipWs();
                    object val = ParseValue();
                    d[key] = val;
                    SkipWs();
                    if (_i >= _s.Length) throw new QyJsonException("JSON 对象未闭合");
                    char c = _s[_i];
                    if (c == ',') { _i++; continue; }
                    if (c == '}') { _i++; _depth--; return d; }
                    throw new QyJsonException("JSON 对象中出现意外字符（位置 " + _i + "）");
                }
            }

            private List<object> ParseArray()
            {
                _depth++;
                if (_depth > MaxDepth) throw new QyJsonException("JSON 嵌套层级过深");
                List<object> list = new List<object>();
                _i++;
                SkipWs();
                if (_i < _s.Length && _s[_i] == ']') { _i++; _depth--; return list; }
                while (true)
                {
                    SkipWs();
                    list.Add(ParseValue());
                    SkipWs();
                    if (_i >= _s.Length) throw new QyJsonException("JSON 数组未闭合");
                    char c = _s[_i];
                    if (c == ',') { _i++; continue; }
                    if (c == ']') { _i++; _depth--; return list; }
                    throw new QyJsonException("JSON 数组中出现意外字符（位置 " + _i + "）");
                }
            }

            private string ParseString()
            {
                _i++;
                StringBuilder sb = new StringBuilder();
                while (true)
                {
                    if (_i >= _s.Length) throw new QyJsonException("JSON 字符串未闭合");
                    char c = _s[_i++];
                    if (c == '"') return sb.ToString();
                    if (c < ' ') throw new QyJsonException("字符串中包含未转义的控制字符");
                    if (c != '\\') { sb.Append(c); continue; }
                    if (_i >= _s.Length) throw new QyJsonException("字符串转义不完整");
                    char e = _s[_i++];
                    if (e == '"') sb.Append('"');
                    else if (e == '\\') sb.Append('\\');
                    else if (e == '/') sb.Append('/');
                    else if (e == 'b') sb.Append('\b');
                    else if (e == 'f') sb.Append('\f');
                    else if (e == 'n') sb.Append('\n');
                    else if (e == 'r') sb.Append('\r');
                    else if (e == 't') sb.Append('\t');
                    else if (e == 'u')
                    {
                        int cp = ReadHex4();
                        if (cp >= 0xD800 && cp <= 0xDBFF)
                        {
                            if (_i + 1 >= _s.Length || _s[_i] != '\\' || _s[_i + 1] != 'u')
                                throw new QyJsonException("字符串中存在未配对的高位代理项");
                            _i += 2;
                            int lo = ReadHex4();
                            if (lo < 0xDC00 || lo > 0xDFFF) throw new QyJsonException("字符串中存在非法代理项对");
                            int full = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                            sb.Append(char.ConvertFromUtf32(full));
                        }
                        else if (cp >= 0xDC00 && cp <= 0xDFFF)
                        {
                            throw new QyJsonException("字符串中存在孤立的低位代理项");
                        }
                        else
                        {
                            sb.Append((char)cp);
                        }
                    }
                    else throw new QyJsonException("字符串中存在非法转义");
                }
            }

            private int ReadHex4()
            {
                if (_i + 4 > _s.Length) throw new QyJsonException("\\u 转义不完整");
                int v = 0;
                for (int k = 0; k < 4; k++)
                {
                    char h = _s[_i + k];
                    int d;
                    if (h >= '0' && h <= '9') d = h - '0';
                    else if (h >= 'a' && h <= 'f') d = h - 'a' + 10;
                    else if (h >= 'A' && h <= 'F') d = h - 'A' + 10;
                    else throw new QyJsonException("\\u 转义包含非法十六进制字符");
                    v = (v << 4) | d;
                }
                _i += 4;
                return v;
            }

            private object ParseNumber()
            {
                int start = _i;
                if (_s[_i] == '-') _i++;
                if (_i >= _s.Length) throw new QyJsonException("数字不完整");
                if (_s[_i] == '0')
                {
                    _i++;
                    if (_i < _s.Length && _s[_i] >= '0' && _s[_i] <= '9') throw new QyJsonException("数字存在前导零");
                }
                else if (_s[_i] >= '1' && _s[_i] <= '9')
                {
                    while (_i < _s.Length && _s[_i] >= '0' && _s[_i] <= '9') _i++;
                }
                else throw new QyJsonException("非法数字");
                bool isFloat = false;
                if (_i < _s.Length && _s[_i] == '.')
                {
                    isFloat = true;
                    _i++;
                    int ds = _i;
                    while (_i < _s.Length && _s[_i] >= '0' && _s[_i] <= '9') _i++;
                    if (_i == ds) throw new QyJsonException("小数点后缺少数字");
                }
                if (_i < _s.Length && (_s[_i] == 'e' || _s[_i] == 'E'))
                {
                    isFloat = true;
                    _i++;
                    if (_i < _s.Length && (_s[_i] == '+' || _s[_i] == '-')) _i++;
                    int ds = _i;
                    while (_i < _s.Length && _s[_i] >= '0' && _s[_i] <= '9') _i++;
                    if (_i == ds) throw new QyJsonException("指数部分缺少数字");
                }
                string tok = _s.Substring(start, _i - start);
                if (!isFloat)
                {
                    long lv;
                    if (long.TryParse(tok, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out lv)) return lv;
                    throw new QyJsonException("整数超出可表示范围: " + tok);
                }
                double dv;
                if (!double.TryParse(tok, NumberStyles.Float, CultureInfo.InvariantCulture, out dv))
                    throw new QyJsonException("数字格式非法: " + tok);
                if (double.IsNaN(dv) || double.IsInfinity(dv)) throw new QyJsonException("数字超出范围: " + tok);
                return dv;
            }
        }
    }

    // ===================== INT-02B-11-A：更新 URL 安全校验（仅 https + 明确主机白名单 + 默认端口） =====================

    internal enum QyUrlKind { ManifestSource = 0, Asset = 1 }

    internal static class QyUrl
    {
        public const int MaxRedirects = 3;

        // 清单来源：GitHub raw / GitHub API / Gitee（raw 与 API 同域）
        private static readonly string[] ManifestHosts = new string[]
        {
            "raw.githubusercontent.com",
            "api.github.com",
            "gitee.com"
        };

        // 资产下载：GitHub Release 入口与重定向落点 + Gitee 发布附件
        // 说明：objects.githubusercontent.com / release-assets.githubusercontent.com 为 GitHub Release 302 落点；
        // 需要 Windows 实机轮（11-06）用真实重定向逐跳确认最终主机清单是否有新增。
        private static readonly string[] AssetHosts = new string[]
        {
            "github.com",
            "objects.githubusercontent.com",
            "release-assets.githubusercontent.com",
            "gitee.com"
        };

        public static bool Validate(string url, QyUrlKind kind, out Uri uri, out string error)
        {
            uri = null; error = "";
            if (string.IsNullOrEmpty(url)) { error = "URL 为空"; return false; }
            if (url.Length > 2048) { error = "URL 过长"; return false; }
            for (int i = 0; i < url.Length; i++)
            {
                char c = url[i];
                if (c <= ' ' || c == '\\' || c == '\u007f') { error = "URL 包含空白、控制字符或反斜杠"; return false; }
            }
            Uri u;
            if (!Uri.TryCreate(url, UriKind.Absolute, out u)) { error = "URL 不是绝对地址"; return false; }
            if (!string.Equals(u.Scheme, Uri.UriSchemeHttps, StringComparison.Ordinal))
            {
                error = "只允许 https 协议（实际为 " + u.Scheme + "）";
                return false;
            }
            if (!string.IsNullOrEmpty(u.UserInfo)) { error = "URL 不允许携带用户信息"; return false; }
            if (!u.IsDefaultPort || u.Port != 443) { error = "URL 不允许使用非标准端口（" + u.Port + "）"; return false; }
            string host = (u.Host ?? "").ToLowerInvariant();
            string[] allow = kind == QyUrlKind.ManifestSource ? ManifestHosts : AssetHosts;
            bool ok = false;
            for (int i = 0; i < allow.Length; i++)
            {
                if (string.Equals(host, allow[i], StringComparison.Ordinal)) { ok = true; break; }
            }
            if (!ok) { error = "URL 主机不在允许列表: " + host; return false; }
            // WIN-04：必须在 Uri 规范化之前检查原始 URL 的路径部分。
            // Uri.AbsolutePath 会把 ".." / "." 段折叠掉（/../secret/a.zip → /secret/a.zip），
            // 之前的 "/../" 检查永远命中不到，U21 / M30 因此失败。
            string rawPath = RawUrlPath(url);
            string pathErr = RawPathDotSegmentError(rawPath);
            if (pathErr.Length > 0) { error = pathErr; return false; }
            uri = u;
            return true;
        }

        /// <summary>从原始 URL 字符串里截出路径部分（scheme://authority 之后、第一个 ? 或 # 之前），不做任何 Uri 规范化。</summary>
        private static string RawUrlPath(string url)
        {
            int sep = url.IndexOf("://", StringComparison.Ordinal);
            if (sep < 0) return "";
            int start = sep + 3;
            int authEnd = url.Length;
            int q = url.IndexOf('?', start);
            int h = url.IndexOf('#', start);
            if (q >= 0 && q < authEnd) authEnd = q;
            if (h >= 0 && h < authEnd) authEnd = h;
            int slash = url.IndexOf('/', start);
            if (slash < 0 || slash >= authEnd) return "";
            return url.Substring(slash, authEnd - slash);
        }

        /// <summary>路径段里出现 "." / ".."（包含百分号编码形式，例如 %2e%2e、%2f、%5c）一律拒绝；query / fragment 不参与检查。</summary>
        private static string RawPathDotSegmentError(string rawPath)
        {
            if (string.IsNullOrEmpty(rawPath)) return "";
            string[] rawSegs = rawPath.Split(new char[] { '/', '\\' });
            for (int i = 0; i < rawSegs.Length; i++)
            {
                if (rawSegs[i] == "." || rawSegs[i] == "..") return "URL 路径包含上级目录跳转";
            }
            string decoded;
            try { decoded = Uri.UnescapeDataString(rawPath); }
            catch (Exception) { return "URL 路径编码非法"; }
            string[] decSegs = decoded.Split(new char[] { '/', '\\' });
            for (int i = 0; i < decSegs.Length; i++)
            {
                if (decSegs[i] == "." || decSegs[i] == "..") return "URL 路径包含上级目录跳转";
            }
            return "";
        }

        /// <summary>重定向单跳校验：解析 Location、检查次数上限、对目标地址复用同一 Validate。</summary>
        public static bool ValidateRedirect(string currentUrl, string location, QyUrlKind kind, int redirectsSoFar, out Uri next, out string error)
        {
            next = null; error = "";
            if (redirectsSoFar >= MaxRedirects) { error = "重定向次数超过 " + MaxRedirects + " 次"; return false; }
            if (string.IsNullOrEmpty(location)) { error = "重定向缺少 Location"; return false; }
            Uri cur;
            if (!Uri.TryCreate(currentUrl, UriKind.Absolute, out cur)) { error = "当前地址非法"; return false; }
            Uri cand;
            if (!Uri.TryCreate(cur, location, out cand)) { error = "重定向地址非法"; return false; }
            Uri ok;
            if (!Validate(cand.AbsoluteUri, kind, out ok, out error))
            {
                error = "重定向目标被拒绝: " + error;
                return false;
            }
            next = ok;
            return true;
        }
    }

    // ===================== WIN-04：ZIP 全条目预检（解压前遍历全部条目；预检失败零写入） =====================

    internal static class QyZip
    {
        /// <summary>校验单个条目名是否安全：拒绝盘符 / UNC / 绝对路径 / 冒号 / "." ".." 段，并确认规范化后的落点严格位于解压根目录内（含目录边界与大小写不敏感比较）。</summary>
        public static string PrecheckEntryName(string name, string destRoot)
        {
            if (string.IsNullOrEmpty(name)) return "条目名为空";
            string n = name.Replace('\\', '/');
            if (n.StartsWith("/", StringComparison.Ordinal)) return "不允许绝对路径";
            if (n.Length >= 2 && n[1] == ':') return "不允许盘符路径";
            if (n.IndexOf(':') >= 0) return "条目名含冒号";
            string[] segs = n.Split('/');
            for (int i = 0; i < segs.Length; i++)
            {
                if (segs[i] == "..") return "不允许上级目录段";
                if (segs[i] == ".") return "不允许当前目录段";
            }
            string root;
            try { root = Path.GetFullPath(destRoot); }
            catch (Exception) { return "目标目录非法"; }
            if (!root.EndsWith(Path.DirectorySeparatorChar.ToString(), StringComparison.Ordinal)) root += Path.DirectorySeparatorChar;
            string full;
            try { full = Path.GetFullPath(Path.Combine(root, n.Replace('/', Path.DirectorySeparatorChar))); }
            catch (Exception) { return "条目路径非法"; }
            // root 以分隔符结尾，因此前缀比较天然带目录边界（dest_evil 不会被误判成 dest 内）
            if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase)) return "解压后路径超出目标目录";
            return "";
        }

        /// <summary>解压前遍历 ZIP 的全部条目：全部通过才返回 true；任何一条可疑立即 false（此时未向磁盘写入任何文件）。</summary>
        public static bool Precheck(string zipPath, string destRoot, out string error)
        {
            error = "";
            if (string.IsNullOrEmpty(zipPath) || !File.Exists(zipPath)) { error = "压缩包不存在"; return false; }
            try
            {
                using (System.IO.Compression.ZipArchive za = System.IO.Compression.ZipFile.OpenRead(zipPath))
                {
                    if (za.Entries.Count == 0) { error = "压缩包为空"; return false; }
                    foreach (System.IO.Compression.ZipArchiveEntry e in za.Entries)
                    {
                        string bad = PrecheckEntryName(e.FullName, destRoot);
                        if (bad.Length > 0) { error = bad + "（条目 " + e.FullName + "）"; return false; }
                    }
                }
                return true;
            }
            catch (Exception ex) { error = "无法读取压缩包: " + ex.Message; return false; }
        }
    }

    // ===================== INT-02B-11-A：受控重定向 HTTP 与下载校验 =====================

    internal enum QyFetchStatus { Ok = 0, UnsafeUrl = 1, NetworkError = 2, HttpError = 3, TooManyRedirects = 4, TooLarge = 5 }
    internal enum QyDownloadStatus { Ok = 0, NetworkError = 1, HttpError = 2, SizeMismatch = 3, ShaMismatch = 4, Security = 5, IoError = 6 }

    internal delegate void QyDownloadProgress(int percent, long got, long total);

    internal static class QyHttp
    {
        public const int MaxManifestBytes = 2 * 1024 * 1024;

        public static string Sha256File(string path)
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

        private static void TryDelete(string path)
        {
            try { if (File.Exists(path)) File.Delete(path); } catch (Exception) { }
        }

        /// <summary>打开经过逐跳安全校验的响应：关闭自动重定向，最多 3 跳，每跳重新验证 https 与主机白名单。</summary>
        private static HttpWebResponse OpenValidated(string url, QyUrlKind kind, string accept, int timeoutMs, IWebProxy proxy,
            out int httpStatus, out QyFetchStatus fst, out string error)
        {
            httpStatus = 0; fst = QyFetchStatus.NetworkError; error = "";
            Uri cur;
            if (!QyUrl.Validate(url, kind, out cur, out error)) { fst = QyFetchStatus.UnsafeUrl; return null; }
            for (int redirects = 0; redirects <= QyUrl.MaxRedirects; redirects++)
            {
                HttpWebRequest req;
                try
                {
                    ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072;
                    req = (HttpWebRequest)WebRequest.Create(cur);
                    req.AllowAutoRedirect = false;
                    req.UserAgent = "QYingLocal/1.13";
                    if (!string.IsNullOrEmpty(accept)) req.Accept = accept;
                    req.Timeout = timeoutMs;
                    req.ReadWriteTimeout = timeoutMs;
                    req.KeepAlive = false;
                    if (proxy != null) req.Proxy = proxy;
                }
                catch (Exception ex) { error = "创建请求失败: " + ex.Message; fst = QyFetchStatus.NetworkError; return null; }

                HttpWebResponse resp = null;
                try { resp = (HttpWebResponse)req.GetResponse(); }
                catch (WebException we)
                {
                    HttpWebResponse wr = we.Response as HttpWebResponse;
                    if (wr != null)
                    {
                        httpStatus = (int)wr.StatusCode;
                        try { wr.Close(); } catch (Exception) { }
                        error = "HTTP " + httpStatus + "（" + cur.Host + "）";
                        fst = QyFetchStatus.HttpError;
                        return null;
                    }
                    error = "网络错误: " + we.Message;
                    fst = QyFetchStatus.NetworkError;
                    return null;
                }
                catch (Exception ex) { error = "请求失败: " + ex.Message; fst = QyFetchStatus.NetworkError; return null; }

                httpStatus = (int)resp.StatusCode;
                int code = httpStatus;
                if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308)
                {
                    string loc = resp.Headers["Location"];
                    try { resp.Close(); } catch (Exception) { }
                    if (redirects >= QyUrl.MaxRedirects)
                    {
                        error = "重定向次数超过 " + QyUrl.MaxRedirects + " 次";
                        fst = QyFetchStatus.TooManyRedirects;
                        return null;
                    }
                    Uri next;
                    string rerr;
                    if (!QyUrl.ValidateRedirect(cur.AbsoluteUri, loc, kind, redirects, out next, out rerr))
                    {
                        error = rerr;
                        fst = QyFetchStatus.UnsafeUrl;
                        return null;
                    }
                    cur = next;
                    continue;
                }
                if (code != 200)
                {
                    try { resp.Close(); } catch (Exception) { }
                    error = "HTTP " + code + "（" + cur.Host + "）";
                    fst = QyFetchStatus.HttpError;
                    return null;
                }
                fst = QyFetchStatus.Ok;
                return resp;
            }
            error = "重定向次数超过 " + QyUrl.MaxRedirects + " 次";
            fst = QyFetchStatus.TooManyRedirects;
            return null;
        }

        public static string GetString(string url, QyUrlKind kind, string accept, int timeoutMs, IWebProxy proxy, int maxBytes,
            out QyFetchStatus status, out string error)
        {
            status = QyFetchStatus.Ok; error = "";
            int hs;
            QyFetchStatus fst;
            using (HttpWebResponse resp = OpenValidated(url, kind, accept, timeoutMs, proxy, out hs, out fst, out error))
            {
                if (resp == null) { status = fst; return null; }
                try
                {
                    using (Stream s = resp.GetResponseStream())
                    using (MemoryStream ms = new MemoryStream())
                    {
                        byte[] buf = new byte[16384];
                        int n;
                        while ((n = s.Read(buf, 0, buf.Length)) > 0)
                        {
                            if (ms.Length + n > maxBytes)
                            {
                                status = QyFetchStatus.TooLarge;
                                error = "响应内容超过大小上限";
                                return null;
                            }
                            ms.Write(buf, 0, n);
                        }
                        string text = new UTF8Encoding(false).GetString(ms.ToArray());
                        if (text.Length > 0 && text[0] == '\uFEFF') text = text.Substring(1);
                        return text;
                    }
                }
                catch (Exception ex) { status = QyFetchStatus.NetworkError; error = "读取响应失败: " + ex.Message; return null; }
            }
        }

        /// <summary>下载到 dest：先写 dest.part，校验 size 与 sha256 全部通过后才改名为 dest；任何失败都清理 .part。</summary>
        public static QyDownloadStatus Download(string url, QyUrlKind kind, string dest, long expectedSize, string expectedSha,
            IWebProxy proxy, QyDownloadProgress progress, out string error)
        {
            error = "";
            string part = dest + ".part";
            TryDelete(part);
            int hs;
            QyFetchStatus fst;
            HttpWebResponse resp = OpenValidated(url, kind, null, 30000, proxy, out hs, out fst, out error);
            if (resp == null)
            {
                TryDelete(part);
                if (fst == QyFetchStatus.UnsafeUrl || fst == QyFetchStatus.TooManyRedirects) return QyDownloadStatus.Security;
                if (fst == QyFetchStatus.HttpError) return QyDownloadStatus.HttpError;
                return QyDownloadStatus.NetworkError;
            }
            bool oversizeFlag = false;
            try
            {
                using (resp)
                using (Stream s = resp.GetResponseStream())
                using (FileStream fs = new FileStream(part, FileMode.Create, FileAccess.Write))
                {
                    long total = expectedSize > 0 ? expectedSize : resp.ContentLength;
                    byte[] buf = new byte[65536];
                    int n;
                    long got = 0;
                    int last = -1;
                    while ((n = s.Read(buf, 0, buf.Length)) > 0)
                    {
                        got += n;
                        if (expectedSize > 0 && got > expectedSize)
                        {
                            oversizeFlag = true;
                            break;
                        }
                        fs.Write(buf, 0, n);
                        if (progress != null)
                        {
                            int pct = total > 0 ? (int)(got * 100 / total) : 0;
                            if (pct != last)
                            {
                                last = pct;
                                try { progress(pct, got, total); } catch (Exception) { }
                            }
                        }
                    }
                    fs.Flush();
                }
            }
            catch (Exception ex)
            {
                error = "下载中断: " + ex.Message;
                TryDelete(part);
                return QyDownloadStatus.NetworkError;
            }
            if (oversizeFlag)
            {
                error = "下载内容超过清单声明的 size";
                TryDelete(part);
                return QyDownloadStatus.SizeMismatch;
            }
            try
            {
                long len = new FileInfo(part).Length;
                if (expectedSize > 0 && len != expectedSize)
                {
                    error = "文件大小不一致（清单 " + expectedSize + "，实际 " + len + "）";
                    TryDelete(part);
                    return QyDownloadStatus.SizeMismatch;
                }
                if (expectedSha == null || expectedSha.Length != 64)
                {
                    error = "清单缺少有效 sha256";
                    TryDelete(part);
                    return QyDownloadStatus.ShaMismatch;
                }
                string actual = Sha256File(part);
                if (!string.Equals(actual, expectedSha.ToLowerInvariant(), StringComparison.Ordinal))
                {
                    error = "sha256 不一致（清单 " + expectedSha.ToLowerInvariant().Substring(0, 12) + "…，实际 " + actual.Substring(0, 12) + "…）";
                    TryDelete(part);
                    return QyDownloadStatus.ShaMismatch;
                }
                if (File.Exists(dest)) File.Delete(dest);
                File.Move(part, dest);
                return QyDownloadStatus.Ok;
            }
            catch (Exception ex)
            {
                error = "保存下载文件失败: " + ex.Message;
                TryDelete(part);
                return QyDownloadStatus.IoError;
            }
        }
    }

    // ===================== INT-02B-11-A：更新清单模型与严格校验 =====================

    internal sealed class QyAsset
    {
        public string Url;
        public string UrlAlt;
        public string Sha256;
        public long Size;
    }

    internal sealed class QyPatchInfo
    {
        public string From;
        public QyAsset Asset;
    }

    internal sealed class QyManifestInfo
    {
        public string Version;
        public QyAsset Zip;
        public List<QyPatchInfo> Patches = new List<QyPatchInfo>();
        public QyPatchInfo TopPatch;
        public string SourceName = "";
        public string SourceUrl = "";
    }

    internal static class QyManifest
    {
        public static bool IsValidVersion(string s)
        {
            if (string.IsNullOrEmpty(s) || s.Length > 24) return false;
            string[] parts = s.Split('.');
            if (parts.Length < 2 || parts.Length > 4) return false;
            for (int i = 0; i < parts.Length; i++)
            {
                string p = parts[i];
                if (p.Length == 0 || p.Length > 5) return false;
                for (int k = 0; k < p.Length; k++)
                {
                    if (p[k] < '0' || p[k] > '9') return false;
                }
                if (p.Length > 1 && p[0] == '0') return false;
            }
            return true;
        }

        public static bool IsValidSha256(string s)
        {
            if (s == null || s.Length != 64) return false;
            for (int i = 0; i < 64; i++)
            {
                char c = s[i];
                bool hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
                if (!hex) return false;
            }
            return true;
        }

        private static QyAsset ReadAsset(Dictionary<string, object> obj, string label, bool requireSize)
        {
            QyAsset a = new QyAsset();
            a.Url = QyJson.GetStr(obj, "url");
            if (a.Url.Length == 0) throw new QyJsonException(label + ".url 为空");
            Uri u;
            string err;
            if (!QyUrl.Validate(a.Url, QyUrlKind.Asset, out u, out err)) throw new QyJsonException(label + ".url 不合法: " + err);
            string alt = QyJson.OptStr(obj, "url_gitee");
            if (alt != null && alt.Length > 0)
            {
                Uri u2;
                string err2;
                if (!QyUrl.Validate(alt, QyUrlKind.Asset, out u2, out err2)) throw new QyJsonException(label + ".url_gitee 不合法: " + err2);
                a.UrlAlt = alt;
            }
            a.Sha256 = QyJson.GetStr(obj, "sha256");
            if (!IsValidSha256(a.Sha256)) throw new QyJsonException(label + ".sha256 不是 64 位十六进制");
            a.Sha256 = a.Sha256.ToLowerInvariant();
            long size;
            bool hasSize = QyJson.TryGetOptLong(obj, "size", out size);
            if (hasSize)
            {
                if (size <= 0) throw new QyJsonException(label + ".size 必须是正整数");
                a.Size = size;
            }
            else
            {
                if (requireSize) throw new QyJsonException(label + ".size 缺失");
                a.Size = 0;   // 旧版补丁清单可能没有 size：仍强制 sha256，仅跳过大小比对
            }
            return a;
        }

        /// <summary>校验完整清单。任何必需字段缺失、类型不符、地址不安全、sha 非法都抛 QyJsonException。</summary>
        public static QyManifestInfo Validate(object root)
        {
            Dictionary<string, object> d = root as Dictionary<string, object>;
            if (d == null) throw new QyJsonException("清单顶层必须是 JSON 对象");
            string ver = QyJson.GetStr(d, "version");
            if (ver.Length == 0 || !IsValidVersion(ver)) throw new QyJsonException("清单 version 缺失或格式非法");
            QyJson.OptStr(d, "date");
            QyJson.OptStr(d, "notes");
            if (QyJson.HasKey(d, "require_full")) QyJson.GetBool(d, "require_full");

            QyAsset zip = ReadAsset(QyJson.GetObj(d, "zip"), "zip", true);

            List<QyPatchInfo> patches = new List<QyPatchInfo>();
            List<object> arr = QyJson.OptArr(d, "patches");
            if (arr != null)
            {
                for (int i = 0; i < arr.Count; i++)
                {
                    Dictionary<string, object> po = arr[i] as Dictionary<string, object>;
                    if (po == null) throw new QyJsonException("patches[" + i + "] 必须是对象");
                    string from = QyJson.GetStr(po, "from");
                    if (!IsValidVersion(from)) throw new QyJsonException("patches[" + i + "].from 格式非法");
                    QyAsset pa = ReadAsset(po, "patches[" + i + "]", false);
                    QyPatchInfo pi = new QyPatchInfo();
                    pi.From = from;
                    pi.Asset = pa;
                    patches.Add(pi);
                }
                for (int i = 0; i < patches.Count; i++)
                {
                    for (int j = i + 1; j < patches.Count; j++)
                    {
                        if (string.Equals(patches[i].From, patches[j].From, StringComparison.Ordinal))
                            throw new QyJsonException("patches 中存在重复的 from: " + patches[i].From);
                    }
                }
            }

            QyPatchInfo top = null;
            Dictionary<string, object> pobj = QyJson.OptObj(d, "patch");
            if (pobj != null)
            {
                string from = QyJson.GetStr(pobj, "from");
                if (!IsValidVersion(from)) throw new QyJsonException("patch.from 格式非法");
                QyAsset pa = ReadAsset(pobj, "patch", false);
                top = new QyPatchInfo();
                top.From = from;
                top.Asset = pa;
            }

            QyManifestInfo m = new QyManifestInfo();
            m.Version = ver;
            m.Zip = zip;
            m.Patches = patches;
            m.TopPatch = top;
            return m;
        }

        public static bool TryValidate(object root, out QyManifestInfo info, out string error)
        {
            info = null; error = "";
            try { info = Validate(root); return true; }
            catch (QyJsonException ex) { error = ex.Message; return false; }
        }

        /// <summary>patches[] 按 from 精确匹配；找不到再退回顶层 patch（须 from == cur）；都不匹配返回 null（走完整包）。</summary>
        public static QyPatchInfo FindPatch(QyManifestInfo m, string cur)
        {
            if (m == null || string.IsNullOrEmpty(cur)) return null;
            for (int i = 0; i < m.Patches.Count; i++)
            {
                if (string.Equals(m.Patches[i].From, cur, StringComparison.Ordinal)) return m.Patches[i];
            }
            if (m.TopPatch != null && string.Equals(m.TopPatch.From, cur, StringComparison.Ordinal)) return m.TopPatch;
            return null;
        }

        /// <summary>Gitee contents API 响应信封（base64 content）→ 清单文本。</summary>
        public static bool DecodeGiteeEnvelope(string body, out string manifestText, out string error)
        {
            manifestText = null; error = "";
            object envObj;
            string perr;
            if (!QyJson.TryParse(body, out envObj, out perr)) { error = "Gitee API 返回不是合法 JSON: " + perr; return false; }
            Dictionary<string, object> env = envObj as Dictionary<string, object>;
            if (env == null) { error = "Gitee API 返回结构异常"; return false; }
            string enc;
            string content;
            try
            {
                enc = QyJson.OptStr(env, "encoding") ?? "";
                content = QyJson.GetStr(env, "content");
            }
            catch (QyJsonException ex) { error = "Gitee API 响应缺少 content: " + ex.Message; return false; }
            if (!string.Equals(enc, "base64", StringComparison.OrdinalIgnoreCase)) { error = "Gitee API encoding 不是 base64"; return false; }
            StringBuilder sb = new StringBuilder(content.Length);
            for (int i = 0; i < content.Length; i++)
            {
                char c = content[i];
                if (c == '\n' || c == '\r' || c == ' ' || c == '\t') continue;
                sb.Append(c);
            }
            try
            {
                byte[] bytes = Convert.FromBase64String(sb.ToString());
                if (bytes.Length > QyHttp.MaxManifestBytes) { error = "Gitee 清单超过大小上限"; return false; }
                string text = new UTF8Encoding(false).GetString(bytes);
                if (text.Length > 0 && text[0] == '\uFEFF') text = text.Substring(1);
                manifestText = text;
                return true;
            }
            catch (Exception) { error = "Gitee API content 不是合法 base64"; return false; }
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
        private readonly object _updateGate = new object();
        private string _recoveryNote = "";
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
            _recoveryNote = CheckIncompleteUpdate(rt.BaseDir);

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
            if (!string.IsNullOrEmpty(_recoveryNote))
            {
                try { ShowBalloon("上次更新未完成", _recoveryNote); } catch (Exception) { }
            }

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
                _updateItem.Enabled = true;
                TryAckHandshake();
                TryCleanupOldLauncher();
                TryFinishSwappedUpdate();
            }
            else if (state == "starting")
            {
                _tray.Text = "清影 · 正在启动…";
                _statusItem.Text = "正在启动…";
                _statusItem.Tag = StateDot("starting");
                _openItem.Enabled = false;
                _actionItem.Text = "重启清影";
                _actionItem.Enabled = false;
                _stopExitItem.Enabled = false;
                _updateItem.Enabled = false;
            }
            else if (state == "stopping")
            {
                _tray.Text = "清影 · 正在停止…";
                _statusItem.Text = string.IsNullOrEmpty(extra) ? "正在停止…" : extra;
                _statusItem.Tag = StateDot("stopping");
                _openItem.Enabled = false;
                _actionItem.Enabled = false;
                _stopExitItem.Enabled = false;
                _updateItem.Enabled = false;
            }
            else if (state == "updating")
            {
                _tray.Text = "清影 · 正在更新…";
                _statusItem.Text = string.IsNullOrEmpty(extra) ? "正在更新…" : extra;
                _statusItem.Tag = StateDot("updating");
                _openItem.Enabled = false;
                _actionItem.Enabled = false;
                _stopExitItem.Enabled = false;
                _updateItem.Enabled = false;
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
                _updateItem.Enabled = true;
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
            if (_state == "starting" || _state == "stopping" || _state == "restarting" || _state == "updating") return;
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
            if (_state == "starting" || _state == "stopping" || _state == "restarting" || _state == "updating") return;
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
            }
            catch (Exception) { }
        }

        /// <summary>更新中断检查：只做安全识别与残留清理，不自动覆盖当前程序文件；旧 runtime 仅在目标目录缺失时移回。</summary>
        private static string CheckIncompleteUpdate(string baseDir)
        {
            try
            {
                string upd = Path.Combine(baseDir, "update");
                if (!Directory.Exists(upd)) return "";
                try
                {
                    foreach (string part in Directory.GetFiles(upd, "*.part"))
                    {
                        try { File.Delete(part); LauncherLog.Write("清理下载残留: " + Path.GetFileName(part)); } catch (Exception) { }
                    }
                }
                catch (Exception) { }
                string phase = "";
                string statePath = Path.Combine(upd, "state.json");
                string tmpPath = Path.Combine(upd, "state.json.tmp");
                bool stateExists = File.Exists(statePath);
                bool tmpExists = File.Exists(tmpPath);
                bool stateOk = false;
                if (stateExists)
                {
                    try
                    {
                        object root;
                        string jerr;
                        if (QyJson.TryParse(File.ReadAllText(statePath, Encoding.UTF8), out root, out jerr))
                        {
                            Dictionary<string, object> d = root as Dictionary<string, object>;
                            if (d != null)
                            {
                                phase = QyJson.OptStr(d, "phase") ?? "";
                                stateOk = phase.Length > 0;
                            }
                        }
                    }
                    catch (Exception) { }
                }
                string backupDir = Path.Combine(upd, "backup");
                string backupRuntime = Path.Combine(backupDir, "runtime");
                string runtimeDir = Path.Combine(baseDir, "runtime");
                string staged = Path.Combine(upd, "QYingLocal.new.exe");
                // WIN-04：状态文件缺失 / 损坏不再一律当成「没有未完成更新」——按现场证据判断，宁可保留现场也不误删恢复所需文件
                bool active = false;
                string why = "";
                if (stateOk && QyUpdatePolicy.IsIncompletePhase(phase))
                {
                    active = true;
                }
                else if (!stateOk)
                {
                    if (!stateExists && tmpExists) { active = true; why = "状态文件缺失但存在 state.json.tmp（写入期间中断）"; }
                    else if (stateExists) { active = true; why = "状态文件损坏无法解析"; }
                    else if (File.Exists(staged)) { active = true; why = "状态文件缺失但存在待安装的 QYingLocal.new.exe"; }
                    else if (!Directory.Exists(runtimeDir) && Directory.Exists(backupRuntime)) { active = true; why = "状态文件缺失，且 runtime 缺失而 update\\backup\\runtime 仍在"; }
                }
                if (!active && tmpExists)
                {
                    // state.json 有效且为终止阶段，但残留 tmp 里写着未完成阶段：说明有一次替换没落盘，按未完成处理
                    string tphase = "";
                    try
                    {
                        object troot;
                        string terr;
                        if (QyJson.TryParse(File.ReadAllText(tmpPath, Encoding.UTF8), out troot, out terr))
                        {
                            Dictionary<string, object> td = troot as Dictionary<string, object>;
                            if (td != null) tphase = QyJson.OptStr(td, "phase") ?? "";
                        }
                    }
                    catch (Exception) { }
                    if (QyUpdatePolicy.IsIncompletePhase(tphase)) { active = true; why = "state.json.tmp 记录了未完成阶段 " + tphase; }
                }
                if (!active && !Directory.Exists(runtimeDir) && Directory.Exists(backupRuntime))
                {
                    // 阶段记录与现场矛盾：状态像是结束了，但 runtime 缺失而备份仍在 → 仍需恢复
                    active = true;
                    why = "状态阶段为 " + (phase.Length > 0 ? phase : "?") + "，但 runtime 缺失而备份仍在";
                }
                if (active)
                {
                    string shownPhase = (stateOk && phase.Length > 0) ? phase : "unknown";
                    string msg = why.Length > 0 ? ("上次更新未完成（" + why + "）") : ("上次更新未完成（阶段 " + shownPhase + "）");
                    if (!Directory.Exists(runtimeDir) && Directory.Exists(backupRuntime))
                    {
                        try { Directory.Move(backupRuntime, runtimeDir); msg += "；旧 runtime 已恢复到缺失的 runtime 目录"; LauncherLog.Write("崩溃恢复：旧 runtime 已移回缺失目录"); }
                        catch (Exception ex) { msg += "；旧 runtime 恢复失败（" + ex.Message + "）"; }
                    }
                    if (Directory.Exists(backupDir)) msg += "；已保留 update\\backup 供人工回滚";
                    if (File.Exists(staged)) msg += "；保留 update\\QYingLocal.new.exe";
                    // WIN-05F-K K1：未完成的解压目录 update\full 是 full.zip 派生的中间产物，恢复为 interrupted 时清理；
                    // full.zip 保留供诊断/重试；清理失败只记录诊断信息，不阻断旧版启动。
                    string staleFullDir = Path.Combine(upd, "full");
                    if (Directory.Exists(staleFullDir))
                    {
                        try { Directory.Delete(staleFullDir, true); LauncherLog.Write("崩溃恢复：已清理未完成的解压目录 update\\full"); msg += "；已清理未完成的解压目录 update\\full"; }
                        catch (Exception ex2) { LauncherLog.Write("崩溃恢复：清理 update\\full 失败: " + ex2.Message); msg += "；update\\full 清理失败（" + ex2.Message + "）"; }
                    }
                    if (File.Exists(Path.Combine(upd, "full.zip"))) msg += "；保留 update\\full.zip 供诊断/重试";
                    WriteRecoveryStateFile(upd, "interrupted", msg);
                    LauncherLog.Write("崩溃恢复：" + msg);
                    return msg;
                }
                if (File.Exists(staged)) { try { File.Delete(staged); } catch (Exception) { } }
                if (tmpExists) { try { File.Delete(tmpPath); } catch (Exception) { } }
                // 无未完成更新标记时：清理上次残留的解压目录（只限 update\full；stage / backup 保留供人工重试或回滚）
                string staleFull = Path.Combine(upd, "full");
                if (Directory.Exists(staleFull))
                {
                    try { Directory.Delete(staleFull, true); LauncherLog.Write("清理残留解压目录 update\\full"); } catch (Exception) { }
                }
                return "";
            }
            catch (Exception ex) { LauncherLog.Write("启动恢复检查异常: " + ex.Message); return ""; }
        }

        private static void WriteRecoveryStateFile(string updDir, string phase, string message)
        {
            string msg = (message ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"");
            string json = "{\"phase\":\"" + phase + "\",\"percent\":-1,\"version\":\"\",\"message\":\"" + msg +
                          "\",\"at\":" + (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds + "}";
            string err;
            if (!WriteStateFileAtomic(updDir, json, out err)) LauncherLog.Write("写入恢复状态失败: " + err);
        }

        /// <summary>WIN-04：原子写 update\state.json —— 同目录写 .tmp（写完关闭句柄）→ File.Replace（目标存在）或 File.Move（目标不存在）；绝不先删唯一有效的旧状态。</summary>
        private static bool WriteStateFileAtomic(string updDir, string json, out string err)
        {
            err = "";
            string tmp = Path.Combine(updDir, "state.json.tmp");
            string dst = Path.Combine(updDir, "state.json");
            try
            {
                Directory.CreateDirectory(updDir);
                File.WriteAllText(tmp, json, new UTF8Encoding(false));
                if (File.Exists(dst))
                {
                    File.Replace(tmp, dst, null, true);
                }
                else
                {
                    File.Move(tmp, dst);
                }
                return true;
            }
            catch (Exception ex)
            {
                err = ex.Message;
                return false;
            }
        }

        /// <summary>新启动器已健康运行（服务 running）后才清理旧启动器备份与恢复副本。</summary>
        /// <summary>WIN-05F F6：清理旧启动器残留（.old.exe / .prev.exe）——兼容同名目录占位，逐项记日志，不静默失败、不误删当前 exe。</summary>
        private void TryCleanupOldLauncher()
        {
            try
            {
                string bd = (_rt != null && !string.IsNullOrEmpty(_rt.BaseDir)) ? _rt.BaseDir : AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
                string[] names = { "QYingLocal.old.exe", "QYingLocal.prev.exe" };
                for (int i = 0; i < names.Length; i++)
                {
                    string p = Path.Combine(bd, names[i]);
                    bool isDir = Directory.Exists(p);
                    bool isFile = !isDir && File.Exists(p);
                    if (!isDir && !isFile) continue;
                    try
                    {
                        if (isDir) Directory.Delete(p, true);
                        else File.Delete(p);
                        LauncherLog.Write("新启动器已健康运行，清理旧启动器备份：" + names[i] + (isDir ? "（同名目录）" : ""));
                    }
                    catch (Exception ex)
                    {
                        LauncherLog.Write("清理旧启动器残留失败（保留现场）：" + names[i] + " : " + ex.Message);
                    }
                }
            }
            catch (Exception ex) { LauncherLog.Write("清理旧启动器残留异常: " + ex.Message); }
        }

        // WIN-05F F5：自替换启动握手。旧启动器写 update\handshake.txt（每次新 GUID），
        // 新启动器只有在「服务健康（SetState running）」时才写 update\handshake.ack 回执；
        // 旧启动器见到同 id 的 ack 才退出，否则超时回滚。历史 ack 因 id 不同而无效。
        private const int HandshakeTimeoutSec = 45;

        private void WriteHandshake(string updateDir, string id, string ver)
        {
            try
            {
                Directory.CreateDirectory(updateDir);
                File.WriteAllText(Path.Combine(updateDir, "handshake.txt"), id + "\n" + (ver ?? "") + "\n", new UTF8Encoding(false));
            }
            catch (Exception ex) { LauncherLog.Write("启动握手：写 handshake.txt 失败: " + ex.Message); }
        }

        /// <summary>新启动器在服务确认健康（running）时调用：回执当前握手 id。</summary>
        private void TryAckHandshake()
        {
            try
            {
                string bd = (_rt != null && !string.IsNullOrEmpty(_rt.BaseDir)) ? _rt.BaseDir : AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
                string upd = Path.Combine(bd, "update");
                string hs = Path.Combine(upd, "handshake.txt");
                if (!File.Exists(hs)) return;
                string[] lines = File.ReadAllLines(hs, Encoding.UTF8);
                string id = lines.Length > 0 ? (lines[0] ?? "").Trim() : "";
                if (id.Length == 0) return;
                if (!ServiceControl.PingWeb()) return;
                string ver = WebInfo.Version();
                File.WriteAllText(Path.Combine(upd, "handshake.ack"),
                    id + "\n" + ver + "\n" + Process.GetCurrentProcess().Id + "\n" + DateTimeOffset.UtcNow.ToUnixTimeSeconds() + "\n",
                    new UTF8Encoding(false));
                LauncherLog.Write("启动握手：新启动器已就绪并写 ack（id=" + id.Substring(0, Math.Min(8, id.Length)) + "…，服务版本 " + ver + "）");
            }
            catch (Exception ex) { LauncherLog.Write("启动握手 ack 写入失败: " + ex.Message); }
        }

        /// <summary>旧启动器在握手超时后调用：结束未就绪的新进程、还原旧 exe、写 failed、延迟重新拉起旧版并退出。</summary>
        private void RollbackLauncher(string baseDir, string curExe, string oldExe, string ver)
        {
            try
            {
                try
                {
                    foreach (Process p in Process.GetProcessesByName("QYingLocal"))
                    {
                        try
                        {
                            if (p.Id == Process.GetCurrentProcess().Id) continue;   // 绝不动自己（当前进程就是从 curExe 路径启动的旧启动器）
                            string pp = p.MainModule.FileName;
                            if (string.Equals(pp, curExe, StringComparison.OrdinalIgnoreCase))
                            {
                                p.Kill();
                                p.WaitForExit(4000);
                                LauncherLog.Write("回滚：已结束未就绪的新启动器进程 pid=" + p.Id);
                            }
                        }
                        catch (Exception) { }
                    }
                }
                catch (Exception ex) { LauncherLog.Write("回滚：结束新进程时出错（继续）: " + ex.Message); }
                if (!File.Exists(oldExe)) { LauncherLog.Write("回滚失败：找不到旧启动器备份 " + oldExe + "，保留现场"); return; }
                string bad = curExe + ".bad-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
                // WIN-05F-I F5-NEW-2：移走坏的新启动器可能因文件仍被占用而失败 → 重试 20 次 × 1.5s（约 30s），
                // 期间旧进程保持运行、现场不变；全部失败才放弃并明确记录（绝不删除唯一可用的 QYingLocal.old.exe）。
                bool movedBad = false;
                string moveErr = "";
                for (int attempt = 1; attempt <= 20; attempt++)
                {
                    try
                    {
                        if (File.Exists(curExe)) File.Move(curExe, bad);
                        movedBad = true;
                        break;
                    }
                    catch (Exception ex)
                    {
                        moveErr = ex.Message;
                        LauncherLog.Write("回滚：移走新启动器失败（第 " + attempt + "/20 次）: " + ex.Message);
                        if (attempt < 20) { try { Thread.Sleep(1500); } catch (Exception) { } }
                    }
                }
                if (!movedBad) { LauncherLog.Write("回滚失败：多次重试仍无法移走新启动器，保留现场（" + moveErr + "）"); return; }
                try { File.Move(oldExe, curExe); }
                catch (Exception ex) { LauncherLog.Write("回滚失败：恢复旧启动器失败（保留 QYingLocal.old.exe）: " + ex.Message); return; }
                LauncherLog.Write("回滚：已恢复旧启动器 " + curExe);
                try { File.Delete(Path.Combine(baseDir, "update", "handshake.txt")); } catch (Exception) { }
                WriteUpdateState("failed", -1, ver, "新启动器未能在 " + HandshakeTimeoutSec + " 秒内就绪（没有收到启动握手回执），已恢复旧版启动器并重新启动");
                ProcessStartInfo rb = new ProcessStartInfo("cmd.exe", "/c timeout /t 2 >nul & start \"\" \"" + curExe + "\" --no-browser");
                rb.WorkingDirectory = baseDir;
                rb.CreateNoWindow = true;
                rb.UseShellExecute = false;
                rb.WindowStyle = ProcessWindowStyle.Hidden;
                try { Process.Start(rb); LauncherLog.Write("回滚：已安排延迟重新拉起旧启动器"); }
                catch (Exception ex) { LauncherLog.Write("回滚：安排拉起旧启动器失败: " + ex.Message); }
                PostUi(delegate { try { _tray.Visible = false; if (_updForm != null && !_updForm.IsDisposed) _updForm.Close(); } catch (Exception) { } Application.Exit(); });
            }
            catch (Exception ex) { LauncherLog.Write("回滚异常: " + ex.Message); }
        }

        /// <summary>WIN-05E F1：自替换成功后由「新启动器」在服务健康时接管更新收尾。
        /// 只在 state.json 的 phase 为 restart（旧启动器已完成文件替换并拉起本进程）且服务可 ping 通时执行：
        /// 清理 full.zip / patch.zip / 暂存 exe / update\backup / update\full / stage，再把状态推进到 done。
        /// 清理放在写 done 之前：中途崩溃会保留 restart，下次健康启动再自动收尾（幂等）；任何一步失败都单独记日志，不谎报成功。</summary>
        private void TryFinishSwappedUpdate()
        {
            try
            {
                string bd = (_rt != null && !string.IsNullOrEmpty(_rt.BaseDir)) ? _rt.BaseDir : AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
                string upd = Path.Combine(bd, "update");
                string st = Path.Combine(upd, "state.json");
                if (!File.Exists(st)) return;
                string txt = File.ReadAllText(st, Encoding.UTF8);
                if (txt.IndexOf("\"phase\":\"restart\"", StringComparison.Ordinal) < 0 &&
                    txt.IndexOf("\"phase\": \"restart\"", StringComparison.Ordinal) < 0) return;
                if (!ServiceControl.PingWeb())
                {
                    LauncherLog.Write("更新收尾：服务尚未就绪，暂不收尾（下次健康启动再处理）");
                    return;
                }
                string ver = WebInfo.Version();
                LauncherLog.Write("接管更新收尾（上次更新阶段 restart，新启动器已健康运行，服务版本 " + ver + "）");
                int failed = 0;
                string[] files = { "full.zip", "patch.zip", "full.zip.part", "patch.zip.part", "QYingLocal.new.exe" };
                for (int i = 0; i < files.Length; i++)
                {
                    string p = Path.Combine(upd, files[i]);
                    try
                    {
                        if (File.Exists(p)) { File.Delete(p); LauncherLog.Write("更新收尾：已删除 update\\" + files[i]); }
                    }
                    catch (Exception ex) { failed++; LauncherLog.Write("更新收尾：删除 update\\" + files[i] + " 失败（保留现场）: " + ex.Message); }
                }
                string[] dirs = { "backup", "full", "stage", "patch" };
                for (int i = 0; i < dirs.Length; i++)
                {
                    string p = Path.Combine(upd, dirs[i]);
                    try
                    {
                        if (Directory.Exists(p)) { Directory.Delete(p, true); LauncherLog.Write("更新收尾：已删除 update\\" + dirs[i] + "\\"); }
                    }
                    catch (Exception ex) { failed++; LauncherLog.Write("更新收尾：删除 update\\" + dirs[i] + "\\ 失败（保留现场）: " + ex.Message); }
                }
                WriteUpdateState("done", 100, ver, "更新完成：已切换到 v" + ver + "（新启动器完成收尾）");
                if (failed > 0) LauncherLog.Write("更新完成：状态已推进到 done（v" + ver + "），但有 " + failed + " 项清理失败（见上面逐项日志）");
                else LauncherLog.Write("更新完成：状态已推进到 done（v" + ver + "），安装包 / 暂存 / 备份 / 解压目录已清理");
            }
            catch (Exception ex) { LauncherLog.Write("更新收尾异常: " + ex.Message); }
        }

        private void WriteUpdateState(string phase, int percent, string ver, string message)
        {
            try
            {
                string dir = Path.Combine(_rt.BaseDir, "update");
                Directory.CreateDirectory(dir);
                string msg = (message ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", " ").Replace("\n", " ");
                string json = "{\"phase\":\"" + phase + "\",\"percent\":" + percent + ",\"version\":\"" + (ver ?? "") +
                              "\",\"message\":\"" + msg + "\",\"at\":" + (long)(DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds + "}";
                string werr;
                if (!WriteStateFileAtomic(dir, json, out werr)) LauncherLog.Write("写入更新状态失败(" + phase + "): " + werr);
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

        /// <summary>补丁文件校验（QyJson 严格解析）：files[] 不能为空；path 必须在暂存目录内且不重复；可选 size 与必填 sha256 逐一比对。</summary>
        private static bool VerifyPatchFiles(string stage, Dictionary<string, object> pobj, out string error)
        {
            error = "";
            List<object> files;
            try { files = QyJson.OptArr(pobj, "files"); }
            catch (QyJsonException ex) { error = ex.Message; return false; }
            if (files == null || files.Count == 0) { error = "patch.json 缺少 files"; return false; }
            string stageFull = Path.GetFullPath(stage).TrimEnd('\\') + "\\";
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < files.Count; i++)
            {
                Dictionary<string, object> f = files[i] as Dictionary<string, object>;
                if (f == null) { error = "files[" + i + "] 不是对象"; return false; }
                string rel;
                string sha;
                try
                {
                    rel = QyJson.GetStr(f, "path");
                    sha = QyJson.GetStr(f, "sha256");
                }
                catch (QyJsonException ex) { error = "files[" + i + "]: " + ex.Message; return false; }
                if (!QyManifest.IsValidSha256(sha)) { error = "files[" + i + "].sha256 非法"; return false; }
                string norm = rel.Replace('\\', '/');
                if (norm.Length == 0 || norm.StartsWith("/") || norm.IndexOf(':') >= 0) { error = "files[" + i + "].path 非法: " + rel; return false; }
                string[] segs = norm.Split('/');
                for (int k = 0; k < segs.Length; k++)
                {
                    if (segs[k].Length == 0 || segs[k] == "." || segs[k] == "..") { error = "files[" + i + "].path 越界: " + rel; return false; }
                }
                if (!seen.Add(norm)) { error = "files[" + i + "].path 重复: " + rel; return false; }
                string full = Path.GetFullPath(Path.Combine(stage, norm.Replace('/', '\\')));
                if (!full.StartsWith(stageFull, StringComparison.OrdinalIgnoreCase)) { error = "files[" + i + "].path 越出暂存目录: " + rel; return false; }
                if (!File.Exists(full)) { error = "补丁缺少文件: " + rel; return false; }
                long fsize;
                try
                {
                    if (QyJson.TryGetOptLong(f, "size", out fsize))
                    {
                        if (fsize < 0) { error = "files[" + i + "].size 非法"; return false; }
                        if (new FileInfo(full).Length != fsize) { error = "文件大小不一致: " + rel; return false; }
                    }
                }
                catch (QyJsonException ex) { error = "files[" + i + "]: " + ex.Message; return false; }
                if (!string.Equals(QyHttp.Sha256File(full), sha.ToLowerInvariant(), StringComparison.Ordinal))
                {
                    error = "文件 sha256 不一致: " + rel;
                    return false;
                }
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
            lock (_updateGate)
            {
                if (_nativeBusy)
            {
                // WIN-05F UI-01：更新进行中再点更新入口（托盘「检查更新…」/ 网页一键更新）→ 把被隐藏/最小化的进度窗叫回来
                try
                {
                    if (_updForm != null && !_updForm.IsDisposed)
                    {
                        if (_updForm.WindowState == FormWindowState.Minimized) _updForm.WindowState = FormWindowState.Normal;
                        _updForm.Show();
                        _updForm.BringToFront();
                    }
                }
                catch (Exception) { }
                return;
            }
                if (_state == "starting" || _state == "stopping" || _state == "restarting" || _state == "updating") return;
                _nativeBusy = true;
            }
            LauncherLog.Write("开始检查更新（启动器原生）");
            SetState("updating", "正在检查更新…");
            try
            {
                if (_updForm == null || _updForm.IsDisposed) _updForm = new UpdForm();
                _updForm.SetPhase("check", -1, "正在读取更新源…");
                _updForm.Show();
                _updForm.BringToFront();
            }
            catch (Exception) { }
            Thread t = new Thread(delegate() { RunNativeUpdate(); });
            t.IsBackground = true;
            t.Start();
        }

        private static string HttpPostJsonLocal(string path, string jsonBody, int timeoutMs, out int status)
        {
            status = 0;
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:8070" + path);
                req.Method = "POST";
                req.ContentType = "application/json; charset=utf-8";
                req.Proxy = null;
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
                req.KeepAlive = false;
                byte[] data = new UTF8Encoding(false).GetBytes(jsonBody ?? "{}");
                req.ContentLength = data.Length;
                using (Stream s = req.GetRequestStream()) { s.Write(data, 0, data.Length); }
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                using (StreamReader sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                {
                    status = (int)resp.StatusCode;
                    return sr.ReadToEnd();
                }
            }
            catch (WebException we)
            {
                HttpWebResponse wr = we.Response as HttpWebResponse;
                if (wr != null)
                {
                    status = (int)wr.StatusCode;
                    try
                    {
                        using (StreamReader sr = new StreamReader(wr.GetResponseStream(), Encoding.UTF8))
                        {
                            return sr.ReadToEnd();
                        }
                    }
                    catch (Exception) { }
                }
                return null;
            }
            catch (Exception) { return null; }
        }

        /// <summary>向 Python 服务申请更新锁（原子闸门）：成功返回 token；失败返回空字符串并给出原因。</summary>
        private static string AcquireServerUpdateLock(out string error, out bool legacyServer)
        {
            error = "";
            legacyServer = false;
            string body = "{\"owner\":\"launcher\",\"pid\":" + Process.GetCurrentProcess().Id + "}";
            int st;
            string resp = HttpPostJsonLocal("/api/update/lock/acquire", body, 5000, out st);
            // WIN-05F-I F5-NEW-3：旧版页面服务（如 v1.27）没有 /api/update/lock 接口（404/405/501）→ 兼容模式继续，不吞其它错误
            if (st == 404 || st == 405 || st == 501) { legacyServer = true; return ""; }
            if (resp == null)
            {
                error = (st > 0) ? ("页面服务返回 HTTP " + st) : "页面服务没有响应";
                return "";
            }
            object root;
            string perr;
            if (!QyJson.TryParse(resp, out root, out perr)) { error = "更新锁响应不是合法 JSON"; return ""; }
            Dictionary<string, object> d = root as Dictionary<string, object>;
            if (d == null) { error = "更新锁响应结构异常"; return ""; }
            bool ok = false;
            try { ok = QyJson.GetBool(d, "ok"); }
            catch (QyJsonException) { ok = false; }
            if (!ok)
            {
                string em = "";
                try { em = QyJson.OptStr(d, "error") ?? ""; }
                catch (QyJsonException) { }
                // WIN-05-FIX D4：服务端在 409 里附带 hint（恢复建议）。把它拼在原因后面，窗口里就能看到怎么恢复，
                // 不再只是一句「更新已在进行中」。error 字段本身保持稳定文案（机器可读）。
                string hint = "";
                try { hint = QyJson.OptStr(d, "hint") ?? ""; }
                catch (QyJsonException) { }
                error = em.Length > 0 ? em : ("更新锁申请失败（HTTP " + st + "）");
                if (hint.Length > 0) error = error + "。" + hint;
                return "";
            }
            string token = "";
            try { token = QyJson.GetStr(d, "token"); }
            catch (QyJsonException) { }
            if (token.Length == 0) { error = "更新锁响应缺少 token"; return ""; }
            return token;
        }

        private static void ReleaseServerUpdateLock(string token)
        {
            try
            {
                string body = "{\"token\":\"" + token.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"}";
                int st;
                string resp = HttpPostJsonLocal("/api/update/lock/release", body, 3000, out st);
                if (resp == null)
                {
                    LauncherLog.Write("释放更新锁：服务端未响应（HTTP " + st + "，服务可能正在重启/已停止，锁随进程消失）");
                    return;
                }
                LauncherLog.Write("释放更新锁：HTTP " + st);
            }
            catch (Exception ex) { LauncherLog.Write("释放更新锁异常: " + ex.Message); }
        }

        /// <summary>更新结束后按真实服务状态恢复运行/停止状态，不无条件写 running。</summary>
        private void RestoreStateAfterUpdate()
        {
            bool webOk = false;
            bool childAlive = false;
            try { webOk = ServiceControl.PingWeb(); } catch (Exception) { }
            try { Process p = _child; childAlive = (p != null && !p.HasExited); } catch (Exception) { childAlive = false; }
            PostUi(delegate
            {
                if (_disposed) return;
                if (_state != "updating") return;
                _pingFails = 0;
                if (webOk || childAlive) SetState("running", null);
                else SetState("stopped", null);
            });
        }

        private enum QyPatchFlowResult { Updated = 0, FallbackFull = 1, Aborted = 2 }

        private sealed class QyManifestSource
        {
            public string Name;
            public string Url;
            public string Accept;
            public bool GiteeEnvelope;
        }

        private static string ParsePingVersion(string body)
        {
            if (string.IsNullOrEmpty(body)) return "";
            object root;
            string err;
            if (!QyJson.TryParse(body, out root, out err)) return "";
            Dictionary<string, object> d = root as Dictionary<string, object>;
            if (d == null) return "";
            try { return QyJson.GetStr(d, "version"); }
            catch (QyJsonException) { return ""; }
        }

        private static QyManifestInfo TryFetchManifest(QyManifestSource src, System.Net.IWebProxy proxy, out string error, out QyFetchStatus fetchStatus)
        {
            error = "";
            fetchStatus = QyFetchStatus.Ok;
            string body = QyHttp.GetString(src.Url, QyUrlKind.ManifestSource, src.Accept, 12000, proxy, QyHttp.MaxManifestBytes, out fetchStatus, out error);
            if (body == null)
            {
                if (error.Length == 0) error = "请求失败（" + fetchStatus + "）";
                return null;
            }
            string manifestText = body;
            if (src.GiteeEnvelope)
            {
                string derr;
                if (!QyManifest.DecodeGiteeEnvelope(body, out manifestText, out derr)) { error = derr; return null; }
            }
            object root;
            string jerr;
            if (!QyJson.TryParse(manifestText, out root, out jerr)) { error = "清单不是合法 JSON: " + jerr; return null; }
            QyManifestInfo info;
            string verr;
            if (!QyManifest.TryValidate(root, out info, out verr)) { error = "清单校验失败: " + verr; return null; }
            info.SourceName = src.Name;
            info.SourceUrl = src.Url;
            return info;
        }

        /// <summary>
        /// 清单获取顺序：github-raw → github-api → gitee-raw → gitee-api。
        /// 只有 HTTP 状态、URL 安全、JSON 解析、字段/版本/资产地址/sha 校验全部通过才算有效清单。
        /// 第一个有效且版本高于当前的清单立即采纳（保留 GitHub 优先）；有效但不高于当前则继续问下一来源（规避 raw CDN 旧缓存）。
        /// 重定向安全校验失败（非授权域名 / 超限 / 降级）直接终止，不再尝试其它来源。
        /// </summary>
        private QyManifestInfo ResolveManifest(string cur, System.Net.IWebProxy proxy, out string errors)
        {
            errors = "";
            List<QyManifestSource> sources = new List<QyManifestSource>();
            string envUrl = Environment.GetEnvironmentVariable("QINGYING_UPDATE_URL");
            if (!string.IsNullOrEmpty(envUrl))
            {
                Uri u;
                string uerr;
                if (!QyUrl.Validate(envUrl, QyUrlKind.ManifestSource, out u, out uerr))
                {
                    errors = "QINGYING_UPDATE_URL 未通过安全校验（" + uerr + "）";
                    return null;
                }
                QyManifestSource es = new QyManifestSource();
                es.Name = "env";
                es.Url = envUrl;
                es.Accept = null;
                es.GiteeEnvelope = false;
                sources.Add(es);
            }
            else
            {
                QyManifestSource s1 = new QyManifestSource();
                s1.Name = "github-raw";
                s1.Url = DefaultUpdateUrl;
                sources.Add(s1);
                QyManifestSource s2 = new QyManifestSource();
                s2.Name = "github-api";
                s2.Url = "https://api.github.com/repos/RintoTan/QYing-Local/contents/version.json";
                s2.Accept = "application/vnd.github.raw";
                sources.Add(s2);
                QyManifestSource s3 = new QyManifestSource();
                s3.Name = "gitee-raw";
                s3.Url = "https://gitee.com/rinto-tan/qying-local/raw/main/version.json";
                sources.Add(s3);
                QyManifestSource s4 = new QyManifestSource();
                s4.Name = "gitee-api";
                s4.Url = "https://gitee.com/api/v5/repos/rinto-tan/qying-local/contents/version.json?ref=main";
                s4.GiteeEnvelope = true;
                sources.Add(s4);
            }

            QyManifestInfo best = null;
            List<string> errs = new List<string>();
            for (int i = 0; i < sources.Count; i++)
            {
                QyManifestSource s = sources[i];
                string e;
                QyFetchStatus fst;
                QyManifestInfo m = TryFetchManifest(s, proxy, out e, out fst);
                if (m == null)
                {
                    LauncherLog.Write("更新源 " + s.Name + " 不可用: " + e);
                    if (fst == QyFetchStatus.UnsafeUrl || fst == QyFetchStatus.TooManyRedirects)
                    {
                        errors = "更新源 " + s.Name + " 重定向安全校验失败（" + e + "）";
                        return null;
                    }
                    errs.Add(s.Name + ": " + e);
                    continue;
                }
                LauncherLog.Write("更新源 " + s.Name + " 有效：version=" + m.Version);
                if (best == null || CompareVer(m.Version, best.Version) > 0) best = m;
                if (CompareVer(m.Version, cur) > 0) return m;
            }
            errors = string.Join("；", errs.ToArray());
            return best;
        }

        /// <summary>
        /// 资产下载：主地址失败（网络 / HTTP 错误 / 传输中断）尝试备用地址（必须同 sha256 与 size）；
        /// size / sha 不匹配、重定向安全失败立即返回，绝不换源也不降级为无校验安装。
        /// </summary>
        private static QyDownloadStatus DownloadAsset(QyAsset a, string label, string dest, System.Net.IWebProxy proxy, QyDownloadProgress progress, out string note)
        {
            note = "";
            string err;
            QyDownloadStatus st = QyHttp.Download(a.Url, QyUrlKind.Asset, dest, a.Size, a.Sha256, proxy, progress, out err);
            LauncherLog.Write(label + "主地址下载结果: " + st + (err.Length > 0 ? "（" + err + "）" : ""));
            if (st == QyDownloadStatus.Ok) return st;
            if (st == QyDownloadStatus.SizeMismatch || st == QyDownloadStatus.ShaMismatch || st == QyDownloadStatus.Security)
            {
                note = err;
                return st;
            }
            if (string.IsNullOrEmpty(a.UrlAlt))
            {
                note = err;
                return st;
            }
            LauncherLog.Write(label + "主地址失败，尝试备用地址");
            string err2;
            QyDownloadStatus st2 = QyHttp.Download(a.UrlAlt, QyUrlKind.Asset, dest, a.Size, a.Sha256, proxy, progress, out err2);
            LauncherLog.Write(label + "备用地址下载结果: " + st2 + (err2.Length > 0 ? "（" + err2 + "）" : ""));
            note = st2 == QyDownloadStatus.Ok ? "" : err2;
            return st2;
        }

        /// <summary>补丁应用失败后的回滚完整性校验：白名单内文件逐一比对备份（或确认新增文件已移除）。仅检查补丁白名单路径，不触碰用户数据。</summary>
        private static bool VerifyPatchRollback(string baseDir, string stage)
        {
            try
            {
                if (!Directory.Exists(stage)) return false;
                string stageFull = Path.GetFullPath(stage).TrimEnd('\\') + "\\";
                string[] files = Directory.GetFiles(stage, "*", SearchOption.AllDirectories);
                int checkedCount = 0;
                foreach (string f in files)
                {
                    string rel = f.Substring(stageFull.Length).Replace('\\', '/');
                    if (string.Equals(rel, "patch.json", StringComparison.OrdinalIgnoreCase)) continue;
                    if (!PatchApplier.IsAllowed(rel)) continue;   // 越界 / 不允许路径绝不在回滚校验里删除或覆盖
                    string dst = Path.Combine(baseDir, rel.Replace('/', '\\'));
                    string bak = Path.Combine(baseDir, Path.Combine(Path.Combine("update", "backup"), rel.Replace('/', '\\')));
                    if (File.Exists(bak))
                    {
                        if (!File.Exists(dst)) return false;
                        if (!string.Equals(QyHttp.Sha256File(dst), QyHttp.Sha256File(bak), StringComparison.Ordinal)) return false;
                    }
                    else
                    {
                        if (File.Exists(dst))
                        {
                            try { File.Delete(dst); }
                            catch (Exception) { return false; }
                        }
                        if (File.Exists(dst)) return false;
                    }
                    checkedCount++;
                }
                if (checkedCount == 0) return false;
                string stagedNew = Path.Combine(baseDir, Path.Combine(Path.Combine("update", "QYingLocal.new.exe")));
                try { if (File.Exists(stagedNew)) File.Delete(stagedNew); }
                catch (Exception) { return false; }
                return true;
            }
            catch (Exception ex)
            {
                LauncherLog.Write("回滚校验异常: " + ex.Message);
                return false;
            }
        }

        /// <summary>
        /// 安全替换启动器：先把当前 exe 复制为 QYingLocal.prev.exe 作为恢复点；当前 exe 改名为 old.exe，再放入新 exe；
        /// 任一步失败即回退 old→cur；拉起新启动器失败同样恢复旧 exe。old.exe 只在新启动器健康运行后清理。
        /// </summary>
        private bool TryReplaceLauncher(string baseDir, string stagedExe, string latest, out string note)
        {
            note = "";
            string curExe = "";
            string oldExe = "";
            try
            {
                curExe = System.Reflection.Assembly.GetExecutingAssembly().Location;
                oldExe = Path.Combine(baseDir, "QYingLocal.old.exe");
                string prevExe = Path.Combine(baseDir, "QYingLocal.prev.exe");
                TryDeletePath(prevExe);
                File.Copy(curExe, prevExe, true);
                TryDeletePath(oldExe);
                File.Move(curExe, oldExe);
                try
                {
                    File.Move(stagedExe, curExe);
                }
                catch (Exception exMove)
                {
                    LauncherLog.Write("写入新启动器失败，回滚旧启动器: " + exMove.Message);
                    try { if (!File.Exists(curExe) && File.Exists(oldExe)) File.Move(oldExe, curExe); }
                    catch (Exception exRb) { LauncherLog.Write("恢复旧启动器失败（保留 QYingLocal.old.exe）: " + exRb.Message); }
                    note = "写入新启动器失败，继续使用旧版";
                    return false;
                }
                string hid = Guid.NewGuid().ToString("N");
                LauncherLog.Write("启动器已替换为新版，重新拉起（启动握手 id=" + hid.Substring(0, 8) + "…）");
                WriteHandshake(Path.Combine(baseDir, "update"), hid, latest);
                UpdShow("restart", 100, "启动器已更新，正在重新载入…");
                // WIN-05F-I F5-NEW-1：移交单实例所有权。旧启动器在等待 ACK 期间必须释放单实例互斥锁，
                // 否则新启动器会被判为「重复实例」直接退出，永远写不出 ACK（死锁）。释放须由持有锁的 UI 主线程执行。
                bool lockHandedOff = false;
                try
                {
                    using (ManualResetEvent handoffDone = new ManualResetEvent(false))
                    {
                        PostUi(delegate { try { lockHandedOff = Program.ReleaseInstanceLock(); } catch (Exception) { } handoffDone.Set(); });
                        handoffDone.WaitOne(4000);
                    }
                }
                catch (Exception) { }
                LauncherLog.Write(lockHandedOff ? "启动握手：已释放单实例锁，交由新启动器接管（旧进程仅作握手看护）" : "启动握手：释放单实例锁失败（新启动器可能被判为重复实例）");
                ProcessStartInfo psi = new ProcessStartInfo("cmd.exe", "/c timeout /t 2 >nul & start \"\" \"" + curExe + "\" --no-browser");
                psi.CreateNoWindow = true;
                psi.UseShellExecute = false;
                psi.WindowStyle = ProcessWindowStyle.Hidden;
                try
                {
                    Process.Start(psi);
                }
                catch (Exception exStart)
                {
                    LauncherLog.Write("拉起新启动器失败，恢复旧启动器: " + exStart.Message);
                    try
                    {
                        if (File.Exists(curExe)) File.Delete(curExe);
                        if (File.Exists(oldExe)) File.Move(oldExe, curExe);
                    }
                    catch (Exception exRb2) { LauncherLog.Write("恢复旧启动器失败（保留 QYingLocal.old.exe）: " + exRb2.Message); }
                    note = "拉起新启动器失败，已尝试恢复旧版";
                    return false;
                }
                // WIN-05F F5：等新启动器写回执（只有新 exe 起来且服务健康才写），超时/无效回执即自动回滚旧版
                string ackp = Path.Combine(baseDir, "update", "handshake.ack");
                DateTime deadline = DateTime.Now.AddSeconds(HandshakeTimeoutSec);
                bool acked = false;
                while (DateTime.Now < deadline)
                {
                    if (File.Exists(ackp))
                    {
                        try
                        {
                            string[] al = File.ReadAllLines(ackp, Encoding.UTF8);
                            if (al.Length > 0 && string.Equals((al[0] ?? "").Trim(), hid, StringComparison.Ordinal)) { acked = true; break; }
                        }
                        catch (Exception) { }
                    }
                    Thread.Sleep(300);
                }
                if (acked)
                {
                    LauncherLog.Write("启动握手成功：已收到新启动器回执（id=" + hid.Substring(0, 8) + "…），旧启动器退出");
                    // WIN-05F-I：握手成功后清掉握手文件，避免下次启动重复写 ack
                    try { File.Delete(Path.Combine(baseDir, "update", "handshake.txt")); } catch (Exception) { }
                    try { File.Delete(ackp); } catch (Exception) { }
                    PostUi(delegate { try { _tray.Visible = false; if (_updForm != null && !_updForm.IsDisposed) _updForm.Close(); } catch (Exception) { } Application.Exit(); });
                    return true;
                }
                LauncherLog.Write("启动握手超时（" + HandshakeTimeoutSec + " 秒内没收到新启动器回执），自动回滚旧启动器");
                RollbackLauncher(baseDir, curExe, oldExe, latest);
                return true;
            }
            catch (Exception ex)
            {
                LauncherLog.Write("替换启动器失败（保留旧启动器）: " + ex.Message);
                try { if (curExe.Length > 0 && oldExe.Length > 0 && !File.Exists(curExe) && File.Exists(oldExe)) File.Move(oldExe, curExe); }
                catch (Exception) { }
                note = ex.Message;
                return false;
            }
        }

        private QyPatchFlowResult RunPatchFlow(QyManifestInfo manifest, QyPatchInfo patch, string cur, out string note)
        {
            note = "";
            string baseDir = _rt.BaseDir;
            string upd = Path.Combine(baseDir, "update");
            string stage = Path.Combine(upd, "stage");
            string zip = Path.Combine(upd, "patch.zip");
            string latest = manifest.Version;
            QyAsset a = patch.Asset;
            System.Net.IWebProxy proxy = ReadProxy(baseDir);

            UpdShow("download", 0, "正在下载 v" + latest + " 的增量补丁…");
            string dlNote;
            QyDownloadStatus dst = DownloadAsset(a, "补丁", zip, proxy, delegate(int pct, long got, long total)
            {
                long tot = total > 0 ? total : got;
                UpdShow("download", pct, "正在下载补丁 " + pct + "%（" + (got / 1024) + " / " + (tot / 1024) + " KB）");
            }, out dlNote);
            if (dst == QyDownloadStatus.Security)
            {
                TryDeletePath(zip);
                FailUpdate("补丁下载地址重定向校验失败（" + dlNote + "），已终止。");
                return QyPatchFlowResult.Aborted;
            }
            if (dst == QyDownloadStatus.SizeMismatch || dst == QyDownloadStatus.ShaMismatch)
            {
                // WIN-05F-K K2：补丁完整性校验失败 → 立即丢弃不可信补丁（不解压、不安装）；
                // 与「损坏补丁」统一：若清单带有效全量包（必填 url + sha256，已在清单校验阶段强校验），改走完整包流程，
                // 由 RunFullFlow 独立下载并独立做 SHA256 校验，失败即停止并保留旧版本。
                TryDeletePath(zip);
                LauncherLog.Write("补丁完整性校验失败（" + dlNote + "），已丢弃补丁，改用完整包更新（完整包将独立校验 SHA256）");
                note = "补丁完整性校验失败（" + dlNote + "）";
                return QyPatchFlowResult.FallbackFull;
            }
            if (dst != QyDownloadStatus.Ok)
            {
                TryDeletePath(zip);
                note = "补丁下载失败（" + dlNote + "）";
                return QyPatchFlowResult.FallbackFull;
            }

            // WIN-04：解压前先做全条目预检（这一步只读 ZIP，不创建/写入 stage）；预检不通过零写入
            string pzerr;
            if (!QyZip.Precheck(zip, stage, out pzerr))
            {
                LauncherLog.Write("补丁包预检未通过: " + pzerr);
                TryDeletePath(zip);
                note = "补丁包预检未通过（" + pzerr + "）";
                return QyPatchFlowResult.FallbackFull;
            }
            // WIN-05F-K K1：补丁解压前同样落盘阶段（unzip），强杀后可识别为解压中断
            UpdShow("unzip", 0, "正在解压补丁…");
            try
            {
                TryDeletePath(stage);
                Directory.CreateDirectory(stage);
                System.IO.Compression.ZipFile.ExtractToDirectory(zip, stage);
            }
            catch (Exception ex)
            {
                LauncherLog.Write("补丁包解压失败: " + ex.Message);
                TryDeletePath(stage);
                bool pCleanFailed = Directory.Exists(stage);
                if (pCleanFailed) LauncherLog.Write("清理补丁暂存目录失败: " + stage);
                TryDeletePath(zip);
                note = "补丁包无法解压" + (pCleanFailed ? "（暂存目录清理失败）" : "");
                return QyPatchFlowResult.FallbackFull;
            }

            string pjsonPath = Path.Combine(stage, "patch.json");
            if (!File.Exists(pjsonPath))
            {
                TryDeletePath(stage);
                TryDeletePath(zip);
                note = "补丁包缺少 patch.json";
                return QyPatchFlowResult.FallbackFull;
            }
            string pjson = "";
            try { pjson = File.ReadAllText(pjsonPath, Encoding.UTF8); }
            catch (Exception ex) { LauncherLog.Write("读取 patch.json 失败: " + ex.Message); }
            object proot;
            string perr;
            Dictionary<string, object> pobj = null;
            if (pjson.Length > 0 && QyJson.TryParse(pjson, out proot, out perr)) pobj = proot as Dictionary<string, object>;
            if (pobj == null)
            {
                TryDeletePath(stage);
                TryDeletePath(zip);
                note = "patch.json 不是合法 JSON 对象";
                return QyPatchFlowResult.FallbackFull;
            }
            string pver;
            string pfrom;
            try { pver = QyJson.GetStr(pobj, "version"); pfrom = QyJson.GetStr(pobj, "from"); }
            catch (QyJsonException ex)
            {
                TryDeletePath(stage);
                TryDeletePath(zip);
                note = "patch.json 字段异常: " + ex.Message;
                return QyPatchFlowResult.FallbackFull;
            }
            if (!string.Equals(pver, latest, StringComparison.Ordinal) || !string.Equals(pfrom, cur, StringComparison.Ordinal))
            {
                TryDeletePath(stage);
                TryDeletePath(zip);
                note = "补丁清单版本不匹配（期望 " + cur + "→" + latest + "，实际 " + pfrom + "→" + pver + "）";
                return QyPatchFlowResult.FallbackFull;
            }
            UpdShow("verify", 100, "正在校验补丁里的文件…");
            string verr;
            if (!VerifyPatchFiles(stage, pobj, out verr))
            {
                TryDeletePath(stage);
                TryDeletePath(zip);
                note = "补丁文件校验失败（" + verr + "）";
                return QyPatchFlowResult.FallbackFull;
            }
            TryDeletePath(pjsonPath);

            UpdShow("stop", 100, "正在停止清影服务…");
            try
            {
                _expectedExit = true;
                Process p = _child;
                _child = null;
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
                bool rb = PatchApplier.Restore(baseDir, Path.Combine(upd, "backup"), null);
                bool rbOk = rb && VerifyPatchRollback(baseDir, stage);
                if (rbOk)
                {
                    LauncherLog.Write("补丁应用失败，回滚校验通过，转完整包更新");
                    TryDeletePath(zip);
                    note = "补丁应用失败，已回滚";
                    return QyPatchFlowResult.FallbackFull;
                }
                FailUpdate("补丁安装失败且回滚校验未通过，已停止自动更新，请手动检查（详见启动器日志）。");
                return QyPatchFlowResult.Aborted;
            }
            UpdShow("start", 100, "正在启动 v" + latest + "…");
            DoStart(true);
            bool healthy = false;
            for (int i = 0; i < 20; i++)
            {
                Thread.Sleep(1000);
                int c2;
                string pj = HttpGetText("http://127.0.0.1:8070/api/ping", 2500, out c2);
                if (ParsePingVersion(pj) == latest) { healthy = true; break; }
            }
            if (!healthy)
            {
                LauncherLog.Write("新版本启动自检失败，回滚到 v" + cur);
                UpdShow("rollback", 100, "新版本没有正常启动，正在回滚到 v" + cur + "…");
                try { ServiceControl.KillTree(_child); } catch (Exception) { }
                try { ServiceControl.StopAll(_rt); } catch (Exception) { }
                bool prb = PatchApplier.Restore(baseDir, Path.Combine(upd, "backup"), null);
                if (prb) DoStart(true);
                FailUpdate(prb ? ("v" + latest + " 启动失败，已回滚到 v" + cur + "（详见启动器日志）。")
                               : ("v" + latest + " 启动失败，且回滚未确认成功：请保留 update\\backup 并查看启动器日志，可能需要手动恢复。"));
                return QyPatchFlowResult.Aborted;
            }
            // v1.8：新版本自检通过 → 若补丁带了新启动器，改名让位 + 写入新 exe + 延迟拉起新启动器
            bool exeNote = false;
            string stagedExe = PatchApplier.StagedExe;
            if (!string.IsNullOrEmpty(stagedExe) && File.Exists(stagedExe))
            {
                string rnote;
                if (TryReplaceLauncher(baseDir, stagedExe, latest, out rnote))
                {
                    return QyPatchFlowResult.Updated;
                }
                exeNote = true;
            }
            TryDeletePath(Path.Combine(upd, "backup"));
            TryDeletePath(Path.Combine(upd, "pending.txt"));
            TryDeletePath(Path.Combine(upd, "pending.json"));
            TryDeletePath(Path.Combine(upd, "patch.zip"));
            LauncherLog.Write("已更新到 v" + latest);
            UpdShow("done", 100, "已更新到 v" + latest + (exeNote ? "（启动器仍是旧版）" : ""));
            CloseUpdLater(2200);
            return QyPatchFlowResult.Updated;
        }

        private void RunFullFlow(QyManifestInfo manifest, string cur)
        {
            string baseDir = _rt.BaseDir;
            string upd = Path.Combine(baseDir, "update");
            string latest = manifest.Version;
            QyAsset z = manifest.Zip;
            System.Net.IWebProxy zproxy = ReadProxy(baseDir);
            string zfile = Path.Combine(upd, "full.zip");
            string zdir = Path.Combine(upd, "full");
            long zmb = z.Size;
            string zsizeTxt = zmb > 0 ? ("约 " + Math.Max(1, zmb / 1048576) + " MB") : "完整包";
            UpdShow("download", 0, "该版本需完整包更新：正在下载 v" + latest + "（" + zsizeTxt + "）…");
            string dlNote;
            QyDownloadStatus dst = DownloadAsset(z, "完整包", zfile, zproxy, delegate(int pct, long got, long total)
            {
                long tot = total > 0 ? total : got;
                UpdShow("download", pct, "正在下载完整包 " + pct + "%（" + (got / 1048576) + " / " + (tot / 1048576) + " MB）");
            }, out dlNote);
            if (dst != QyDownloadStatus.Ok)
            {
                TryDeletePath(zfile);
                if (dst == QyDownloadStatus.Security) FailUpdate("完整包下载地址重定向校验失败（" + dlNote + "），已终止。");
                else if (dst == QyDownloadStatus.SizeMismatch || dst == QyDownloadStatus.ShaMismatch) FailUpdate("完整包完整性校验失败（" + dlNote + "），已丢弃，未做任何安装。");
                else FailUpdate("完整包下载失败（" + dlNote + "）：检查网络 / 代理后重试。");
                return;
            }
            // WIN-04：完整包同样先全条目预检（只读 ZIP，不写盘）；预检不通过零写入
            string fzerr;
            if (!QyZip.Precheck(zfile, zdir, out fzerr))
            {
                LauncherLog.Write("完整包预检未通过: " + fzerr);
                TryDeletePath(zfile);
                FailUpdate("完整包预检未通过（" + fzerr + "），已放弃，原版本不受影响。");
                return;
            }
            // WIN-05F-K K1：解压前先把阶段落盘（unzip），否则进程被强杀后恢复只能看到 download 100%
            UpdShow("unzip", 0, "正在解压完整包（" + zsizeTxt + "）…");
            try
            {
                TryDeletePath(zdir);
                Directory.CreateDirectory(zdir);
                System.IO.Compression.ZipFile.ExtractToDirectory(zfile, zdir);
            }
            catch (Exception ex)
            {
                LauncherLog.Write("完整包解压失败: " + ex.Message);
                TryDeletePath(zdir);
                if (Directory.Exists(zdir)) LauncherLog.Write("清理完整包暂存目录失败: " + zdir);
                TryDeletePath(zfile);
                FailUpdate("完整包解压失败" + (Directory.Exists(zdir) ? "（暂存目录清理失败）" : "") + "，已放弃，原版本不受影响。");
                return;
            }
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
                Process pz = _child;
                _child = null;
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
                bool rb = PatchApplier.Restore(baseDir, Path.Combine(upd, "backup"), null);
                if (rb) DoStart(true);
                FailUpdate(rb ? "完整包安装失败，已恢复原版本并重新启动（详见启动器日志）。"
                              : "完整包安装失败且回滚未确认成功：请保留 update\\backup 并手动检查（详见启动器日志）。");
                return;
            }
            UpdShow("start", 100, "正在启动 v" + latest + "…");
            DoStart(true);
            bool zHealthy = false;
            for (int zi2 = 0; zi2 < 25; zi2++)
            {
                Thread.Sleep(1000);
                int zc;
                string zpj = HttpGetText("http://127.0.0.1:8070/api/ping", 2500, out zc);
                if (ParsePingVersion(zpj) == latest) { zHealthy = true; break; }
            }
            if (!zHealthy)
            {
                LauncherLog.Write("完整包更新后自检失败，回滚");
                UpdShow("rollback", 100, "新版本没有正常启动，正在回滚到 v" + cur + "…");
                try { ServiceControl.KillTree(_child); } catch (Exception) { }
                try { ServiceControl.StopAll(_rt); } catch (Exception) { }
                bool zrb = PatchApplier.Restore(baseDir, Path.Combine(upd, "backup"), null);
                if (zrb) DoStart(true);
                FailUpdate(zrb ? ("v" + latest + " 启动失败，已回滚到 v" + cur + "（详见启动器日志）。")
                               : ("v" + latest + " 启动失败，且回滚未确认成功：请保留 update\\backup 并查看启动器日志，可能需要手动恢复。"));
                return;
            }
            bool zExeNote = false;
            string zStaged = PatchApplier.StagedExe;
            if (!string.IsNullOrEmpty(zStaged) && File.Exists(zStaged))
            {
                string znote;
                if (TryReplaceLauncher(baseDir, zStaged, latest, out znote))
                {
                    return;
                }
                zExeNote = true;
            }
            TryDeletePath(Path.Combine(upd, "backup"));
            TryDeletePath(zdir);
            TryDeletePath(zfile);
            TryDeletePath(Path.Combine(upd, "pending.txt"));
            TryDeletePath(Path.Combine(upd, "pending.json"));
            LauncherLog.Write("已全量更新到 v" + latest);
            UpdShow("done", 100, "已更新到 v" + latest + (zExeNote ? "（启动器仍是旧版）" : ""));
            CloseUpdLater(2600);
        }

        private void RunNativeUpdate()
        {
            string baseDir = _rt.BaseDir;
            string upd = Path.Combine(baseDir, "update");
            string lockToken = "";
            try { Directory.CreateDirectory(upd); } catch (Exception) { }
            try
            {
                UpdShow("check", -1, "正在读取更新源…");
                int pingCode;
                string ping = HttpGetText("http://127.0.0.1:8070/api/ping", 4000, out pingCode);
                string cur = ParsePingVersion(ping);
                if (cur.Length == 0)
                {
                    FailUpdate("页面服务没有响应，无法确定当前版本，先等清影启动完成再试。");
                    return;
                }
                string lockErr;
                bool lockLegacy = false;
                lockToken = AcquireServerUpdateLock(out lockErr, out lockLegacy);
                if (string.IsNullOrEmpty(lockToken) && !lockLegacy)
                {
                    FailUpdate("现在不能更新：" + (lockErr.Length > 0 ? lockErr : "更新锁申请失败") + "。");
                    return;
                }
                if (lockLegacy) LauncherLog.Write("服务端不支持更新锁接口（旧版页面服务），按兼容模式继续更新");
                else LauncherLog.Write("已取得更新锁（服务端原子闸门）");
                System.Net.IWebProxy proxy = ReadProxy(baseDir);
                string mErr;
                QyManifestInfo manifest = ResolveManifest(cur, proxy, out mErr);
                if (manifest == null)
                {
                    FailUpdate("更新失败：" + (mErr.Length > 0 ? mErr : "所有更新源均不可用或清单无效") + "。请检查网络或代理后再试。");
                    return;
                }
                string latest = manifest.Version;
                _targetVer = latest;
                if (CompareVer(latest, cur) <= 0)
                {
                    UpdShow("done", 100, "已是最新版本 v" + cur);
                    CloseUpdLater(1600);
                    return;
                }
                QyPatchInfo patch = QyManifest.FindPatch(manifest, cur);
                if (patch != null)
                {
                    string note;
                    QyPatchFlowResult pr = RunPatchFlow(manifest, patch, cur, out note);
                    if (pr == QyPatchFlowResult.Updated) return;
                    if (pr == QyPatchFlowResult.Aborted) return;
                    // 补丁路径不可用（以下载/结构/校验/应用失败且已完整回滚为前提）：改用完整包，独立重新下载与校验
                    LauncherLog.Write("增量补丁不可用，改用完整包更新：" + note);
                    UpdShow("check", -1, "增量补丁不可用（" + note + "），改用完整包更新…");
                }
                RunFullFlow(manifest, cur);
            }
            catch (Exception ex)
            {
                LauncherLog.Write("更新异常: " + ex);
                FailUpdate("更新出错：" + ex.Message);
            }
            finally
            {
                if (!string.IsNullOrEmpty(lockToken)) ReleaseServerUpdateLock(lockToken);
                RestoreStateAfterUpdate();
                lock (_updateGate) { _nativeBusy = false; }
            }
        }

        private void StopAndExit()
        {
            if (_stopRequested) return;
            if (_state == "updating" || _nativeBusy)
            {
                LauncherLog.Write("更新进行中，忽略退出请求");
                ShowBalloon("正在更新", "更新完成前不能退出启动器，请稍候。");
                return;
            }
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
