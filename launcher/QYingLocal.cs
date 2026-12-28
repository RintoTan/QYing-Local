// QYingLocal.exe · 清影本地启动器（托盘守护）
// 定位：零依赖便携启动器 —— 双击拉起清影（8051 解析 + 8070 页面），打开浏览器；
//       无黑窗，常驻托盘，可打开 / 重启 / 停止并退出 / 查看日志。
// 编译：launcher\build.ps1（.NET Framework 4.8 自带 csc.exe，C# 5 语法）
// 用法：QYingLocal.exe [--no-browser] [--open] [--stop]
//   --no-browser  启动但不自动打开浏览器
//   --open        通知已运行的实例打开页面（再次双击默认行为）
//   --stop        通知已运行的实例停止清影并退出（它会自己关掉服务）

using System;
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

namespace QYingLocal
{
    internal static class Program
    {
        private const string AppTitle = "清影启动器";
        private const string MutexName = "Local\\QYingLocal_SingleInstance";
        private const string OpenEventName = "Local\\QYingLocal_Open";
        private const string StopEventName = "Local\\QYingLocal_Stop";
        private const string Url = "http://127.0.0.1:8070";

        [STAThread]
        private static int Main(string[] args)
        {
            Dpi.Enable();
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
                {
                    TrayContext ctx = new TrayContext(rt, noBrowser, openEvt, stopEvt);
                    Application.Run(ctx);
                }
                GC.KeepAlive(mutex);
            }
            return 0;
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
            // 不画默认直角边框：圆角交给 Win11 DWM 窗口圆角（Win10 用 Region 裁剪）
        }

        protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
        {
            ToolStripMenuItem mi = e.Item as ToolStripMenuItem;
            if (mi == null || !mi.Enabled || !mi.Selected) return;
            int rad = (int)Math.Round(8.0 * _scale);
            Rectangle r = new Rectangle(0, 0, e.Item.Width, e.Item.Height);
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
            e.TextColor = e.Item.Enabled ? _t.Text : _t.SubText;
            base.OnRenderItemText(e);
        }

        protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e)
        {
            int pad = (int)Math.Round(16.0 * _scale);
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

    internal sealed class TrayContext : ApplicationContext
    {
        private const string Title = "清影启动器";
        private const string Url = "http://127.0.0.1:8070";

        private readonly RuntimeInfo _rt;
        private readonly bool _noBrowser;
        private readonly EventWaitHandle _openEvt;
        private readonly EventWaitHandle _stopEvt;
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

        private Process _child;
        private volatile bool _expectedExit;
        private volatile string _state = "starting";
        private bool _pinging;
        private int _pingFails;
        private bool _balloonShown;
        private bool _disposed;
        private volatile bool _stopRequested;

        public TrayContext(RuntimeInfo rt, bool noBrowser, EventWaitHandle openEvt, EventWaitHandle stopEvt)
        {
            _rt = rt;
            _noBrowser = noBrowser;
            _openEvt = openEvt;
            _stopEvt = stopEvt;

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
            _menu.Resize += delegate { if (!IsWin11) UpdateMenuRegion(); };

            _statusItem = new ToolStripMenuItem("● 正在启动…");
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
            _stopExitItem = new ToolStripMenuItem("停止并退出");
            _stopExitItem.Click += delegate { StopAndExit(); };
            _logItem = new ToolStripMenuItem("查看日志");
            _logItem.Click += delegate { OpenLog(); };
            _aboutItem = new ToolStripMenuItem("关于启动器");
            _aboutItem.Click += delegate { ShowAbout(); };

            _menu.Items.Add(_statusItem);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_openItem);
            _menu.Items.Add(_extItem);
            _menu.Items.Add(_actionItem);
            _menu.Items.Add(_stopExitItem);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_logItem);
            _menu.Items.Add(_aboutItem);

            ApplyMenuScale(Dpi.CursorScale());
            ApplyMenuTheme(_themeDark);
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
            int edge = (int)Math.Round(6.0 * s);
            int gap = (int)Math.Round(6.0 * s);
            _menu.Padding = new Padding(edge, gap, edge, gap);

            int padH = (int)Math.Round(16.0 * s);
            int padV = (int)Math.Round(9.0 * s);
            int padStatusV = (int)Math.Round(2.0 * s);
            int itemGap = (int)Math.Round(1.0 * s);
            int sepGap = (int)Math.Round(6.0 * s);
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
                    mi.Margin = isStatus ? Padding.Empty : new Padding(0, itemGap, 0, itemGap);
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

        /// <summary>弹出前检查：DPI 变了吗 / 系统深浅色变了吗；变了才重排，避免每次右键都重建。</summary>
        private void RefreshMenuLook()
        {
            try
            {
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

        /// <summary>窗口圆角：Win11 用 DWM 圆角（带阴影，抗锯齿）；调用失败或 Win10 退回 Region 圆角裁剪。</summary>
        private void ApplyWindowChrome()
        {
            if (_menu == null || !_menu.IsHandleCreated) return;
            try
            {
                if (IsWin11)
                {
                    int round = 2; // DWMWCP_ROUND
                    int hr = DwmSetWindowAttribute(_menu.Handle, 33, ref round, sizeof(int));
                    int dark = _themeDark ? 1 : 0;
                    DwmSetWindowAttribute(_menu.Handle, 20, ref dark, sizeof(int)); // DWMWA_USE_IMMERSIVE_DARK_MODE
                    if (hr == 0) return;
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

        private void SetState(string state, string extra)
        {
            _state = state;
            if (state == "running")
            {
                _tray.Text = "清影 · 运行中 · 127.0.0.1:8070";
                _statusItem.Text = "● 运行中 · 127.0.0.1:8070" + (string.IsNullOrEmpty(extra) ? "" : "（" + extra + "）");
                _openItem.Enabled = true;
                _actionItem.Text = "重启清影";
                _actionItem.Enabled = true;
                _stopExitItem.Enabled = true;
            }
            else if (state == "starting")
            {
                _tray.Text = "清影 · 正在启动…";
                _statusItem.Text = "● 正在启动…";
                _openItem.Enabled = false;
                _actionItem.Text = "重启清影";
                _actionItem.Enabled = false;
            }
            else if (state == "stopping")
            {
                _tray.Text = "清影 · 正在停止…";
                _statusItem.Text = "● " + (string.IsNullOrEmpty(extra) ? "正在停止…" : extra);
                _openItem.Enabled = false;
                _actionItem.Enabled = false;
                _stopExitItem.Enabled = false;
            }
            else
            {
                _tray.Text = "清影 · 已停止";
                _statusItem.Text = "○ 已停止";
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
                        ShowBalloon("清影已启动", "页面已在浏览器打开；右键托盘图标可重启或退出。");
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
            _statusItem.Text = "● 正在重启…";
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
            try
            {
                if (!File.Exists(LauncherLog.PathName)) LauncherLog.Write("（打开日志时文件尚不存在，自动创建）");
                ProcessStartInfo psi = new ProcessStartInfo("notepad.exe", "\"" + LauncherLog.PathName + "\"");
                psi.UseShellExecute = true;
                Process.Start(psi);
            }
            catch (Exception ex)
            {
                MessageBox.Show(_ui, "打开日志失败：" + ex.Message + "\n" + LauncherLog.PathName,
                    Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private void ShowAbout()
        {
            string info = "QYingLocal · 清影本地启动器 v1.2\n\n" +
                          "运行模式：" + _rt.ModeName + "\n" +
                          "页面地址：" + Url + "\n" +
                          "Python：" + _rt.PythonPath + "\n" +
                          "日志：" + LauncherLog.PathName + "\n\n" +
                          "托盘菜单：打开清影 / 浏览器扩展 / 重启 / 停止并退出 / 查看日志\n" +
                          "高分屏（125% / 150% / 200% 缩放）下托盘菜单按真实像素绘制，不会发虚。\n" +
                          "托盘菜单跟随 Windows 深色 / 浅色自动切换（圆角、哑光墨色 / 暖白橙）。\n" +
                          "再次双击 QYingLocal.exe 会直接打开页面，不会重复启动。";
            MessageBox.Show(_ui, info, "关于清影启动器", MessageBoxButtons.OK, MessageBoxIcon.Information);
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
}
