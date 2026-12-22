using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle("NearMate 安装器")]
[assembly: AssemblyProduct("NearMate")]
[assembly: AssemblyCompany("NearMate")]

namespace NearMateInstaller
{
    // 按 Windows SDK 的 IAttachmentExecute 方法顺序声明。保留系统的来源标记、扫描和运行确认。
    [ComImport, Guid("73DB1241-1E85-4581-8E4F-A81E1D0F8C57"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAttachmentExecute
    {
        void SetClientTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
        void SetClientGuid(ref Guid guid);
        void SetLocalPath([MarshalAs(UnmanagedType.LPWStr)] string path);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string fileName);
        void SetSource([MarshalAs(UnmanagedType.LPWStr)] string source);
        void SetReferrer([MarshalAs(UnmanagedType.LPWStr)] string referrer);
        void CheckPolicy();
        void Prompt(IntPtr window, uint prompt, out uint action);
        void Save();
    }

    sealed class Installer : Form
    {
        private static readonly Color Green = Color.FromArgb(33, 96, 77);
        private static readonly Color Muted = Color.FromArgb(88, 106, 99);
        private readonly Release release;
        private readonly string cacheRoot;
        private readonly RadioButton universal, cuda;
        private readonly CheckBox full;
        private readonly Label phase, amount, message, disk;
        private readonly ProgressBar progress;
        private readonly Button primary, local, defer;
        private readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 1000 };
        private int remaining;
        private CancellationTokenSource cancellation;
        private long total;
        private bool closing;

        internal Installer(Release manifest, string cacheRoot)
        {
            release = manifest;
            this.cacheRoot = cacheRoot;
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96F, 96F);
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = new Font("Microsoft YaHei UI", 10F);
            StartPosition = FormStartPosition.CenterScreen;
            Text = "NearMate 安装器";
            ClientSize = new Size(564, 476);
            MaximizeBox = false;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            BackColor = Color.FromArgb(247, 248, 242);
            ForeColor = Color.FromArgb(25, 44, 42);
            Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
            Controls.Add(new PictureBox { Location = new Point(29, 29), Size = new Size(58, 58),
                SizeMode = PictureBoxSizeMode.Zoom, Image = Icon.ToBitmap() });
            AddLabel(this, "安装 NearMate", 101, 22, 285, 40, 18F, true);
            AddLabel(this, "Windows x64", 102, 63, 265, 24, 10F, false).ForeColor = Muted;
            var version = AddLabel(this, "v" + release.version, 410, 38, 123, 28, 11F, true);
            version.TextAlign = ContentAlignment.MiddleRight;
            version.ForeColor = Green;
            universal = Choice("通用版  Universal", 30, 220);
            cuda = Choice("NVIDIA 加速版  CUDA", 257, 274);
            var box = new Panel { Location = new Point(29, 150), Size = new Size(506, 142), BackColor = Color.White };
            Controls.Add(box);
            phase = AddLabel(box, "", 17, 11, 276, 30, 10.5F, true);
            amount = AddLabel(box, "", 283, 11, 205, 30, 10F, false);
            amount.TextAlign = ContentAlignment.MiddleRight;
            amount.ForeColor = Muted;
            progress = new ProgressBar { Location = new Point(20, 52), Size = new Size(466, 9),
                Maximum = 1000, AccessibleName = "文件进度" };
            box.Controls.Add(progress);
            message = AddLabel(box, "", 17, 70, 471, 59, 10F, false);
            message.ForeColor = Muted;
            full = new CheckBox { Location = new Point(31, 302), Size = new Size(500, 27),
                                  Cursor = Cursors.Hand };
            Controls.Add(full);
            disk = AddLabel(this, "", 28, 333, 510, 25, 9.5F, false);
            disk.ForeColor = Muted;
            AddLabel(this, "校验后打开安装向导。首次使用时按需下载语音合成模型。",
                     28, 360, 510, 25, 9.5F, false).ForeColor = Muted;
            local = ActionButton("本地文件…", 29, 142, false);
            defer = ActionButton("暂不下载", 218, 126, false);
            primary = ActionButton("下载并安装", 357, 178, true);
            defer.Click += (sender, e) => StopCountdown();
            timer.Tick += (sender, e) => {
                if (--remaining <= 0) StartTransfer(null);
                else phase.Text = remaining + " 秒后开始下载";
            };
            AcceptButton = primary;
            local.Click += (sender, e) => {
                StopCountdown();
                using (var dialog = new FolderBrowserDialog { ShowNewFolderButton = false,
                    Description = "选择含 setup.exe 与全套分卷的文件夹可离线安装。只有 runtime.exe 时，将从魔搭补齐模型（最多 " +
                                  SizeLabel(release.models.Sum(f => f.bytes)) + "）。" })
                {
                    if (dialog.ShowDialog(this) == DialogResult.OK) StartTransfer(dialog.SelectedPath);
                }
            };
            primary.Click += (sender, e) => {
                if (cancellation == null) StartTransfer(null);
                else { primary.Enabled = false; phase.Text = "正在暂停…"; cancellation.Cancel(); }
            };
            universal.CheckedChanged += (sender, e) => { if (universal.Checked) ResetSelection(); };
            cuda.CheckedChanged += (sender, e) => { if (cuda.Checked) ResetSelection(); };
            full.CheckedChanged += (sender, e) => ResetSelection();
            universal.Checked = true;
            ResumeLayout(false);
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            remaining = 5;
            defer.Visible = true;
            phase.Text = "5 秒后开始下载";
            timer.Start();
        }

