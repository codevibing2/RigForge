using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("RigForge PC Building Studio")]
[assembly: AssemblyDescription("Multi-Region PC Building Studio Launcher")]
[assembly: AssemblyProduct("RigForge")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace RigForgeLauncher
{
    static class Program
    {
        public const string EmbeddedResourceName = "rigforge.pyz";
        public const string AppVersion = "1.0.0";

        [STAThread]
        static int Main(string[] args)
        {
            string host = "127.0.0.1";
            string portArg = null;
            string dbArg = null;
            bool openBrowser = true;
            bool checkOnly = false;
            string extractOnlyPath = null;

            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--version")
                {
                    MessageBox.Show("RigForge PC Building Studio v" + AppVersion, "RigForge", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return 0;
                }
                else if (a == "--check-python")
                {
                    checkOnly = true;
                }
                else if (a == "--no-open")
                {
                    openBrowser = false;
                }
                else if (a == "--open")
                {
                    openBrowser = true;
                }
                else if (a == "--host" && i + 1 < args.Length)
                {
                    host = args[++i];
                }
                else if (a == "--port" && i + 1 < args.Length)
                {
                    portArg = args[++i];
                }
                else if (a == "--db" && i + 1 < args.Length)
                {
                    dbArg = args[++i];
                }
                else if (a == "--extract-only" && i + 1 < args.Length)
                {
                    extractOnlyPath = args[++i];
                }
            }

            if (extractOnlyPath != null)
            {
                try
                {
                    ExtractEmbeddedArchive(extractOnlyPath);
                    return 0;
                }
                catch (Exception ex)
                {
                    MessageBox.Show("Failed to extract RigForge payload:\n" + ex.Message, "RigForge Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }
            }

            if (checkOnly)
            {
                PythonCommand found = FindPython3();
                return found != null ? 0 : 2;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string pyzPath;
            try
            {
                string appDir = Path.Combine(GetLocalDataRoot(), "app");
                pyzPath = Path.Combine(appDir, "rigforge.pyz");
                ExtractEmbeddedArchive(pyzPath);
            }
            catch (Exception ex)
            {
                MessageBox.Show("Could not unpack RigForge:\n\n" + ex.Message, "RigForge — Startup Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }

            PythonCommand python = FindPython3();
            if (python == null)
            {
                ShowMissingPythonDialog();
                return 2;
            }

            string dbPath = !string.IsNullOrEmpty(dbArg)
                ? dbArg
                : Path.Combine(GetLocalDataRoot(), "rigforge.db");

            if (string.IsNullOrEmpty(host) || host.Equals("localhost", StringComparison.OrdinalIgnoreCase))
            {
                host = "127.0.0.1";
            }

            Application.Run(new LauncherForm(python, pyzPath, host, portArg, dbPath, openBrowser));
            return 0;
        }

        public static string GetLocalDataRoot()
        {
            string baseDir = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (string.IsNullOrEmpty(baseDir))
            {
                baseDir = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
            }
            if (string.IsNullOrEmpty(baseDir))
            {
                baseDir = Path.GetTempPath();
            }
            return Path.Combine(baseDir, "RigForge");
        }

        private static void ExtractEmbeddedArchive(string targetPath)
        {
            Assembly asm = Assembly.GetExecutingAssembly();
            using (Stream res = asm.GetManifestResourceStream(EmbeddedResourceName))
            {
                if (res == null)
                {
                    throw new InvalidOperationException("Embedded resource '" + EmbeddedResourceName + "' is missing.");
                }
                byte[] payload;
                using (MemoryStream ms = new MemoryStream())
                {
                    res.CopyTo(ms);
                    payload = ms.ToArray();
                }

                string parent = Path.GetDirectoryName(Path.GetFullPath(targetPath));
                if (!string.IsNullOrEmpty(parent) && !Directory.Exists(parent))
                {
                    Directory.CreateDirectory(parent);
                }

                if (File.Exists(targetPath))
                {
                    string existingHash = ComputeSha256(File.ReadAllBytes(targetPath));
                    string newHash = ComputeSha256(payload);
                    if (existingHash == newHash)
                    {
                        return;
                    }
                }

                File.WriteAllBytes(targetPath, payload);
            }
        }

        private static string ComputeSha256(byte[] data)
        {
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(data);
                StringBuilder sb = new StringBuilder(hash.Length * 2);
                foreach (byte b in hash)
                {
                    sb.Append(b.ToString("x2"));
                }
                return sb.ToString();
            }
        }

        public class PythonCommand
        {
            public string Executable;
            public string PrefixArgs;

            public PythonCommand(string executable, string prefixArgs)
            {
                Executable = executable;
                PrefixArgs = prefixArgs;
            }
        }

        private static PythonCommand FindPython3()
        {
            List<PythonCommand> candidates = new List<PythonCommand>();
            candidates.Add(new PythonCommand("py", "-3"));
            candidates.Add(new PythonCommand("python3", ""));
            candidates.Add(new PythonCommand("python", ""));

            string localPrograms = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs", "Python");
            AddPythonDirs(candidates, localPrograms);

            string progFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            AddPythonDirs(candidates, progFiles);

            foreach (PythonCommand cmd in candidates)
            {
                if (IsValidPython3(cmd))
                {
                    return cmd;
                }
            }
            return null;
        }

        private static void AddPythonDirs(List<PythonCommand> candidates, string root)
        {
            try
            {
                if (string.IsNullOrEmpty(root) || !Directory.Exists(root))
                {
                    return;
                }
                string[] dirs = Directory.GetDirectories(root, "Python3*");
                Array.Sort(dirs);
                Array.Reverse(dirs);
                foreach (string d in dirs)
                {
                    string exe = Path.Combine(d, "python.exe");
                    if (File.Exists(exe) && exe.IndexOf("\\WindowsApps\\", StringComparison.OrdinalIgnoreCase) < 0)
                    {
                        candidates.Add(new PythonCommand(exe, ""));
                    }
                }
            }
            catch
            {
                // Ignore unreadable directories
            }
        }

        private static bool IsValidPython3(PythonCommand cmd)
        {
            try
            {
                string checkArgs = string.IsNullOrEmpty(cmd.PrefixArgs)
                    ? "-c \"import sys; print(sys.version_info[0])\""
                    : cmd.PrefixArgs + " -c \"import sys; print(sys.version_info[0])\"";

                ProcessStartInfo psi = new ProcessStartInfo(cmd.Executable, checkArgs);
                psi.CreateNoWindow = true;
                psi.UseShellExecute = false;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;

                using (Process p = Process.Start(psi))
                {
                    if (p == null)
                    {
                        return false;
                    }
                    string output = p.StandardOutput.ReadToEnd().Trim();
                    if (!p.WaitForExit(3500))
                    {
                        try { p.Kill(); } catch { }
                        return false;
                    }
                    return p.ExitCode == 0 && output == "3";
                }
            }
            catch
            {
                return false;
            }
        }

        private static void ShowMissingPythonDialog()
        {
            string msg =
                "RigForge needs Python 3.8+ installed on Windows to run its local studio server.\n\n" +
                "Quick install options:\n" +
                "  • Click 'Yes' to open the official Python download page.\n" +
                "  • Or run in PowerShell / Terminal:\n" +
                "      winget install -e --id Python.Python.3.12\n\n" +
                "Tip: During Python setup, check 'Add python.exe to PATH'.\n\n" +
                "Open python.org downloads now?";

            DialogResult result = MessageBox.Show(
                msg,
                "RigForge — Python 3 Required",
                MessageBoxButtons.YesNo,
                MessageBoxIcon.Information);

            if (result == DialogResult.Yes)
            {
                try
                {
                    Process.Start(new ProcessStartInfo("https://www.python.org/downloads/windows/")
                    {
                        UseShellExecute = true
                    });
                }
                catch { }
            }
        }
    }

    class LauncherForm : Form
    {
        private readonly Program.PythonCommand _python;
        private readonly string _pyzPath;
        private readonly string _host;
        private readonly string _portArg;
        private readonly string _dbPath;
        private readonly bool _openOnReady;

        private Process _serverProcess;
        private string _url = "";
        private bool _browserOpened = false;
        private bool _stopping = false;
        private readonly StringBuilder _errorLog = new StringBuilder();

        private readonly Label _statusDot;
        private readonly Label _statusLabel;
        private readonly Label _metaLabel;
        private readonly LinkLabel _urlLink;
        private readonly Button _openBtn;
        private readonly Button _copyBtn;
        private readonly Button _dataBtn;
        private readonly Button _stopBtn;

        private static readonly Color BgDark = Color.FromArgb(11, 17, 32);
        private static readonly Color SurfaceDark = Color.FromArgb(20, 30, 48);
        private static readonly Color BorderDark = Color.FromArgb(45, 58, 82);
        private static readonly Color AccentCyan = Color.FromArgb(56, 189, 248);
        private static readonly Color OkGreen = Color.FromArgb(52, 211, 153);
        private static readonly Color ErrRed = Color.FromArgb(248, 113, 113);
        private static readonly Color TextPrimary = Color.FromArgb(241, 245, 249);
        private static readonly Color TextMuted = Color.FromArgb(148, 163, 184);

        public LauncherForm(
            Program.PythonCommand python,
            string pyzPath,
            string host,
            string portArg,
            string dbPath,
            bool openOnReady)
        {
            _python = python;
            _pyzPath = pyzPath;
            _host = host;
            _portArg = portArg;
            _dbPath = dbPath;
            _openOnReady = openOnReady;

            Text = "RigForge — PC Building Studio";
            StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            ClientSize = new Size(460, 224);
            BackColor = BgDark;
            ForeColor = TextPrimary;
            Font = new Font("Segoe UI", 9.5f, FontStyle.Regular);

            try
            {
                Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            }
            catch { }

            Panel header = new Panel();
            header.BackColor = SurfaceDark;
            header.Location = new Point(0, 0);
            header.Size = new Size(460, 62);
            Controls.Add(header);

            Label title = new Label();
            title.Text = "RIGFORGE";
            title.Font = new Font("Segoe UI", 14f, FontStyle.Bold);
            title.ForeColor = TextPrimary;
            title.Location = new Point(20, 12);
            title.AutoSize = true;
            header.Controls.Add(title);

            Label subtitle = new Label();
            subtitle.Text = "PC BUILDING STUDIO";
            subtitle.Font = new Font("Segoe UI", 7.5f, FontStyle.Bold);
            subtitle.ForeColor = AccentCyan;
            subtitle.Location = new Point(22, 38);
            subtitle.AutoSize = true;
            header.Controls.Add(subtitle);

            _statusDot = new Label();
            _statusDot.Text = "●";
            _statusDot.Font = new Font("Segoe UI", 11f, FontStyle.Bold);
            _statusDot.ForeColor = AccentCyan;
            _statusDot.Location = new Point(352, 20);
            _statusDot.AutoSize = true;
            header.Controls.Add(_statusDot);

            _statusLabel = new Label();
            _statusLabel.Text = "Starting...";
            _statusLabel.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
            _statusLabel.ForeColor = TextPrimary;
            _statusLabel.Location = new Point(372, 22);
            _statusLabel.AutoSize = true;
            header.Controls.Add(_statusLabel);

            Label sep = new Label();
            sep.BackColor = BorderDark;
            sep.Location = new Point(0, 62);
            sep.Size = new Size(460, 1);
            Controls.Add(sep);

            Label urlCaption = new Label();
            urlCaption.Text = "Local studio URL:";
            urlCaption.ForeColor = TextMuted;
            urlCaption.Location = new Point(22, 82);
            urlCaption.AutoSize = true;
            Controls.Add(urlCaption);

            _urlLink = new LinkLabel();
            _urlLink.Text = "Waiting for server...";
            _urlLink.LinkColor = AccentCyan;
            _urlLink.ActiveLinkColor = Color.White;
            _urlLink.DisabledLinkColor = TextMuted;
            _urlLink.Enabled = false;
            _urlLink.Font = new Font("Consolas", 10.5f, FontStyle.Bold);
            _urlLink.Location = new Point(22, 104);
            _urlLink.AutoSize = true;
            _urlLink.LinkClicked += (s, e) => OpenBrowser();
            Controls.Add(_urlLink);

            _metaLabel = new Label();
            _metaLabel.Text = "Database: " + _dbPath;
            _metaLabel.ForeColor = TextMuted;
            _metaLabel.Font = new Font("Segoe UI", 8.2f, FontStyle.Regular);
            _metaLabel.Location = new Point(22, 134);
            _metaLabel.Size = new Size(416, 22);
            _metaLabel.AutoEllipsis = true;
            Controls.Add(_metaLabel);

            _openBtn = CreateButton("Open Browser", 22, 168, 122, true);
            _openBtn.Enabled = false;
            _openBtn.Click += (s, e) => OpenBrowser();
            Controls.Add(_openBtn);

            _copyBtn = CreateButton("Copy URL", 152, 168, 92, false);
            _copyBtn.Enabled = false;
            _copyBtn.Click += (s, e) =>
            {
                if (!string.IsNullOrEmpty(_url))
                {
                    try { Clipboard.SetText(_url); } catch { }
                }
            };
            Controls.Add(_copyBtn);

            _dataBtn = CreateButton("Data Folder", 252, 168, 94, false);
            _dataBtn.Click += (s, e) => OpenDataFolder();
            Controls.Add(_dataBtn);

            _stopBtn = CreateButton("Stop & Exit", 354, 168, 84, false);
            _stopBtn.Click += (s, e) => Close();
            Controls.Add(_stopBtn);

            Shown += (s, e) => StartServer();
            FormClosing += (s, e) => StopServer();
        }

        private Button CreateButton(string text, int x, int y, int width, bool primary)
        {
            Button btn = new Button();
            btn.Text = text;
            btn.Location = new Point(x, y);
            btn.Size = new Size(width, 34);
            btn.FlatStyle = FlatStyle.Flat;
            btn.FlatAppearance.BorderColor = primary ? AccentCyan : BorderDark;
            btn.BackColor = primary ? AccentCyan : SurfaceDark;
            btn.ForeColor = primary ? Color.FromArgb(10, 18, 32) : TextPrimary;
            btn.Font = new Font("Segoe UI", 8.8f, primary ? FontStyle.Bold : FontStyle.Regular);
            btn.Cursor = Cursors.Hand;
            return btn;
        }

        private void StartServer()
        {
            try
            {
                StringBuilder args = new StringBuilder();
                if (!string.IsNullOrEmpty(_python.PrefixArgs))
                {
                    args.Append(_python.PrefixArgs).Append(' ');
                }
                args.Append("-u ");
                args.Append(QuoteArg(_pyzPath));
                args.Append(" --no-open");
                args.Append(" --host ").Append(QuoteArg(_host));
                if (!string.IsNullOrEmpty(_portArg))
                {
                    args.Append(" --port ").Append(QuoteArg(_portArg));
                }
                if (!string.IsNullOrEmpty(_dbPath))
                {
                    args.Append(" --db ").Append(QuoteArg(_dbPath));
                }

                ProcessStartInfo psi = new ProcessStartInfo(_python.Executable, args.ToString());
                psi.CreateNoWindow = true;
                psi.UseShellExecute = false;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = Encoding.UTF8;
                psi.StandardErrorEncoding = Encoding.UTF8;
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";
                psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";

                _serverProcess = new Process();
                _serverProcess.StartInfo = psi;
                _serverProcess.EnableRaisingEvents = true;
                _serverProcess.OutputDataReceived += OnServerOutput;
                _serverProcess.ErrorDataReceived += OnServerError;
                _serverProcess.Exited += OnServerExited;

                _serverProcess.Start();
                _serverProcess.BeginOutputReadLine();
                _serverProcess.BeginErrorReadLine();
            }
            catch (Exception ex)
            {
                SetError("Failed to start server: " + ex.Message);
            }
        }

        private static string QuoteArg(string val)
        {
            if (string.IsNullOrEmpty(val))
            {
                return "\"\"";
            }
            // Escape backslashes and quotes per Windows CommandLineToArgvW rules.
            StringBuilder sb = new StringBuilder();
            sb.Append('"');
            int backslashes = 0;
            foreach (char ch in val)
            {
                if (ch == '\\')
                {
                    backslashes++;
                }
                else if (ch == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0)
                    {
                        sb.Append('\\', backslashes);
                        backslashes = 0;
                    }
                    sb.Append(ch);
                }
            }
            if (backslashes > 0)
            {
                sb.Append('\\', backslashes * 2);
            }
            sb.Append('"');
            return sb.ToString();
        }

        private void OnServerOutput(object sender, DataReceivedEventArgs e)
        {
            if (string.IsNullOrEmpty(e.Data))
            {
                return;
            }
            Match m = Regex.Match(e.Data, @"https?://[^\s]+");
            if (m.Success && string.IsNullOrEmpty(_url))
            {
                string parsedUrl = Regex.Replace(
                    m.Value.TrimEnd('/'),
                    @"^(https?://)localhost(?=[:/]|$)",
                    "$1127.0.0.1",
                    RegexOptions.IgnoreCase);
                _url = parsedUrl;
                string line = e.Data;
                SafeInvoke(() =>
                {
                    _statusDot.ForeColor = AccentCyan;
                    _statusLabel.Text = "Warming up...";
                    _urlLink.Text = _url;

                    Match partsMatch = Regex.Match(line, @"\(([^)]+parts loaded)\)");
                    if (partsMatch.Success)
                    {
                        _metaLabel.Text = partsMatch.Groups[1].Value + "  •  DB: " + _dbPath;
                    }
                });

                Thread healthThread = new Thread(() => WaitForBackendReady(parsedUrl));
                healthThread.IsBackground = true;
                healthThread.Start();
            }
        }

        private bool ProbeEndpoint(string endpointUrl, out int statusCode)
        {
            statusCode = 0;
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(endpointUrl);
                req.Method = "GET";
                req.Proxy = null;
                req.KeepAlive = false;
                req.Timeout = 2000;
                req.ReadWriteTimeout = 2000;
                req.Accept = "application/json";
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                {
                    statusCode = (int)resp.StatusCode;
                    return statusCode >= 200 && statusCode < 300;
                }
            }
            catch (WebException wex)
            {
                HttpWebResponse errResp = wex.Response as HttpWebResponse;
                if (errResp != null)
                {
                    statusCode = (int)errResp.StatusCode;
                    try { errResp.Close(); } catch { }
                }
                return false;
            }
            catch
            {
                return false;
            }
        }

        private void WaitForBackendReady(string baseUrl)
        {
            string healthUrl = baseUrl.TrimEnd('/') + "/api/health";
            string bootstrapUrl = baseUrl.TrimEnd('/') + "/api/bootstrap";
            DateTime deadline = DateTime.UtcNow.AddSeconds(25);
            bool healthy = false;

            while (!_stopping && DateTime.UtcNow < deadline)
            {
                Process p = _serverProcess;
                if (p == null || p.HasExited)
                {
                    return;
                }

                int code;
                if (ProbeEndpoint(healthUrl, out code))
                {
                    healthy = true;
                    break;
                }
                if (code == 404 && ProbeEndpoint(bootstrapUrl, out code))
                {
                    healthy = true;
                    break;
                }

                Thread.Sleep(200);
            }

            if (_stopping)
            {
                return;
            }

            Process proc = _serverProcess;
            if (proc == null || proc.HasExited)
            {
                return;
            }

            SafeInvoke(() =>
            {
                _statusDot.ForeColor = OkGreen;
                _statusLabel.Text = healthy ? "Running" : "Ready";
                _urlLink.Text = _url;
                _urlLink.Enabled = true;
                _openBtn.Enabled = true;
                _copyBtn.Enabled = true;

                if (_openOnReady && !_browserOpened)
                {
                    _browserOpened = true;
                    OpenBrowser();
                }
            });
        }

        private void OnServerError(object sender, DataReceivedEventArgs e)
        {
            if (string.IsNullOrEmpty(e.Data))
            {
                return;
            }
            lock (_errorLog)
            {
                if (_errorLog.Length < 4000)
                {
                    _errorLog.AppendLine(e.Data);
                }
            }
        }

        private void OnServerExited(object sender, EventArgs e)
        {
            if (_stopping)
            {
                return;
            }
            string details;
            lock (_errorLog)
            {
                details = _errorLog.ToString().Trim();
            }
            SafeInvoke(() =>
            {
                if (string.IsNullOrEmpty(details))
                {
                    details = "The local RigForge server stopped unexpectedly.";
                }
                SetError("Stopped");
                MessageBox.Show(details, "RigForge — Server Stopped", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            });
        }

        private void SetError(string statusText)
        {
            _statusDot.ForeColor = ErrRed;
            _statusLabel.Text = statusText;
            _urlLink.Enabled = false;
            _openBtn.Enabled = false;
            _copyBtn.Enabled = false;
        }

        private void SafeInvoke(Action action)
        {
            if (IsDisposed || !IsHandleCreated)
            {
                return;
            }
            try
            {
                BeginInvoke(action);
            }
            catch { }
        }

        private void OpenBrowser()
        {
            if (string.IsNullOrEmpty(_url))
            {
                return;
            }
            try
            {
                Process.Start(new ProcessStartInfo(_url) { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                MessageBox.Show("Could not open browser:\n" + ex.Message, "RigForge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private void OpenDataFolder()
        {
            try
            {
                string dir = Path.GetDirectoryName(Path.GetFullPath(_dbPath));
                if (!string.IsNullOrEmpty(dir))
                {
                    if (!Directory.Exists(dir))
                    {
                        Directory.CreateDirectory(dir);
                    }
                    Process.Start(new ProcessStartInfo(dir) { UseShellExecute = true });
                }
            }
            catch { }
        }

        private void StopServer()
        {
            _stopping = true;
            Process p = _serverProcess;
            _serverProcess = null;
            if (p == null)
            {
                return;
            }
            try
            {
                if (!p.HasExited)
                {
                    // Kill entire process tree so py.exe launcher does not leave python.exe orphaned.
                    int pid = p.Id;
                    try
                    {
                        ProcessStartInfo tk = new ProcessStartInfo("taskkill", "/PID " + pid + " /T /F");
                        tk.CreateNoWindow = true;
                        tk.UseShellExecute = false;
                        using (Process killer = Process.Start(tk))
                        {
                            if (killer != null)
                            {
                                killer.WaitForExit(3000);
                            }
                        }
                    }
                    catch { }
                    try
                    {
                        if (!p.HasExited)
                        {
                            p.Kill();
                        }
                    }
                    catch { }
                    try
                    {
                        p.WaitForExit(1500);
                    }
                    catch { }
                }
            }
            catch { }
            finally
            {
                try { p.Dispose(); } catch { }
            }
        }
    }
}
