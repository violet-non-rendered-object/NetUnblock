// NetUnblock - one-click DPI bypass for Windows.
// Build: build.cmd (uses the C# compiler that ships with Windows / .NET Framework 4.x)
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("NetUnblock")]
[assembly: System.Reflection.AssemblyProduct("NetUnblock")]
[assembly: System.Reflection.AssemblyCompany("NetUnblock")]
[assembly: System.Reflection.AssemblyCopyright("Copyright (c) NetUnblock contributors, MIT License")]
[assembly: System.Reflection.AssemblyDescription("One-click DPI bypass for Windows")]
[assembly: System.Reflection.AssemblyVersion("1.5.2.0")]
[assembly: System.Reflection.AssemblyFileVersion("1.5.2.0")]

namespace NetUnblock
{
    internal class Mode
    {
        public string Name;
        public string Args;
        public Mode(string name, string args) { Name = name; Args = args + GamePorts; }

        // This network reads the server name on every TCP port, not just 443. Games talk to their
        // servers on other ports too (Riot: chat, match and store; Elden Ring Nightreign: 10901; EA online games: 42127, 42230, 10025, 3658; EA friends and overlay: 8095, 9000; Steam: 27015-27030), so treat those
        // ports the same way. The payload limit is turned off because with it the packet filter only
        // has room for about 14 extra ports (WinDivert "Filter expression too long"); without it, 40.
        public static readonly string GamePorts = BuildPorts();
        static string BuildPorts()
        {
            var ports = new System.Collections.Generic.List<int> { 2099, 5222, 5223, 8088, 10901, 42127, 42230, 10025, 3658, 8095, 9000 };
            for (int p = 8393; p <= 8400; p++) ports.Add(p);
            for (int p = 27015; p <= 27030; p++) ports.Add(p);
            // -w: also handle plain HTTP on these ports (EA's ping check on 3658); needs engine patch 2.
            var sb = new StringBuilder(" --max-payload 0 -w");
            foreach (int p in ports) sb.Append(" --port ").Append(p);
            return sb.ToString();
        }
        public override string ToString() { return Name; }
    }

    internal class MainForm : Form
    {
        const string ServiceName = "NetUnblock";
        const string HostsBegin = "# NetUnblock-Discord BEGIN";
        const string HostsEnd = "# NetUnblock-Discord END";
        const string DiscordIp = "104.16.0.1";
        static readonly string[] DiscordHosts = {
            "discord.com", "discordapp.com", "gateway.discord.gg", "discord.gg",
            "cdn.discordapp.com", "media.discordapp.net", "images-ext-1.discordapp.net",
            "images-ext-2.discordapp.net", "updates.discord.com", "dl.discordapp.net",
            "status.discord.com", "latency.discord.media"
        };

        static readonly Mode[] Modes = {
            new Mode("Mode 1 · Fragment", "-5 -e1 --native-frag --reverse-frag"),
            new Mode("Mode 2 · SNI split", "-9 --frag-by-sni"),
            new Mode("Mode 3 · Fake packets", "-9 --fake-gen=5 --fake-from-hex=160301"),
            new Mode("Mode 4 · Basic", "-9"),
            // Same as Mode 1 but decoy packets use a fixed TTL. Some filters (Riot Vanguard, HoYoverse
            // launcher and logins) ignore Mode 1 and only let this through. Default for new installs.
            new Mode("Mode 5 · Fixed TTL (recommended)", "-5 --set-ttl 4 -e1 --native-frag --reverse-frag"),
        };

        const int DefaultMode = 4;   // Mode 5 (index kept stable: settings store the index)

        [DllImport("dnsapi.dll")] static extern uint DnsFlushResolverCache();
        [DllImport("user32.dll")] static extern bool ReleaseCapture();
        [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, IntPtr l);
        [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr h, int attr, ref int val, int size);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern uint RegisterWindowMessage(string msg);
        [DllImport("user32.dll")] static extern bool ChangeWindowMessageFilter(uint msg, uint flag);

        readonly string appDir = AppDomain.CurrentDomain.BaseDirectory;
        readonly string sysDir = Environment.SystemDirectory;
        string GdpiExe { get { return Path.Combine(appDir, "bin", "nu-engine.exe"); } }
        string HostsPath { get { return Path.Combine(sysDir, @"drivers\etc\hosts"); } }
        string SettingsPath { get { return Path.Combine(appDir, "settings.txt"); } }

        Process proc;
        Label status, dot;
        Button toggle, testBtn;
        ComboBox modeBox;
        CheckBox autoBox, discordBox, riotBox;
        TextBox log;
        bool loading = true;
        bool exiting, trayTipShown;
        NotifyIcon tray;
        ToolStripMenuItem trayToggle;
        Icon iconOn, iconOff;

        // The window is the animated themed UI (ui\index.html in WebView2). If WebView2 is missing
        // or fails to start, the classic controls below are shown instead.
        bool webMode;
        WebUi web;
        Control[] classic;
        readonly System.Collections.Generic.List<string> logLines = new System.Collections.Generic.List<string>();
        string UiDir { get { return Path.Combine(appDir, "ui"); } }

        static readonly Color Bg = Color.FromArgb(24, 26, 31);
        static readonly Color Panel = Color.FromArgb(34, 37, 44);
        static readonly Color Fg = Color.FromArgb(230, 232, 236);
        static readonly Color Muted = Color.FromArgb(150, 156, 168);
        static readonly Color Green = Color.FromArgb(46, 204, 113);
        static readonly Color Red = Color.FromArgb(231, 76, 60);
        static readonly Color Accent = Color.FromArgb(88, 101, 242);

        public MainForm()
        {
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96f, 96f);
            AutoScaleMode = AutoScaleMode.Dpi;
            Text = "NetUnblock";
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(440, 512);
            BackColor = Bg; ForeColor = Fg;
            Font = new Font("Segoe UI", 10f);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            var title = new Label { Text = "NetUnblock", Font = new Font("Segoe UI Semibold", 18f), AutoSize = true, Location = new Point(20, 14) };
            var sub = new Label { Text = "Open blocked games, apps and sites. No VPN, no lag.", ForeColor = Muted, AutoSize = true, Location = new Point(22, 50) };

            dot = new Label { Text = "●", Font = new Font("Segoe UI", 14f), AutoSize = true, Location = new Point(20, 84), ForeColor = Red };
            status = new Label { Text = "OFF", Font = new Font("Segoe UI Semibold", 12f), AutoSize = true, Location = new Point(44, 88) };

            toggle = new Button { Text = "START", Location = new Point(20, 122), Size = new Size(400, 56), FlatStyle = FlatStyle.Flat, BackColor = Accent, ForeColor = Color.White, Font = new Font("Segoe UI Semibold", 14f), Cursor = Cursors.Hand };
            toggle.FlatAppearance.BorderSize = 0;
            toggle.Click += delegate { if (IsRunning()) StopAll(); else StartManual(); };

