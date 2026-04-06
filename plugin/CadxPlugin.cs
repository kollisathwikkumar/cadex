// CADX AI Agent - AutoCAD 2026 Plugin
// Creates a dockable sidebar palette with embedded WebView2 browser
// and automatically starts the local CADX FastAPI backend when needed.
//
// Commands:
//   CADXPANEL  - Open/show the AI Agent sidebar
//   CADXHIDE   - Hide the sidebar

using System;
using System.Diagnostics;
using System.IO;
using System.Net.Http;
using System.Reflection;
using System.Text.Json;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Autodesk.AutoCAD.Runtime;
using Autodesk.AutoCAD.Windows;
using AcadApp = Autodesk.AutoCAD.ApplicationServices.Application;

[assembly: CommandClass(typeof(Cadx.Plugin.Commands))]
[assembly: ExtensionApplication(typeof(Cadx.Plugin.CadxApp))]

namespace Cadx.Plugin
{
    internal sealed class BackendBootstrapResult
    {
        public bool IsReady { get; init; }
        public string Message { get; init; } = string.Empty;
    }

    internal sealed class BackendProbeResult
    {
        public bool Responded { get; init; }
        public bool IsReady { get; init; }
        public bool VersionMismatch { get; init; }
        public string ApiVersion { get; init; } = string.Empty;
        public string Message { get; init; } = string.Empty;
    }

    internal static class BackendBootstrapper
    {
        private const int BackendPort = 8001;
        private const string StatusUrl = "http://127.0.0.1:8001/health";
        private const string ExpectedApiVersion = "2026-04-03.3";
        private static readonly HttpClient Http = new HttpClient
        {
            Timeout = TimeSpan.FromSeconds(2),
        };
        private static readonly object SyncRoot = new object();
        private static readonly StringBuilder LogBuffer = new StringBuilder();
        private static Process _backendProcess;

        public static async Task<BackendBootstrapResult> EnsureReadyAsync()
        {
            var probe = await ProbeBackendAsync();
            if (probe.IsReady)
            {
                return new BackendBootstrapResult
                {
                    IsReady = true,
                        Message = "CADX backend is ready.",
                };
            }

            string startupError = null;
            lock (SyncRoot)
            {
                if (probe.VersionMismatch)
                {
                    if (!TryStopBackendOnPort(BackendPort, out startupError))
                    {
                        return new BackendBootstrapResult
                        {
                            IsReady = false,
                            Message = startupError,
                        };
                    }
                    _backendProcess = null;
                }

                if (_backendProcess == null || _backendProcess.HasExited)
                {
                    if (!TryStartBackend(out startupError))
                    {
                        return new BackendBootstrapResult
                        {
                            IsReady = false,
                            Message = startupError,
                        };
                    }
                }
            }

            for (var attempt = 0; attempt < 30; attempt++)
            {
                probe = await ProbeBackendAsync();
                if (probe.IsReady)
                {
                    return new BackendBootstrapResult
                    {
                        IsReady = true,
                        Message = "CADX backend started successfully.",
                    };
                }

                if (_backendProcess != null && _backendProcess.HasExited)
                {
                    return new BackendBootstrapResult
                    {
                        IsReady = false,
                        Message = "CADX backend exited before becoming ready.\n\n" + GetRecentLogs(),
                    };
                }

                await Task.Delay(500);
            }

            return new BackendBootstrapResult
            {
                IsReady = false,
                Message = "Timed out waiting for the CADX backend on http://127.0.0.1:8001.\n\n" + GetRecentLogs(),
            };
        }