        private void StopCountdown()
        {
            timer.Stop();
            defer.Visible = false;
            phase.Text = "准备下载";
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) timer.Dispose();
            base.Dispose(disposing);
        }

        private static Label AddLabel(Control parent, string text, int x, int y, int width, int height,
                                      float size, bool bold)
        {
            var label = new Label { Text = text, Location = new Point(x, y), Size = new Size(width, height),
                Font = new Font("Microsoft YaHei UI", size, bold ? FontStyle.Bold : FontStyle.Regular),
                TextAlign = ContentAlignment.MiddleLeft, UseMnemonic = false, AutoEllipsis = true };
            parent.Controls.Add(label);
            return label;
        }

        private RadioButton Choice(string text, int x, int width)
        {
            var button = new RadioButton { Text = text, Location = new Point(x, 99), Size = new Size(width, 40),
                FlatStyle = FlatStyle.Standard, Cursor = Cursors.Hand };
            Controls.Add(button);
            return button;
        }

        private Button ActionButton(string text, int x, int width, bool accent)
        {
            var button = new Button { Text = text, Location = new Point(x, 405), Size = new Size(width, 43),
                FlatStyle = FlatStyle.Flat, BackColor = accent ? Green : Color.White,
                ForeColor = accent ? Color.White : Green, Cursor = Cursors.Hand };
            button.FlatAppearance.BorderColor = accent ? Green : Color.FromArgb(211, 222, 216);
            Controls.Add(button);
            return button;
        }

        private static string SizeLabel(long count) { return (count / 1e9).ToString("F2") + " GB"; }
        private string Profile { get { return cuda.Checked ? "cuda" : "universal"; } }

        private void ResetSelection()
        {
            StopCountdown();
            total = release.Files(Profile, !full.Checked).Sum(f => f.bytes);
            full.Text = "使用 GitHub 完整包（" + SizeLabel(release.Files(Profile).Sum(f => f.bytes)) + "）";
            amount.Text = "最多 " + SizeLabel(total);
            progress.Value = 0;
            message.ForeColor = Muted;
            message.Text = (cuda.Checked ? "适合配备兼容 NVIDIA 显卡的电脑。" : "适合大多数电脑，支持 DirectML、Vulkan 与 CPU。") +
                (full.Checked ? "只从 GitHub 下载完整安装包。" : "从 GitHub 下载 " + SizeLabel(release.components[Profile].bytes) +
                " 程序，从魔搭下载 " + SizeLabel(release.models.Sum(f => f.bytes)) + " 语音模型。");
            disk.Text = (full.Checked ? "按 SHA-256 逐一校验文件。" : "复用已安装且通过 SHA-256 校验的模型。") +
                "建议预留 " + (cuda.Checked ? "15" : "10") + " GB 空间。";
            primary.Text = "下载并安装";
        }

        internal static void SaveAttachment(string path, Uri address)
        {
            var type = Type.GetTypeFromCLSID(new Guid("4125DD96-E03A-4103-8F70-E0597D803B9C"), true);
            var attachment = (IAttachmentExecute)Activator.CreateInstance(type);
            try
            {
                attachment.SetLocalPath(path);
                attachment.SetSource(address.AbsoluteUri);
                attachment.Save();
            }
            finally { Marshal.FinalReleaseComObject(attachment); }
        }

        private async void StartTransfer(string folder)
        {
            if (cancellation != null) return;
            StopCountdown();
            if (folder != null)
                full.Checked = release.Files(Profile).All(f => File.Exists(Path.Combine(folder, f.name))) ||
                               !File.Exists(Path.Combine(folder, release.components[Profile].name));
            bool online = !full.Checked;
            cancellation = new CancellationTokenSource();
            var token = cancellation.Token;
            string profile = Profile;
            string cache = Path.Combine(cacheRoot, "NearMateInstaller", release.version, online ? "online" : profile);
            Uri source = new Uri("https://github.com/RoversCode/NearMate/releases/download/v" + release.version + "/");
            local.Enabled = universal.Enabled = cuda.Enabled = full.Enabled = false;
            primary.Text = "暂停";
            message.ForeColor = Muted;
            message.Text = "暂停或关闭后可继续。只会打开通过校验的安装程序。";
            var watch = Stopwatch.StartNew();
            string last = null;
            var transfer = new Transfer(release, profile, cache, source, token, (status, done) => {
                if (status == last && watch.ElapsedMilliseconds < 100) return;
                last = status;
                watch.Restart();
                BeginInvoke((Action)(() => {
                    if (token.IsCancellationRequested || cancellation == null) return;
                    phase.Text = status;
                    amount.Text = SizeLabel(done) + " / " + SizeLabel(total);
                    progress.Value = (int)Math.Min(1000, done * 1000 / total);
                }));
            }, online, Path.Combine(cacheRoot, @"Programs\NearMate\resources\runtime\backend\ckpt"));
            bool launched = false;
            try
            {
                string exe = await Task.Run(() => transfer.Prepare(folder), token);
                token.ThrowIfCancellationRequested();
                progress.Value = 1000;
                phase.Text = "正在进行系统检查";
                primary.Enabled = false;
                SaveAttachment(exe, new Uri(source, Path.GetFileName(exe)));
                // Windows 附件服务可能删除或改变被扫描文件。重新核验后持有只读句柄直至交接完毕。
                using (await Task.Run(() => transfer.OpenVerifiedSetup(), token))
                {
                    token.ThrowIfCancellationRequested();
                    Process.Start(new ProcessStartInfo(exe) { WorkingDirectory = cache, UseShellExecute = true });
                }
                launched = true;
            }
            catch (Exception error)
            {
                bool paused = token.IsCancellationRequested;
                phase.Text = paused ? "已暂停" : "准备未完成";
                primary.Text = paused ? "继续下载" : "重试";
                message.ForeColor = paused ? Muted : Color.Firebrick;
                message.Text = paused ? "进度已保留。继续时会先检查已有文件。" :
                    error is WebException ? "连接失败，请检查网络后重试。已有进度已保留。" :
                    error is COMException ? "Windows 无法完成附件检查。请检查系统的下载与安全设置。" : error.Message;
            }
            finally
            {
                cancellation.Dispose();
                cancellation = null;
                primary.Enabled = local.Enabled = universal.Enabled = cuda.Enabled = full.Enabled = true;
                if (closing || launched) Close();
            }
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (cancellation != null && e.CloseReason == CloseReason.UserClosing)
            {
                closing = true;
                cancellation.Cancel();
                e.Cancel = true;
            }
            base.OnFormClosing(e);
        }

        [STAThread]
        static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("manifest.json"))
            using (var reader = new StreamReader(stream))
                Application.Run(new Installer(new JavaScriptSerializer().Deserialize<Release>(reader.ReadToEnd()),
                                               Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)));
        }
    }
}