            var modeLbl = new Label { Text = "Mode (Mode 5 · Fixed TTL works for most things):", ForeColor = Muted, AutoSize = true, Location = new Point(20, 192) };
            modeBox = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Location = new Point(20, 214), Width = 400, BackColor = Panel, ForeColor = Fg, FlatStyle = FlatStyle.Flat };
            modeBox.Items.AddRange(Modes);
            modeBox.SelectedIndexChanged += delegate { OnModeChanged(); };

            autoBox = new CheckBox { Text = "Run automatically when Windows starts", AutoSize = true, Location = new Point(20, 252) };
            autoBox.CheckedChanged += delegate { if (!loading) SetAutostart(autoBox.Checked); };
            discordBox = new CheckBox { Text = "Discord fix (app, updates and voice calls)", AutoSize = true, Location = new Point(20, 280) };
            discordBox.CheckedChanged += delegate { if (!loading) SetDiscordFix(discordBox.Checked); };
            riotBox = new CheckBox { Text = "Valorant fix (Riot Client stuck updating / downloading)", AutoSize = true, Location = new Point(20, 306) };
            riotBox.CheckedChanged += delegate { if (!loading) SetRiotFix(riotBox.Checked); };

            testBtn = new Button { Text = "Test sites", Location = new Point(20, 338), Size = new Size(120, 32), FlatStyle = FlatStyle.Flat, BackColor = Panel, ForeColor = Fg, Cursor = Cursors.Hand };
            testBtn.FlatAppearance.BorderColor = Color.FromArgb(60, 64, 74);
            testBtn.Click += delegate { RunTests(); };
            var guideBtn = new Button { Text = "Read before use", Location = new Point(150, 338), Size = new Size(150, 32), FlatStyle = FlatStyle.Flat, BackColor = Panel, ForeColor = Fg, Cursor = Cursors.Hand };
            guideBtn.FlatAppearance.BorderColor = Color.FromArgb(60, 64, 74);
            guideBtn.Click += delegate { ShowGuide(); };