        private static async Task<BackendProbeResult> ProbeBackendAsync()
        {
            try
            {
                using var response = await Http.GetAsync(StatusUrl);
                var body = await response.Content.ReadAsStringAsync();
                if (!response.IsSuccessStatusCode)
                {
                    return new BackendProbeResult
                    {
                        Responded = true,
                        Message = $"Backend health check failed ({(int)response.StatusCode}).",
                    };
                }

                string status = string.Empty;
                string apiVersion = string.Empty;
                try
                {
                    using var json = JsonDocument.Parse(body);
                    if (json.RootElement.TryGetProperty("status", out var statusNode))
                    {
                        status = statusNode.GetString() ?? string.Empty;
                    }
                    if (json.RootElement.TryGetProperty("api_version", out var versionNode))
                    {
                        apiVersion = versionNode.GetString() ?? string.Empty;
                    }
                }
                catch (System.Exception ex)
                {
                    return new BackendProbeResult
                    {
                        Responded = true,
                        Message = "Backend health endpoint returned invalid JSON: " + ex.Message,
                    };
                }

                var ready = string.Equals(status, "ok", StringComparison.OrdinalIgnoreCase) &&
                            string.Equals(apiVersion, ExpectedApiVersion, StringComparison.Ordinal);

                var versionMismatch = string.Equals(status, "ok", StringComparison.OrdinalIgnoreCase) &&
                                      !string.Equals(apiVersion, ExpectedApiVersion, StringComparison.Ordinal);

                if (ready)
                {
                    return new BackendProbeResult
                    {
                        Responded = true,
                        IsReady = true,
                        ApiVersion = apiVersion,
                        Message = "CADX backend is ready.",
                    };
                }

                if (versionMismatch)
                {
                    AppendLog($"Detected stale CADX backend on port {BackendPort}. API version '{apiVersion}' does not match expected '{ExpectedApiVersion}'.");
                }

                return new BackendProbeResult
                {
                    Responded = true,
                    ApiVersion = apiVersion,
                    VersionMismatch = versionMismatch,
                    Message = versionMismatch
                        ? $"Detected outdated CADX backend (API '{apiVersion}' vs expected '{ExpectedApiVersion}'). Restarting it automatically."
                        : "CADX backend health check did not report ready status.",
                };
            }
            catch
            {
                return new BackendProbeResult
                {
                    Responded = false,
                    Message = "CADX backend is not responding yet.",
                };
            }
        }

        private static bool TryStopBackendOnPort(int port, out string error)
        {
            error = null;
            try
            {
                var pid = FindListeningProcessId(port);
                if (pid <= 0)
                {
                    AppendLog($"No existing backend process found on port {port}; continuing with fresh startup.");
                    return true;
                }

                if (pid == Process.GetCurrentProcess().Id)
                {
                    error = $"Port {port} is owned by the AutoCAD host process, so CADX cannot recycle it automatically.";
                    return false;
                }

                var process = Process.GetProcessById(pid);
                AppendLog($"Stopping stale backend on port {port} (PID {pid}, '{process.ProcessName}').");
                process.Kill(true);
                if (!process.WaitForExit(5000))
                {
                    error = $"Timed out waiting for stale backend PID {pid} on port {port} to exit.";
                    return false;
                }
                return true;
            }
            catch (System.Exception ex)
            {
                error = $"Unable to stop stale backend on port {port}: {ex.Message}";
                return false;
            }
        }

