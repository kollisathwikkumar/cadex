// CADX AI Agent — AutoCAD 2026 Plugin
// Creates a dockable sidebar palette with embedded WebView2 (Chromium) browser
// pointing to the CADX FastAPI panel at http://127.0.0.1:8001/panel
//
// Commands:
//   CADXPANEL  — Open/show the AI Agent sidebar
//   CADXHIDE   — Hide the sidebar

using System;
using System.IO;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Autodesk.AutoCAD.Runtime;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Windows;
using AcadApp = Autodesk.AutoCAD.ApplicationServices.Application;

[assembly: CommandClass(typeof(Cadx.Plugin.Commands))]
[assembly: ExtensionApplication(typeof(Cadx.Plugin.CadxApp))]

namespace Cadx.Plugin
{
    // ─── Wrapper hosting WebView2 inside AutoCAD PaletteSet ───
    // Overrides BackColor to block AutoCAD's transparent color assignment
    public class BrowserHost : UserControl
    {
        private readonly WebView2 _webView;
        private readonly string _url;
        private static readonly System.Drawing.Color _dark =
            System.Drawing.Color.FromArgb(255, 30, 30, 30);

        public BrowserHost(string url)
        {
            _url = url;
            BackColor = _dark;
            Dock = DockStyle.Fill;

            _webView = new WebView2
            {
                Dock = DockStyle.Fill,
                DefaultBackgroundColor = _dark
            };

            Controls.Add(_webView);
            InitAsync();
        }

        private async void InitAsync()
        {
            try
            {
                // WebView2 needs a writable folder for cache/profile data.
                // Default location is next to the .exe which is AutoCAD's
                // Program Files dir — not writable. Use %APPDATA% instead.
                var userDataFolder = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                    "CADX", "WebView2");
                var env = await CoreWebView2Environment.CreateAsync(
                    null, userDataFolder, null);
                await _webView.EnsureCoreWebView2Async(env);
                _webView.CoreWebView2.Navigate(_url);
            }
            catch (System.Exception ex)
            {
                // If WebView2 runtime is missing, show fallback message
                var lbl = new Label
                {
                    Text = "WebView2 runtime not found.\n\n" + ex.Message +
                           "\n\nDownload from:\nmicrosoft.com/edge/webview2",
                    ForeColor = System.Drawing.Color.White,
                    BackColor = _dark,
                    Dock = DockStyle.Fill,
                    TextAlign = System.Drawing.ContentAlignment.MiddleCenter,
                    Font = new System.Drawing.Font("Segoe UI", 10)
                };
                Controls.Clear();
                Controls.Add(lbl);
            }
        }

        // Block transparent BackColor from AutoCAD's ResyncToTheme
        public override System.Drawing.Color BackColor
        {
            get => base.BackColor;
            set => base.BackColor = (value.A < 255) ? _dark : value;
        }
    }

    // ─── Application lifecycle ───
    public class CadxApp : IExtensionApplication
    {
        public void Initialize()
        {
            var doc = AcadApp.DocumentManager.MdiActiveDocument;
            if (doc != null)
            {
                doc.Editor.WriteMessage(
                    "\n╔══════════════════════════════════════╗" +
                    "\n║   CADX Copilot v3.0 loaded           ║" +
                    "\n║   Type CADXPANEL to open sidebar      ║" +
                    "\n╚══════════════════════════════════════╝\n");
            }
        }

        public void Terminate() { }
    }

    // ─── Commands ───
    public class Commands
    {
        private static PaletteSet _paletteSet;
        private const string PANEL_URL = "http://127.0.0.1:8001/panel";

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

                var host = new BrowserHost(PANEL_URL);
                _paletteSet.Add("CADX", host);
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