            log = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Location = new Point(20, 378), Size = new Size(400, 76), BackColor = Panel, ForeColor = Fg, BorderStyle = BorderStyle.None, Font = new Font("Consolas", 9f) };

            var donate = new Button { Text = "☕  Buy me a coffee", Location = new Point(20, 466), Size = new Size(190, 34), FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(255, 221, 0), ForeColor = Color.FromArgb(24, 26, 31), Font = new Font("Segoe UI Semibold", 10f), Cursor = Cursors.Hand };
            donate.FlatAppearance.BorderSize = 0;
            donate.Click += delegate { using (var d = new DonateForm()) d.ShowDialog(this); };
            var gh = new LinkLabel { Text = "GitHub", AutoSize = true, Location = new Point(370, 474), LinkColor = Muted, ActiveLinkColor = Fg };
            gh.LinkClicked += delegate { Util.OpenUrl(Donate.Get("github")); };

            classic = new Control[] { title, sub, dot, status, toggle, modeLbl, modeBox, autoBox, discordBox, riotBox, testBtn, guideBtn, log, donate, gh };
            try { webMode = File.Exists(Path.Combine(UiDir, "index.html")) && WebUi.Available(UiDir); } catch { webMode = false; }
            if (webMode)
            {
                FormBorderStyle = FormBorderStyle.None;
                ClientSize = new Size(370, 580);
                BackColor = Color.FromArgb(5, 3, 7);
                Load += delegate { StartWeb(); };
                Resize += delegate { WebActive(); };
                VisibleChanged += delegate { WebActive(); };
            }
            else Controls.AddRange(classic);
            ResumeLayout(false);
            PerformLayout();

            SetupTray();
            LoadState();
            FormClosing += OnClosing;
        }

        void Log(string s)
        {
            if (InvokeRequired) { BeginInvoke(new Action<string>(Log), s); return; }
            string line = DateTime.Now.ToString("HH:mm:ss") + "  " + s;
            log.AppendText(line + Environment.NewLine);
            logLines.Add(line);
            if (logLines.Count > 300) logLines.RemoveAt(0);
            if (web != null) web.Run("nuLog(" + Js(line) + ")");
        }

        // ---------- themed window (WebView2) ----------
        protected override CreateParams CreateParams
        {
            get
            {
                var cp = base.CreateParams;
                if (webMode) { cp.Style |= 0x00020000 | 0x00080000; cp.ClassStyle |= 0x00020000; }   // minimize box + system menu (taskbar click), drop shadow
                return cp;
            }
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            if (webMode) { int round = 2; try { DwmSetWindowAttribute(Handle, 33, ref round, 4); } catch { } }   // Windows 11 rounded corners
        }

        void StartWeb()
        {
            if (web != null) return;
            web = new WebUi(this, UiDir, OnWebMessage, delegate (string err) { BeginInvoke(new Action<string>(UseClassic), err); });
        }

        void UseClassic(string err)
        {
            if (!webMode) return;
            webMode = false;
            try { if (web != null) web.Dispose(); } catch { }
            web = null;
            float f = DeviceDpi / 96f;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            BackColor = Bg;
            ClientSize = new Size((int)(440 * f), (int)(512 * f));
            foreach (var c in classic) c.Scale(new SizeF(f, f));
            Controls.AddRange(classic);
            Log("Themed window unavailable (" + err + "); using the classic window.");
        }

        // Minimized or in the tray: the page is hidden and suspended, so the animation uses no CPU.
        void WebActive()
        {
            if (web != null) web.SetActive(Visible && WindowState != FormWindowState.Minimized);
        }

        static string Js(string s)
        {
            var sb = new StringBuilder("\"");
            foreach (char c in s)
            {
                if (c == '\\' || c == '"') sb.Append('\\').Append(c);
                else if (c < 32 || c == '\u2028' || c == '\u2029') sb.Append("\\u").Append(((int)c).ToString("x4"));
                else sb.Append(c);
            }
            return sb.Append('"').ToString();
        }

        void PushState()
        {
            if (web == null) return;
            string theme = Setting("theme"); if (theme == "") theme = "ember";
            string json = "{\"on\":" + (IsRunning() ? "true" : "false") +
                ",\"mode\":" + (modeBox.SelectedIndex + 1) +
                ",\"auto\":" + (autoBox.Checked ? "true" : "false") +
                ",\"discord\":" + (discordBox.Checked ? "true" : "false") +
                ",\"riot\":" + (riotBox.Checked ? "true" : "false") +
                ",\"theme\":" + Js(theme) +
                ",\"anim\":" + (Setting("anim") == "0" ? "false" : "true") + "}";
            web.Run("nuState(" + json + ")");
        }

        void OnWebMessage(string m)
        {
            if (m == null) return;
            var a = m.Split(':');
            switch (a[0])
            {
                case "ready":
                    foreach (var l in logLines) web.Run("nuLog(" + Js(l) + ")");
                    PushState(); break;
                case "toggle":
                    if (IsRunning()) StopAll(); else StartManual();
                    PushState(); break;
                case "opt":
                    if (a.Length == 3)
                    {
                        bool v = a[2] == "1";
                        if (a[1] == "auto") autoBox.Checked = v;
                        else if (a[1] == "discord") discordBox.Checked = v;
                        else if (a[1] == "riot") riotBox.Checked = v;
                    }
                    PushState(); break;
                case "mode":
                    int n;
                    if (a.Length == 2 && int.TryParse(a[1], out n) && n >= 1 && n <= Modes.Length) modeBox.SelectedIndex = n - 1;
                    PushState(); break;
                case "theme":
                    if (a.Length == 2) { settings["theme"] = a[1]; SaveSettings(); }
                    break;
                case "anim":
                    if (a.Length == 2) { settings["anim"] = a[1] == "0" ? "0" : "1"; SaveSettings(); }
                    PushState(); break;
                case "test": RunTests(); break;
                case "guide": ShowGuide(); break;
                case "support": using (var d = new DonateForm()) d.ShowDialog(this); break;
                case "drag": ReleaseCapture(); SendMessage(Handle, 0xA1, (IntPtr)2, IntPtr.Zero); break;
                case "min": WindowState = FormWindowState.Minimized; break;
                case "close": HideToTray(); break;
            }
        }

        // ---------- state ----------
        readonly System.Collections.Generic.Dictionary<string, string> settings = new System.Collections.Generic.Dictionary<string, string>();

        void LoadSettings()
        {
            try
            {
                if (!File.Exists(SettingsPath)) return;
                foreach (var raw in File.ReadAllLines(SettingsPath))
                {
                    var line = raw.Trim();
                    int i = line.IndexOf('=');
                    if (i > 0) settings[line.Substring(0, i)] = line.Substring(i + 1);
                    else if (line.Length > 0) settings["mode"] = line;          // v1.0/1.1 format: just the mode number
                }
            }
            catch { }
        }

        void SaveSettings()
        {
            try { File.WriteAllLines(SettingsPath, settings.Select(kv => kv.Key + "=" + kv.Value).ToArray()); } catch { }
        }

        string Setting(string key) { string v; return settings.TryGetValue(key, out v) ? v : ""; }

        void LoadState()
        {
            LoadSettings();
            int idx;
            if (!int.TryParse(Setting("mode"), out idx) || idx < 0 || idx >= Modes.Length) idx = DefaultMode;
            modeBox.SelectedIndex = idx;
            autoBox.Checked = ServiceExists();
            bool fix = Setting("discordfix") == "1" || (Setting("discordfix") == "" && HostsHasBlock());
            discordBox.Checked = fix;
            riotBox.Checked = Setting("riotfix") == "1";
            loading = false;
            if (!File.Exists(GdpiExe)) Log("ERROR: bin\\nu-engine.exe not found next to the app.");
            else Log("Ready.");
            if (appDir.IndexOf("OneDrive", StringComparison.OrdinalIgnoreCase) >= 0)
                Log("Tip: the app is inside OneDrive. For reliable auto-start, move the folder to e.g. C:\\NetUnblock and open it from there.");
            bool admin = new System.Security.Principal.WindowsPrincipal(System.Security.Principal.WindowsIdentity.GetCurrent())
                .IsInRole(System.Security.Principal.WindowsBuiltInRole.Administrator);
            if (!admin) Log("Not running as administrator: system changes are disabled.");
            else
            {
                // Setup asks for auto-start with --setup-autostart (it removes the old service first).
                if (Environment.GetCommandLineArgs().Any(a => a == "--setup-autostart") && !ServiceExists())
                {
                    loading = true; autoBox.Checked = true; loading = false;
                    SetAutostart(true);
                }
                RepairAutostart();
                if (fix || riotBox.Checked) EnableDiscordDns();
            }
            RefreshUi();
        }

        void OnModeChanged()
        {
            if (loading) return;
            settings["mode"] = modeBox.SelectedIndex.ToString();
            SaveSettings();
            Log("Mode: " + Current.Args.Replace(Mode.GamePorts, " + game ports"));
            if (ServiceExists()) { SetAutostart(false); SetAutostart(true); }
            else if (proc != null && !proc.HasExited) { StopManual(); StartManual(); }
        }

        Mode Current { get { return (Mode)modeBox.SelectedItem; } }

        bool IsRunning()
        {
            return (proc != null && !proc.HasExited) || ServiceRunning();
        }

        void RefreshUi()
        {
            bool on = IsRunning();
            dot.ForeColor = on ? Green : Red;
            status.Text = on ? (ServiceRunning() ? "ON (background service)" : "ON") : "OFF";
            toggle.Text = on ? "STOP" : "START";
            toggle.BackColor = on ? Red : Accent;
            PushState();
            if (tray != null)
            {
                tray.Icon = on ? iconOn : iconOff;
                tray.Text = on ? "NetUnblock - ON" : "NetUnblock - OFF";
                trayToggle.Text = on ? "Stop" : "Start";
            }
        }

        // ---------- tray / background ----------
        void SetupTray()
        {
            Icon baseIcon = null;
            try { baseIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
            if (baseIcon == null) baseIcon = SystemIcons.Application;
            iconOn = DotIcon(baseIcon, Green);
            iconOff = DotIcon(baseIcon, Red);

            var menu = new ContextMenuStrip();
            menu.Items.Add("Open NetUnblock", null, delegate { ShowFromTray(); });
            trayToggle = new ToolStripMenuItem("Start", null, delegate { if (IsRunning()) StopAll(); else StartManual(); });
            menu.Items.Add(trayToggle);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Exit", null, delegate { ExitApp(); });
            menu.Items[0].Font = new Font(menu.Font, FontStyle.Bold);

            // We run as admin, so Windows drops Explorer's "TaskbarCreated" broadcast unless we allow it.
            // Without it the icon is lost when the app starts before the taskbar (login) or Explorer restarts.
            try { ChangeWindowMessageFilter(RegisterWindowMessage("TaskbarCreated"), 1 /* MSGFLT_ADD */); } catch { }

            tray = new NotifyIcon { Icon = iconOff, Text = "NetUnblock", ContextMenuStrip = menu, Visible = true };
            tray.MouseClick += (s, e) => { if (e.Button == MouseButtons.Left) ShowFromTray(); };

            // At login the taskbar may not be ready yet: add the icon again a few times during the first minute.
            int ticks = 0;
            var retray = new System.Windows.Forms.Timer { Interval = 5000 };
            retray.Tick += delegate
            {
                ticks++;
                if (tray == null || exiting) { retray.Stop(); return; }
                if (ticks == 1 || ticks == 3 || ticks == 6 || ticks == 12) { tray.Visible = false; tray.Visible = true; }
                if (ticks >= 12) retray.Stop();
            };
            retray.Start();
        }

        static Icon DotIcon(Icon baseIcon, Color c)
        {
            var bmp = new Bitmap(32, 32);
            using (var g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
                g.DrawIcon(new Icon(baseIcon, 32, 32), new Rectangle(0, 0, 32, 32));
                g.FillEllipse(Brushes.White, 17, 17, 15, 15);
                using (var b = new SolidBrush(c)) g.FillEllipse(b, 19, 19, 11, 11);
            }
            return Icon.FromHandle(bmp.GetHicon());
        }

        void ShowGuide()
        {
            using (var f = new Form { Text = "Read before use", FormBorderStyle = FormBorderStyle.FixedDialog, MaximizeBox = false, MinimizeBox = false,
                       ShowInTaskbar = false, StartPosition = FormStartPosition.CenterParent, ClientSize = new Size(520, 430), BackColor = Bg, ForeColor = Fg,
                       Font = new Font("Segoe UI", 9.5f), AutoScaleDimensions = new SizeF(96f, 96f), AutoScaleMode = AutoScaleMode.Dpi })
            {
                var t = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Location = new Point(16, 16), Size = new Size(488, 350),
                    BackColor = Panel, ForeColor = Fg, BorderStyle = BorderStyle.None, Text = Guide, TabStop = false };
                var ok = new Button { Text = "OK", DialogResult = DialogResult.OK, Location = new Point(404, 380), Size = new Size(100, 34), FlatStyle = FlatStyle.Flat, BackColor = Accent, ForeColor = Color.White };
                ok.FlatAppearance.BorderSize = 0;
                f.Controls.AddRange(new Control[] { t, ok });
                f.AcceptButton = ok;
                f.ShowDialog(this);
            }
        }

        const string Guide =
            "READ THIS BEFORE USE\r\n\r\n" +
            "Which mode?\r\n" +
            "  - Mode 5 · Fixed TTL (recommended): use it for everything - games, game launchers, Discord, Steam and websites.\r\n" +
            "  - Something still won't connect? Stop, pick Mode 1 · Fragment, start again. Still not? Try Mode 2 · SNI split, 3 · Fake packets, then 4 · Basic.\r\n" +
            "  - \"Test sites\" quickly checks if the current mode works.\r\n\r\n" +
            "Games\r\n" +
            "  - Works for game launchers, logins, updates and anti-cheat in most games.\r\n" +
            "  - Valorant: also tick \"Valorant fix\", then restart the Riot Client.\r\n" +
            "  - Ping or lag inside a match comes from your Wi-Fi or internet, not from NetUnblock.\r\n\r\n" +
            "Discord\r\n" +
            "  - Tick \"Discord fix\", then fully quit Discord (tray icon > Quit Discord) and open it again.\r\n\r\n" +
            "Good to know\r\n" +
            "  - The X button hides NetUnblock to the tray; it keeps working. Right-click the tray icon > Exit turns it off.\r\n" +
            "  - Don't Exit NetUnblock during a game match, or the game will disconnect.\r\n" +
            "  - Tick \"Run automatically when Windows starts\" so it is always on.\r\n" +
            "  - To remove it: Settings > Apps > NetUnblock > Uninstall.";

        void HideToTray()
        {
            if (web != null) web.SetActive(false);   // before Hide: a hidden parent does not pass this on to WebView2
            Hide();
            if (!trayTipShown)
            {
                trayTipShown = true;
                tray.ShowBalloonTip(3000, "NetUnblock is still running",
                    "It keeps working in the background. Click the tray icon to open it, or right-click > Exit to turn it off.", ToolTipIcon.Info);
            }
        }

        public void ShowFromTray()
        {
            if (!IsHandleCreated) return;
            if (InvokeRequired) { BeginInvoke(new Action(ShowFromTray)); return; }
            Show();
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            BringToFront();
            RefreshUi();
        }

        void OnClosing(object sender, FormClosingEventArgs e)
        {
            if (!exiting && e.CloseReason != CloseReason.WindowsShutDown && e.CloseReason != CloseReason.TaskManagerClosing)
            {
                e.Cancel = true;   // X button: keep running in the tray
                HideToTray();
                return;
            }
            if (proc != null && !proc.HasExited) StopManual();
            // Put normal DNS back on Exit (not on Windows shutdown: the backup DNS covers that, and we re-apply at login).
            if (dns != null && e.CloseReason != CloseReason.WindowsShutDown) DisableDiscordDns();
            tray.Visible = false;
            tray.Dispose();
        }

        void ExitApp()
        {
            exiting = true;
            Close();
        }

        // ---------- manual run ----------
        void StartManual()
        {
            if (!File.Exists(GdpiExe)) { Log("bin\\nu-engine.exe missing."); return; }
            KillStray();
            var psi = new ProcessStartInfo(GdpiExe, Current.Args)
            {
                WorkingDirectory = Path.GetDirectoryName(GdpiExe),
                CreateNoWindow = true, UseShellExecute = false
            };
            try
            {
                proc = Process.Start(psi);
                Thread.Sleep(800);
                if (proc.HasExited) Log("Bypass engine exited (code " + proc.ExitCode + "). Run as administrator?");
                else Log("Started: " + Current.Args.Replace(Mode.GamePorts, " + game ports"));
            }
            catch (Exception ex) { Log("Start failed: " + ex.Message); }
            RefreshUi();
        }

        void StopManual()
        {
            try { if (proc != null && !proc.HasExited) { proc.Kill(); proc.WaitForExit(3000); } } catch { }
            proc = null;
        }

        void StopAll()
        {
            StopManual();
            if (ServiceRunning())
            {
                Sc("stop " + ServiceName);
                Log("Background service stopped (it will start again at next boot while auto-start is on).");
            }
            KillStray();
            Log("Stopped.");
            RefreshUi();
        }

        void KillStray()
        {
            foreach (var p in Process.GetProcessesByName("nu-engine").Concat(Process.GetProcessesByName("goodbyedpi")))
            {
                try { if (!ServiceRunning()) { p.Kill(); p.WaitForExit(2000); } } catch { }
            }
        }

        // ---------- service (autostart) ----------
        bool ServiceExists()
        {
            return ServiceController.GetServices().Any(s => s.ServiceName == ServiceName);
        }

        bool ServiceRunning()
        {
            try
            {
                using (var sc = new ServiceController(ServiceName))
                    return sc.Status == ServiceControllerStatus.Running || sc.Status == ServiceControllerStatus.StartPending;
            }
            catch { return false; }
        }

        void SetAutostart(bool on)
        {
            if (on)
            {
                StopManual(); KillStray();
                if (ServiceExists()) { Sc("stop " + ServiceName); Sc("delete " + ServiceName); Thread.Sleep(800); }
                string bin = "\\\"" + GdpiExe + "\\\" " + Current.Args;
                Sc("create " + ServiceName + " binPath= \"" + bin + "\" start= auto DisplayName= \"NetUnblock\"");
                Sc("description " + ServiceName + " \"DPI bypass started by NetUnblock\"");
                Sc("start " + ServiceName);
                // Also open the app (hidden in the tray) at login, for the Discord voice DNS.
                CreateLoginTask();
                Log("Auto-start ON (bypass runs at boot; app opens in the tray at login).");
            }
            else
            {
                Sc("stop " + ServiceName);
                Sc("delete " + ServiceName);
                Run(Path.Combine(sysDir, "schtasks.exe"), "/Delete /F /TN \"NetUnblock\"");
                Log("Auto-start OFF.");
            }
            Thread.Sleep(500);
            RefreshUi();
        }

        void Sc(string args) { Run(Path.Combine(sysDir, "sc.exe"), args); }

        // schtasks /SC ONLOGON defaults to "don't start on battery, stop on battery, kill after 72 h",
        // so on a laptop the app never opened at login. Create the task from XML with sane settings.
        void CreateLoginTask()
        {
            string user = System.Security.Principal.WindowsIdentity.GetCurrent().Name;
            string xml =
                "<?xml version=\"1.0\" encoding=\"UTF-16\"?>\r\n" +
                "<Task version=\"1.2\" xmlns=\"http://schemas.microsoft.com/windows/2004/02/mit/task\">" +
                "<RegistrationInfo><Description>Opens NetUnblock in the tray at login.</Description></RegistrationInfo>" +
                "<Triggers><LogonTrigger><Enabled>true</Enabled><UserId>" + System.Security.SecurityElement.Escape(user) + "</UserId></LogonTrigger></Triggers>" +
                "<Principals><Principal id=\"Author\"><UserId>" + System.Security.SecurityElement.Escape(user) + "</UserId>" +
                "<LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>" +
                "<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>" +
                "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>" +
                "<StartWhenAvailable>true</StartWhenAvailable><ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>5</Priority></Settings>" +
                "<Actions Context=\"Author\"><Exec><Command>" + System.Security.SecurityElement.Escape(Application.ExecutablePath) + "</Command>" +
                "<Arguments>--tray</Arguments></Exec></Actions></Task>";
            string tmp = Path.Combine(Path.GetTempPath(), "netunblock-task.xml");
            try
            {
                File.WriteAllText(tmp, xml, Encoding.Unicode);
                if (Run(Path.Combine(sysDir, "schtasks.exe"), "/Create /F /TN \"NetUnblock\" /XML \"" + tmp + "\"") != 0)
                    Log("Could not create the login task.");
            }
            finally { try { File.Delete(tmp); } catch { } }
        }

        string RunOut(string exe, string args)
        {
            try
            {
                var p = Process.Start(new ProcessStartInfo(exe, args)
                { CreateNoWindow = true, UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true });
                string o = p.StandardOutput.ReadToEnd();
                p.StandardError.ReadToEnd();
                p.WaitForExit(10000);
                return p.ExitCode == 0 ? o : "";
            }
            catch { return ""; }
        }

        int Run(string exe, string args)
        {
            try
            {
                var p = Process.Start(new ProcessStartInfo(exe, args)
                { CreateNoWindow = true, UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true });
                p.StandardOutput.ReadToEnd();
                p.StandardError.ReadToEnd();
                p.WaitForExit(10000);
                return p.ExitCode;
            }
            catch (Exception ex) { Log(Path.GetFileName(exe) + " failed: " + ex.Message); return -1; }
        }

        // If the app folder was moved, the service/login task still point to the old place: re-create them here.
        void RepairAutostart()
        {
            if (!ServiceExists()) return;
            string image = "";
            try
            {
                using (var k = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Services\" + ServiceName))
                    image = (k == null ? "" : k.GetValue("ImagePath") as string) ?? "";
            }
            catch { }
            bool serviceOk = image.IndexOf(GdpiExe, StringComparison.OrdinalIgnoreCase) >= 0 && image.EndsWith(Current.Args);
            string task = RunOut(Path.Combine(sysDir, "schtasks.exe"), "/Query /XML /TN \"NetUnblock\"");
            bool taskOk = task.IndexOf(Application.ExecutablePath, StringComparison.OrdinalIgnoreCase) >= 0 &&
                          task.Contains("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>");
            if (serviceOk && taskOk) return;
            if (serviceOk) { Log("Fixing the login task (it did not run on battery or pointed to another folder)."); CreateLoginTask(); return; }
            Log("Auto-start pointed to an old folder; fixing it for this folder.");
            SetAutostart(true);   // stops/deletes the old service, creates service + login task for this folder
        }

        // ---------- start hidden in the tray (--tray) ----------
        public bool StartHidden;
        protected override void SetVisibleCore(bool value)
        {
            if (StartHidden)
            {
                StartHidden = false;
                if (!IsHandleCreated) CreateHandle();
                value = false;
            }
            base.SetVisibleCore(value);
        }

        // ---------- Discord hosts fix ----------
        bool HostsHasBlock()
        {
            try { return File.ReadAllText(HostsPath).Contains(HostsBegin); } catch { return false; }
        }

        void SetDiscordFix(bool on)
        {
            try
            {
                string text = File.Exists(HostsPath) ? File.ReadAllText(HostsPath) : "";
                text = RemoveBlock(text);
                if (on)
                {
                    var sb = new StringBuilder(text.TrimEnd('\r', '\n'));
                    sb.Append("\r\n\r\n").Append(HostsBegin).Append("\r\n");
                    foreach (var h in DiscordHosts) sb.Append(DiscordIp).Append(' ').Append(h).Append("\r\n");
                    sb.Append(HostsEnd).Append("\r\n");
                    text = sb.ToString();
                }
                File.SetAttributes(HostsPath, FileAttributes.Normal);
                File.WriteAllText(HostsPath, text, new UTF8Encoding(false));
            }
            catch (Exception ex) { Log("Hosts edit failed: " + ex.Message); }

            settings["discordfix"] = on ? "1" : "0";
            SaveSettings();
            UpdateRedirect();
            Log(on ? "Discord fix ON (text, updates and voice). Restart Discord: tray icon > Quit Discord, then reopen."
                   : "Discord fix OFF.");
        }

        void SetRiotFix(bool on)
        {
            settings["riotfix"] = on ? "1" : "0";
            SaveSettings();
            UpdateRedirect();
            Log(on ? "Valorant fix ON. Restart the Riot Client (tray icon > Exit), then open Valorant."
                   : "Valorant fix OFF.");
        }

        string[] RedirectSuffixes()
        {
            var list = new System.Collections.Generic.List<string>();
            if (discordBox.Checked) list.AddRange(DiscordDns.DiscordSuffixes);
            if (riotBox.Checked) list.AddRange(DiscordDns.RiotSuffixes);
            return list.ToArray();
        }

        // One local DNS server serves both fixes; it runs while at least one of them is ticked.
        void UpdateRedirect()
        {
            if (discordBox.Checked || riotBox.Checked) EnableDiscordDns();
            else DisableDiscordDns();
        }

        // ---------- Discord voice: local DNS + adapter DNS switch ----------
        DiscordDns dns;

        static NetworkInterface[] ActiveAdapters()
        {
            return NetworkInterface.GetAllNetworkInterfaces().Where(n =>
                n.OperationalStatus == OperationalStatus.Up &&
                n.NetworkInterfaceType != NetworkInterfaceType.Loopback &&
                n.NetworkInterfaceType != NetworkInterfaceType.Tunnel &&
                n.GetIPProperties().GatewayAddresses.Any(g => g.Address.AddressFamily == AddressFamily.InterNetwork)).ToArray();
        }

        static string[] Ipv4Dns(NetworkInterface n)
        {
            return n.GetIPProperties().DnsAddresses
                .Where(a => a.AddressFamily == AddressFamily.InterNetwork && !IPAddress.IsLoopback(a))
                .Select(a => a.ToString()).ToArray();
        }

        static string StaticDns(NetworkInterface n)
        {
            try
            {
                using (var k = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(
                    @"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\" + n.Id))
                {
                    var v = k == null ? null : k.GetValue("NameServer") as string;
                    return v == null ? "" : v.Replace(' ', ',').Trim(',');
                }
            }
            catch { return ""; }
        }

        void EnableDiscordDns()
        {
            var adapters = ActiveAdapters();
            var upstream = new System.Collections.Generic.List<string>();
            foreach (var n in adapters)
            {
                var current = Ipv4Dns(n);
                foreach (var d in current) if (!upstream.Contains(d)) upstream.Add(d);
                string key = "dnsbak." + n.Id;
                bool alreadyOurs = n.GetIPProperties().DnsAddresses.Any(a => IPAddress.IsLoopback(a));
                if (Setting(key) == "")
                {
                    // Already pointing at 127.0.0.1 with no saved backup (e.g. set by hand): assume router/DHCP DNS.
                    string st = StaticDns(n);
                    settings[key] = (!alreadyOurs && st.Length > 0) ? "static:" + st : "dhcp";
                }
                string backup = current.Length > 0 ? current[0] : "8.8.8.8";
                Ps("Set-DnsClientServerAddress -InterfaceIndex " + n.GetIPProperties().GetIPv4Properties().Index +
                   " -ServerAddresses 127.0.0.1," + backup);
            }
            SaveSettings();
            if (!upstream.Contains("8.8.8.8")) upstream.Add("8.8.8.8");
            if (!upstream.Contains("1.1.1.1")) upstream.Add("1.1.1.1");

            if (dns == null || !dns.Running)
            {
                dns = new DiscordDns(DiscordIp, upstream.ToArray(), Log);
                dns.SetSuffixes(RedirectSuffixes());
                if (dns.Start()) Log("Redirect DNS running (" + adapters.Length + " network adapter(s) switched).");
            }
            else dns.SetSuffixes(RedirectSuffixes());
            DnsFlushResolverCache();
        }

        void DisableDiscordDns()
        {
            foreach (var n in NetworkInterface.GetAllNetworkInterfaces())
            {
                string key = "dnsbak." + n.Id;
                string bak = Setting(key);
                if (bak == "") continue;
                int idx;
                try { idx = n.GetIPProperties().GetIPv4Properties().Index; } catch { continue; }
                if (bak.StartsWith("static:"))
                    Ps("Set-DnsClientServerAddress -InterfaceIndex " + idx + " -ServerAddresses " + bak.Substring(7));
                else
                    Ps("Set-DnsClientServerAddress -InterfaceIndex " + idx + " -ResetServerAddresses");
                settings.Remove(key);
            }
            SaveSettings();
            if (dns != null) { dns.Stop(); dns = null; }
            DnsFlushResolverCache();
            Log("Network DNS restored to normal.");
        }

        void Ps(string command)
        {
            try
            {
                var exe = Path.Combine(sysDir, @"WindowsPowerShell\v1.0\powershell.exe");
                var p = Process.Start(new ProcessStartInfo(exe, "-NoProfile -NonInteractive -Command \"" + command + "\"")
                { CreateNoWindow = true, UseShellExecute = false, RedirectStandardError = true });
                string err = p.StandardError.ReadToEnd();
                p.WaitForExit(15000);
                if (err.Trim().Length > 0) Log("DNS change error: " + err.Trim().Split('\n')[0]);
            }
            catch (Exception ex) { Log("PowerShell failed: " + ex.Message); }
        }

        static string RemoveBlock(string text)
        {
            int a = text.IndexOf(HostsBegin, StringComparison.Ordinal);
            if (a < 0) return text;
            int b = text.IndexOf(HostsEnd, a, StringComparison.Ordinal);
            b = b < 0 ? text.Length : b + HostsEnd.Length;
            return (text.Substring(0, a).TrimEnd('\r', '\n') + "\r\n" + text.Substring(b).TrimStart('\r', '\n'));
        }

        // ---------- tests ----------
        void RunTests()
        {
            testBtn.Enabled = false;
            Log("Testing...");
            var t = new Thread(() =>
            {
                string[] urls = { "https://www.reddit.com/", "https://store.steampowered.com/", "https://discord.com/", "https://sg-hyp-api.hoyoverse.com/", "https://www.google.com/" };
                foreach (var u in urls)
                {
                    var sw = Stopwatch.StartNew();
                    string res;
                    try
                    {
                        var req = (HttpWebRequest)WebRequest.Create(u);
                        req.Timeout = 8000; req.UserAgent = "Mozilla/5.0 NetUnblock";
                        req.AllowAutoRedirect = false;
                        using (var r = (HttpWebResponse)req.GetResponse()) res = "OK (" + (int)r.StatusCode + ")";
                    }
                    catch (WebException ex)
                    {
                        var r = ex.Response as HttpWebResponse;
                        res = r != null ? "OK (" + (int)r.StatusCode + ")" : "BLOCKED (" + ex.Status + ")";
                    }
                    Log(string.Format("{0,-28} {1}  {2} ms", new Uri(u).Host, res, sw.ElapsedMilliseconds));
                }
                BeginInvoke(new Action(() => testBtn.Enabled = true));
            });
            t.IsBackground = true;
            t.Start();
        }
    }

    // Tiny local DNS server: Discord names -> unblocked Cloudflare IP, everything else forwarded unchanged.
    // Needed for voice: Discord's voice engine resolves random servers (c-xxxx-xxxx.discord.media) through Windows DNS.
    internal class DiscordDns
    {
        public static readonly string[] DiscordSuffixes = { "discord.com", "discord.gg", "discord.media", "discordapp.com",
                                                            "discordapp.net", "discord.dev", "discord.new", "discord.co" };
        // Riot's patch/download CDN flips between Cloudflare and CloudFront; the CloudFront route is blocked.
        public static readonly string[] RiotSuffixes = { "riotcdn.net" };
        string[] Suffixes = DiscordSuffixes;
        public void SetSuffixes(string[] s) { Suffixes = s; }
        readonly byte[] cfIp;
        readonly IPEndPoint[] upstreams;
        readonly Action<string> log;
        Socket sock;
        volatile bool running;
        public int Port = 53;

        public DiscordDns(string ip, string[] upstreamIps, Action<string> logger)
        {
            cfIp = IPAddress.Parse(ip).GetAddressBytes();
            upstreams = upstreamIps.Select(u => new IPEndPoint(IPAddress.Parse(u), 53)).ToArray();
            log = logger;
        }

        public bool Running { get { return running; } }

        public bool Start()
        {
            try
            {
                sock = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
                sock.IOControl(-1744830452, new byte[] { 0 }, null);   // SIO_UDP_CONNRESET off
                sock.Bind(new IPEndPoint(IPAddress.Loopback, Port));
            }
            catch (Exception ex)
            {
                log("Discord DNS could not start: " + ex.Message + " (is another DNS tool using port 53?)");
                try { sock.Close(); } catch { }
                return false;
            }
            running = true;
            var t = new Thread(Loop) { IsBackground = true, Name = "DiscordDns" };
            t.Start();
            return true;
        }

        public void Stop()
        {
            running = false;
            try { sock.Close(); } catch { }
        }

        void Loop()
        {
            var buf = new byte[4096];
            while (running)
            {
                EndPoint from = new IPEndPoint(IPAddress.Any, 0);
                int n;
                try { n = sock.ReceiveFrom(buf, ref from); }
                catch { if (running) continue; else break; }
                var pkt = new byte[n];
                Array.Copy(buf, pkt, n);
                var client = from;
                ThreadPool.QueueUserWorkItem(delegate { Handle(pkt, client); });
            }
        }

        void Handle(byte[] pkt, EndPoint client)
        {
            try
            {
                int qend; ushort qtype;
                string name = ParseName(pkt, out qtype, out qend);
                if (name != null && IsDiscord(name))
                {
                    sock.SendTo(BuildAnswer(pkt, qend, qtype), client);
                    return;
                }
            }
            catch { }
            // Ask every upstream at once and pass on the first answer. Asking them one after another
            // made each lookup wait 3 s whenever the router's DNS did not answer.
            try
            {
                using (var u = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp))
                {
                    u.IOControl(-1744830452, new byte[] { 0 }, null);   // ignore ICMP "unreachable" from dead servers
                    u.Bind(new IPEndPoint(IPAddress.Any, 0));
                    var rbuf = new byte[4096];
                    for (int attempt = 0; attempt < 2; attempt++)
                    {
                        foreach (var up in upstreams) { try { u.SendTo(pkt, up); } catch { } }
                        var deadline = DateTime.UtcNow.AddMilliseconds(2000);
                        while (DateTime.UtcNow < deadline)
                        {
                            int left = (int)(deadline - DateTime.UtcNow).TotalMilliseconds;
                            if (left <= 0 || !u.Poll(left * 1000, SelectMode.SelectRead)) break;
                            EndPoint r = new IPEndPoint(IPAddress.Any, 0);
                            int m;
                            try { m = u.ReceiveFrom(rbuf, ref r); } catch { continue; }
                            // must be a reply to this query (same transaction id) from one of our servers
                            if (m < 12 || rbuf[0] != pkt[0] || rbuf[1] != pkt[1]) continue;
                            var rip = ((IPEndPoint)r).Address;
                            if (!upstreams.Any(x => x.Address.Equals(rip))) continue;
                            var resp = new byte[m];
                            Array.Copy(rbuf, resp, m);
                            sock.SendTo(resp, client);
                            return;
                        }
                    }
                }
            }
            catch { }
        }

        bool IsDiscord(string name)
        {
            foreach (var s in Suffixes) if (name == s || name.EndsWith("." + s)) return true;
            return false;
        }

        static string ParseName(byte[] p, out ushort qtype, out int qend)
        {
            qtype = 0; qend = 0;
            if (p.Length < 17) return null;
            var sb = new StringBuilder();
            int off = 12;
            while (off < p.Length && p[off] != 0)
            {
                int len = p[off];
                if (len > 63 || off + 1 + len > p.Length) return null;
                if (sb.Length > 0) sb.Append('.');
                sb.Append(Encoding.ASCII.GetString(p, off + 1, len));
                off += 1 + len;
            }
            off++;
            if (off + 4 > p.Length) return null;
            qtype = (ushort)((p[off] << 8) | p[off + 1]);
            qend = off + 4;
            return sb.ToString().ToLowerInvariant();
        }

        byte[] BuildAnswer(byte[] q, int qend, ushort qtype)
        {
            var ms = new MemoryStream();
            ms.Write(q, 0, 2);                                   // transaction id
            ms.Write(new byte[] { 0x81, 0x80 }, 0, 2);           // response, NOERROR
            bool a = qtype == 1;
            ms.Write(new byte[] { 0, 1, 0, (byte)(a ? 1 : 0), 0, 0, 0, 0 }, 0, 8);
            ms.Write(q, 12, qend - 12);                          // question
            if (a)
            {
                ms.Write(new byte[] { 0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 60, 0, 4 }, 0, 12);
                ms.Write(cfIp, 0, 4);
            }
            return ms.ToArray();                                 // AAAA/others: empty answer -> IPv4 is used
        }
    }

    // Hosts ui\index.html. Only this class touches WebView2, so the app still starts without it.
    internal class WebUi : IDisposable
    {
        readonly Microsoft.Web.WebView2.WinForms.WebView2 view;
        readonly string dir;
        readonly Action<string> onMessage;
        readonly Action<string> onFail;
        bool ready, active = true;

        public static bool Available(string uiDir)
        {
            Microsoft.Web.WebView2.Core.CoreWebView2Environment.SetLoaderDllFolderPath(uiDir);
            return !string.IsNullOrEmpty(Microsoft.Web.WebView2.Core.CoreWebView2Environment.GetAvailableBrowserVersionString());
        }

        public WebUi(Form form, string uiDir, Action<string> message, Action<string> fail)
        {
            dir = uiDir; onMessage = message; onFail = fail;
            view = new Microsoft.Web.WebView2.WinForms.WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = Color.FromArgb(5, 3, 7) };
            form.Controls.Add(view);
            Init();
        }

        async void Init()
        {
            try
            {
                string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "NetUnblock", "WebView2");
                var env = await Microsoft.Web.WebView2.Core.CoreWebView2Environment.CreateAsync(null, data);
                await view.EnsureCoreWebView2Async(env);
                var c = view.CoreWebView2;
                var st = c.Settings;
                st.AreDefaultContextMenusEnabled = false;
                st.AreDevToolsEnabled = false;
                st.IsZoomControlEnabled = false;
                st.IsStatusBarEnabled = false;
                st.AreBrowserAcceleratorKeysEnabled = false;
                st.IsSwipeNavigationEnabled = false;
                c.SetVirtualHostNameToFolderMapping("netunblock.app", dir, Microsoft.Web.WebView2.Core.CoreWebView2HostResourceAccessKind.Allow);
                c.WebMessageReceived += (s, e) => { string m = null; try { m = e.TryGetWebMessageAsString(); } catch { } if (m != null) onMessage(m); };
                c.NewWindowRequested += (s, e) => { e.Handled = true; };
                c.ProcessFailed += (s, e) => { if (e.ProcessFailedKind == Microsoft.Web.WebView2.Core.CoreWebView2ProcessFailedKind.BrowserProcessExited) onFail("browser process exited"); };
                c.Navigate("https://netunblock.app/index.html");
                ready = true;
            }
            catch (Exception ex) { onFail(ex.Message); }
        }

        public void Run(string js)
        {
            if (!ready) return;
            try { view.CoreWebView2.ExecuteScriptAsync(js); } catch { }
        }

        public void SetActive(bool on)
        {
            if (!ready || on == active) return;
            active = on;
            try
            {
                var c = view.CoreWebView2;
                if (on) { view.Visible = true; if (c.IsSuspended) c.Resume(); }
                else { view.Visible = false; c.TrySuspendAsync(); }
            }
            catch { }
        }

        public void Dispose()
        {
            try { if (view.Parent != null) view.Parent.Controls.Remove(view); view.Dispose(); } catch { }
        }
    }

    internal static class Util
    {
        public static void OpenUrl(string url)
        {
            try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); }
            catch (Exception ex) { MessageBox.Show("Could not open browser: " + ex.Message); }
        }
    }

    // Reads donation settings embedded from src/donate.txt
    internal static class Donate
    {
        static System.Collections.Generic.Dictionary<string, string> cfg;
        public static string Get(string key)
        {
            if (cfg == null)
            {
                cfg = new System.Collections.Generic.Dictionary<string, string>();
                var s = typeof(Donate).Assembly.GetManifestResourceStream("donate.txt");
                if (s != null)
                    using (var r = new StreamReader(s))
                    {
                        string line;
                        while ((line = r.ReadLine()) != null)
                        {
                            line = line.Trim();
                            int i = line.IndexOf('=');
                            if (line.Length == 0 || line[0] == '#' || i < 0) continue;
                            cfg[line.Substring(0, i).Trim()] = line.Substring(i + 1).Trim();
                        }
                    }
            }
            string v;
            return cfg.TryGetValue(key, out v) ? v : "";
        }
    }

    internal class DonateForm : Form
    {
        public DonateForm()
        {
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96f, 96f);
            AutoScaleMode = AutoScaleMode.Dpi;
            Text = "Support NetUnblock";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false; MinimizeBox = false; ShowInTaskbar = false;
            StartPosition = FormStartPosition.CenterParent;
            ClientSize = new Size(360, 520);
            BackColor = Color.FromArgb(24, 26, 31); ForeColor = Color.FromArgb(230, 232, 236);
            Font = new Font("Segoe UI", 10f);
            var muted = Color.FromArgb(150, 156, 168);

            var h1 = new Label { Text = "Thanks for supporting! ❤", Font = new Font("Segoe UI Semibold", 14f), AutoSize = true, Location = new Point(20, 14) };
            var india = new Label { Text = "India: pay with UPI", Font = new Font("Segoe UI Semibold", 11f), AutoSize = true, Location = new Point(20, 54) };
            var hint = new Label { Text = "Scan with GPay, PhonePe, Paytm or any UPI app", ForeColor = muted, AutoSize = true, Location = new Point(20, 78) };

            var qr = new PictureBox { Location = new Point(70, 104), Size = new Size(220, 220), SizeMode = PictureBoxSizeMode.Zoom, BackColor = Color.White };
            var s = typeof(DonateForm).Assembly.GetManifestResourceStream("upi_qr.png");
            if (s != null) qr.Image = Image.FromStream(s);

            string upi = Donate.Get("upi_id");
            var upiBox = new TextBox { Text = upi, ReadOnly = true, Location = new Point(20, 338), Width = 230, BackColor = Color.FromArgb(34, 37, 44), ForeColor = Color.FromArgb(230, 232, 236), BorderStyle = BorderStyle.FixedSingle, Font = new Font("Consolas", 10f) };
            var copy = new Button { Text = "Copy", Location = new Point(258, 336), Size = new Size(82, 28), FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(34, 37, 44), Cursor = Cursors.Hand };
            copy.Click += delegate { try { Clipboard.SetText(upi); copy.Text = "Copied!"; } catch { } };

            var intl = new Label { Text = "Outside India", Font = new Font("Segoe UI Semibold", 11f), AutoSize = true, Location = new Point(20, 386) };
            var intlBtn = new Button { Text = "☕  Support on Ko-fi (card / PayPal)", Location = new Point(20, 414), Size = new Size(320, 40), FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(255, 221, 0), ForeColor = Color.FromArgb(24, 26, 31), Font = new Font("Segoe UI Semibold", 10f), Cursor = Cursors.Hand };
            intlBtn.FlatAppearance.BorderSize = 0;
            intlBtn.Click += delegate { Util.OpenUrl(Donate.Get("international")); };

            var close = new Button { Text = "Close", Location = new Point(240, 470), Size = new Size(100, 32), FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(34, 37, 44), DialogResult = DialogResult.OK, Cursor = Cursors.Hand };
            CancelButton = close;
            Shown += delegate { ActiveControl = close; upiBox.SelectionLength = 0; };

            Controls.AddRange(new Control[] { h1, india, hint, qr, upiBox, copy, intl, intlBtn, close });
            ResumeLayout(false);
            PerformLayout();
        }
    }

    internal static class Program
    {
        [STAThread]
        static void Main()
        {
            ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072; // TLS 1.2
            // The WebView2 libraries live in ui\ next to the page.
            AppDomain.CurrentDomain.AssemblyResolve += (s, e) =>
            {
                string f = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "ui", new System.Reflection.AssemblyName(e.Name).Name + ".dll");
                return File.Exists(f) ? System.Reflection.Assembly.LoadFrom(f) : null;
            };
            bool created;
            using (var showSignal = new EventWaitHandle(false, EventResetMode.AutoReset, "NetUnblock_Show", out created))
            {
                // Already running (maybe hidden in the tray): ask that copy to show its window.
                if (!created) { showSignal.Set(); return; }
                Application.EnableVisualStyles();
                var form = new MainForm();
                form.StartHidden = Environment.GetCommandLineArgs().Any(a => a == "--tray");
                var t = new Thread(() => { while (showSignal.WaitOne()) form.ShowFromTray(); });
                t.IsBackground = true;
                t.Start();
                Application.Run(form);
            }
        }
    }
}