        private static int FindListeningProcessId(int port)
        {
            var psi = new ProcessStartInfo
            {
                FileName = "netstat",
                Arguments = "-ano -p tcp",
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            };

            using var process = Process.Start(psi);
            if (process == null)
            {
                return 0;
            }

            var output = process.StandardOutput.ReadToEnd();
            process.WaitForExit(3000);

            foreach (var rawLine in output.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var line = rawLine.Trim();
                if (!line.StartsWith("TCP", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                var parts = Regex.Split(line, "\\s+");
                if (parts.Length < 5)
                {
                    continue;
                }

                var localAddress = parts[1];
                var state = parts[3];
                var pidToken = parts[4];

                if (!state.Equals("LISTENING", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                if (!localAddress.EndsWith(":" + port, StringComparison.Ordinal))
                {
                    continue;
                }

                if (int.TryParse(pidToken, out var pid))
                {
                    return pid;
                }
            }

            return 0;
        }

        private static bool TryStartBackend(out string error)
        {
            error = null;
            var repoRoot = FindRepoRoot();
            if (string.IsNullOrWhiteSpace(repoRoot))
            {
                error = "Could not locate the CADX workspace root next to the plugin DLL. " +
                        "Load the plugin from the CADX repo build output or start the backend manually.";
                return false;
            }

            var launchers = new[]
            {
                new { FileName = "python", Arguments = "-m uvicorn app:app --host 127.0.0.1 --port 8001" },
                new { FileName = "py", Arguments = "-3 -m uvicorn app:app --host 127.0.0.1 --port 8001" },
            };

            var failures = new StringBuilder();
            foreach (var launcher in launchers)
            {
                try
                {
                    var psi = new ProcessStartInfo
                    {
                        FileName = launcher.FileName,
                        Arguments = launcher.Arguments,
                        WorkingDirectory = repoRoot,
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        RedirectStandardOutput = true,
                        RedirectStandardError = true,
                    };
                    psi.Environment["PYTHONUNBUFFERED"] = "1";

                    var process = Process.Start(psi);
                    if (process == null)
                    {
                        failures.AppendLine($"Failed to start launcher '{launcher.FileName}'.");
                        continue;
                    }

                    process.OutputDataReceived += (_, args) =>
                    {
                        if (!string.IsNullOrWhiteSpace(args.Data))
                        {
                            AppendLog(args.Data);
                        }
                    };
                    process.ErrorDataReceived += (_, args) =>
                    {
                        if (!string.IsNullOrWhiteSpace(args.Data))
                        {
                            AppendLog(args.Data);
                        }
                    };
                    process.BeginOutputReadLine();
                    process.BeginErrorReadLine();

                    _backendProcess = process;
                    AppendLog($"Started CADX backend with '{launcher.FileName}' in '{repoRoot}'.");
                    return true;
                }
                catch (System.Exception ex)
                {
                    failures.AppendLine($"{launcher.FileName}: {ex.Message}");
                }
            }

            error = "Unable to start the CADX backend automatically.\n\n" + failures;
            return false;
        }

        private static string FindRepoRoot()
        {
            var assemblyDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
            if (string.IsNullOrWhiteSpace(assemblyDir))
            {
                return null;
            }

            var current = new DirectoryInfo(assemblyDir);
            while (current != null)
            {
                var appPy = Path.Combine(current.FullName, "app.py");
                var staticPanel = Path.Combine(current.FullName, "static", "panel.html");
                if (File.Exists(appPy) && File.Exists(staticPanel))
                {
                    return current.FullName;
                }
                current = current.Parent;
            }

            return null;
        }

        private static void AppendLog(string line)
        {
            lock (SyncRoot)
            {
                LogBuffer.AppendLine(line);
                if (LogBuffer.Length > 4000)
                {
                    LogBuffer.Remove(0, LogBuffer.Length - 4000);
                }
            }
        }

        private static string GetRecentLogs()
        {
            lock (SyncRoot)
            {
                return LogBuffer.Length == 0
                    ? "No backend logs were captured."
                    : LogBuffer.ToString();
            }
        }
    }

    public class BrowserHost : UserControl
    {
        private readonly WebView2 _webView;
        private readonly string _url;
        private int _refreshToken;
        private static readonly System.Drawing.Color Dark =
            System.Drawing.Color.FromArgb(255, 30, 30, 30);

        public BrowserHost(string url)
        {
            _url = url;
            BackColor = Dark;
            Dock = DockStyle.Fill;

            _webView = new WebView2
            {
                Dock = DockStyle.Fill,
                DefaultBackgroundColor = Dark
            };

            Controls.Add(_webView);
            RefreshPanel();
        }

        public void RefreshPanel()
        {
            _refreshToken++;
            InitAsync(_refreshToken);
        }

        private async void InitAsync(int refreshToken)
        {
            try
            {
                var userDataFolder = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                    "CADX", "WebView2");
                var env = await CoreWebView2Environment.CreateAsync(
                    null, userDataFolder, null);
                await _webView.EnsureCoreWebView2Async(env);

                if (refreshToken != _refreshToken)
                {
                    return;
                }

                _webView.CoreWebView2.NavigateToString(BuildStatusHtml(
                    "Starting CADX Copilot",
                    "Checking the local CADX backend and starting it if needed..."));

                var bootstrap = await BackendBootstrapper.EnsureReadyAsync();
                if (refreshToken != _refreshToken)
                {
                    return;
                }

                if (bootstrap.IsReady)
                {
                    _webView.CoreWebView2.Navigate(_url);
                }
                else
                {
                    _webView.CoreWebView2.NavigateToString(BuildStatusHtml(
                        "CADX Backend Unavailable",
                        bootstrap.Message));
                }
            }
            catch (System.Exception ex)
            {
                var lbl = new Label
                {
                    Text = "WebView2 runtime not found.\n\n" + ex.Message +
                           "\n\nDownload from:\nmicrosoft.com/edge/webview2",
                    ForeColor = System.Drawing.Color.White,
                    BackColor = Dark,
                    Dock = DockStyle.Fill,
                    TextAlign = System.Drawing.ContentAlignment.MiddleCenter,
                    Font = new System.Drawing.Font("Segoe UI", 10)
                };
                Controls.Clear();
                Controls.Add(lbl);
            }
        }

        public override System.Drawing.Color BackColor
        {
            get => base.BackColor;
            set => base.BackColor = (value.A < 255) ? Dark : value;
        }

        private static string BuildStatusHtml(string title, string message)
        {
            string Encode(string value) => System.Net.WebUtility.HtmlEncode(value ?? string.Empty)
                .Replace("\n", "<br>");

            return $@"
<!DOCTYPE html>
<html lang=""en"">
<head>
  <meta charset=""utf-8"" />
  <style>
    body {{
      margin: 0;
      font-family: Segoe UI, sans-serif;
      background: #1e1e1e;
      color: #f3f3f3;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
    }}
    .card {{
      width: min(92%, 420px);
      background: #252526;
      border: 1px solid #3b3b3b;
      border-radius: 12px;
      padding: 24px;
      box-shadow: 0 16px 40px rgba(0,0,0,.28);
    }}
    h1 {{
      margin: 0 0 12px 0;
      font-size: 22px;
      color: #ffffff;
    }}
    p {{
      margin: 0;
      line-height: 1.6;
      color: #d0d0d0;
      word-break: break-word;
    }}
  </style>
</head>
<body>
  <div class=""card"">
    <h1>{Encode(title)}</h1>
    <p>{Encode(message)}</p>
  </div>
</body>
</html>";
        }
    }

    public class CadxApp : IExtensionApplication
    {
        public void Initialize()
        {
            var doc = AcadApp.DocumentManager.MdiActiveDocument;
            if (doc != null)
            {
                doc.Editor.WriteMessage(
                    "\n========================================" +
                    "\n  CADX Copilot v4.0 loaded" +
                    "\n  Type CADXPANEL to open sidebar" +
                    "\n========================================\n");
            }
        }

        public void Terminate() { }
    }

    public class Commands
    {
        private static PaletteSet _paletteSet;
        private static BrowserHost _host;
        private const string PanelUrl = "http://127.0.0.1:8001/panel";

        [CommandMethod("CADXPANEL", CommandFlags.Modal)]
        public void ShowPanel()
        {
            if (_paletteSet == null)
            {
                _paletteSet = new PaletteSet(
                    "CADX Copilot",
                    "CADXPANEL",
                    new Guid("7E37B4A1-CA00-4B5E-A1D2-CA0000000001"));

                _paletteSet.MinimumSize = new System.Drawing.Size(360, 500);
                _paletteSet.DockEnabled = DockSides.Left | DockSides.Right;

                _host = new BrowserHost(PanelUrl);
                _paletteSet.Add("CADX", _host);
            }
            else
            {
                _host?.RefreshPanel();
            }

            _paletteSet.Visible = true;
            _paletteSet.Dock = DockSides.Right;

            var ed = AcadApp.DocumentManager.MdiActiveDocument?.Editor;
            ed?.WriteMessage("\n[CADX] Copilot panel opened.\n");
        }

        [CommandMethod("CADXHIDE", CommandFlags.Modal)]
        public void HidePanel()
        {
            if (_paletteSet != null)
            {
                _paletteSet.Visible = false;
                var ed = AcadApp.DocumentManager.MdiActiveDocument?.Editor;
                ed?.WriteMessage("\n[CADX] Copilot panel hidden.\n");
            }
        }
    }
}
