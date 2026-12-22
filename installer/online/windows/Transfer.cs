using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using Microsoft.Win32.SafeHandles;

namespace NearMateInstaller
{
    public sealed class Asset
    {
        public string name { get; set; }
        public long bytes { get; set; }
        public string sha256 { get; set; }
        public string url { get; set; }
        public string target { get; set; }
    }

    public sealed class Release
    {
        public string version { get; set; }
        public Asset[] universal { get; set; }
        public Asset[] cuda { get; set; }
        public Dictionary<string, Asset> components { get; set; }
        public Asset[] models { get; set; }

        public Asset[] Files(string profile, bool online = false)
        {
            if (online) return new[] { components[profile] }.Concat(models).ToArray();
            if (profile == "universal") return universal;
            if (profile == "cuda") return cuda;
            throw new ArgumentException("安装配置无效。");
        }
    }

    sealed class Transfer
    {
        private readonly Asset[] files;
        private readonly IEnumerable<Asset> allowedFiles;
        private readonly string cache, setup, installedModels;
        private readonly Uri baseUrl;
        private readonly CancellationToken stop;
        private readonly Action<string, long> report;
        private readonly byte[] buffer = new byte[256 * 1024];

        internal Transfer(Release release, string profile, string cachePath, Uri source,
                          CancellationToken cancellation, Action<string, long> update,
                          bool online = false, string previousModels = null)
        {
            files = release.Files(profile, online);
            // 两种 Windows 配置共用相同的魔搭文件。切换时只需补齐另一份运行程序。
            allowedFiles = online ? release.components.Values.Concat(release.models) : files;
            setup = files.Single(file => file.name.EndsWith(".exe", StringComparison.Ordinal)).name;
            cache = Path.GetFullPath(cachePath);
            installedModels = previousModels;
            baseUrl = source;
            stop = cancellation;
            report = update;
        }

        // 只在私有缓存中写普通文件。拒绝目录联接、硬链接和意外文件，避免在混入 DLL 的目录启动安装程序。
        [StructLayout(LayoutKind.Sequential)]
        struct FileInfoNative
        {
            public uint attributes;
            public System.Runtime.InteropServices.ComTypes.FILETIME creation, access, write;
            public uint serial, sizeHigh, sizeLow, links, indexHigh, indexLow;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInfoNative info);

        private static void CheckPath(string path)
        {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new InvalidDataException("安装缓存中不能包含链接。");
        }

        private static FileStream OpenCache(string path)
        {
            if (File.Exists(path)) CheckPath(path);
            var stream = new FileStream(path, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
            FileInfoNative info;
            if (GetFileInformationByHandle(stream.SafeFileHandle, out info) && info.links == 1)
                return stream;
            stream.Dispose();
            throw new InvalidDataException("安装缓存文件不是独立文件。");
        }

        private void CheckFolder()
        {
            var allowed = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "transfer.lock" };
            foreach (var file in allowedFiles)
            {
                allowed.Add(file.name);
                allowed.Add(file.name + ".partial");
            }
            foreach (string path in Directory.EnumerateFileSystemEntries(cache))
            {
                CheckPath(path);
                if (!allowed.Contains(Path.GetFileName(path)) || !File.Exists(path))
                    throw new InvalidDataException("安装缓存含有其他文件。请检查缓存文件夹后重试。");
            }
        }

        private bool Matches(Stream file, Asset expected)
        {
            if (file.Length != expected.bytes) return false;
            file.Position = 0;
            using (var sha = SHA256.Create())
            {
                int count;
                while ((count = file.Read(buffer, 0, buffer.Length)) > 0)
                {
                    stop.ThrowIfCancellationRequested();
                    sha.TransformBlock(buffer, 0, count, buffer, 0);
                }
                sha.TransformFinalBlock(buffer, 0, 0);
                string actual = BitConverter.ToString(sha.Hash).Replace("-", "").ToLowerInvariant();
                return actual == expected.sha256;
            }
        }

        private void Copy(Stream input, FileStream output, Asset asset, long prior, string phase)
        {
            int count;
            while ((count = input.Read(buffer, 0, buffer.Length)) > 0)
            {
                stop.ThrowIfCancellationRequested();
                if (count > asset.bytes - output.Position)
                    throw new InvalidDataException("下载文件超过预期大小。");
                output.Write(buffer, 0, count);
                report(phase, prior + output.Position);
            }
            stop.ThrowIfCancellationRequested();
            if (output.Position != asset.bytes) throw new EndOfStreamException("下载未完成。");
        }

        private void Fetch(Asset asset, FileStream output, long prior, string phase)
        {
            Uri url = asset.url == null ? new Uri(baseUrl, asset.name) : new Uri(asset.url);
            if (asset.url != null && (url.Scheme != "https" || url.Host != "www.modelscope.cn"))
                throw new InvalidDataException("模型地址无效。");
            long offset = output.Length;
            for (int hop = 0; hop < 6; hop++)
            {
                stop.ThrowIfCancellationRequested();
                var request = (HttpWebRequest)WebRequest.Create(url);
                request.UserAgent = "NearMate-Installer";
                request.Headers[HttpRequestHeader.AcceptEncoding] = "identity";
                request.AllowAutoRedirect = false;
                request.Timeout = request.ReadWriteTimeout = 45000;
                if (offset > 0) request.AddRange(offset);
                using (stop.Register(request.Abort))
                using (var response = (HttpWebResponse)request.GetResponse())
                {
                    int status = (int)response.StatusCode;
                    if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308)
                    {
                        var next = new Uri(url, response.Headers[HttpResponseHeader.Location]);
                        bool validHost = asset.url == null
                            ? next.Host == "github.com" || next.Host.EndsWith(".githubusercontent.com", StringComparison.OrdinalIgnoreCase)
                            : next.Host.EndsWith(".modelscope.cn", StringComparison.OrdinalIgnoreCase);
                        if (next.Scheme != "https" || !validHost)
                            throw new InvalidDataException("下载地址跳转异常，请从官方发布页重试。");
                        url = next;
                        continue;
                    }
                    if (status == 200)
                    {
                        // 节点忽略 Range 时不能把完整文件接在原有断点之后。
                        offset = 0;
                    }
                    else if (status == 206)
                    {
                        string range = "bytes " + offset + "-" + (asset.bytes - 1) + "/" + asset.bytes;
                        if (response.Headers[HttpResponseHeader.ContentRange] != range)
                            throw new InvalidDataException("服务器返回的续传位置不正确，已保留上次进度。");
                    }
                    else throw new InvalidDataException("下载服务器响应异常。");
                    if (response.ContentLength >= 0 && response.ContentLength != asset.bytes - offset)
                        throw new InvalidDataException("分卷大小与当前版本不符，请检查下载来源。");
                    output.SetLength(offset);
                    output.Position = offset;
                    using (var input = response.GetResponseStream()) Copy(input, output, asset, prior, phase);
                    return;
                }
            }
            throw new InvalidDataException("下载地址跳转过多。");
        }

        private void Download(Asset asset, FileStream output, long prior, string phase)
        {
            for (int attempt = 0; ; attempt++)
            {
                stop.ThrowIfCancellationRequested();
                try
                {
                    Fetch(asset, output, prior, phase);
                    return;
                }
                catch (WebException error)
                {
                    using (var response = error.Response as HttpWebResponse)
                    {
                        int code = response == null ? 0 : (int)response.StatusCode;
                        if (code == 404 && asset.url != null)
                            throw new InvalidDataException("魔搭模型暂时不可用，可切换到完整包。");
                        if (code == 404)
                            throw new InvalidDataException("此版本暂未公开或附件不存在。已有分卷时可选择本地文件夹。");
                        if (code > 0 && code < 500 && code != 408 && code != 429)
                            throw new InvalidDataException("下载失败（HTTP " + code + "），请稍后重试。");
                    }
                    if (attempt == 2) throw;
                }
                catch (IOException)
                {
                    if (attempt == 2) throw;
                }
                stop.ThrowIfCancellationRequested();
                output.Flush();
                if (output.Length == asset.bytes) return;
                report("连接中断，正在重试（" + (attempt + 1) + "/2）", prior + output.Length);
                stop.WaitHandle.WaitOne(500 << attempt);
            }
        }

        private FileStream ReusableModel(Asset asset)
        {
            if (installedModels == null || asset.target == null) return null;
            string root = Path.GetFullPath(installedModels).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            string path = Path.GetFullPath(Path.Combine(root, asset.target));
            if (!path.StartsWith(root, StringComparison.OrdinalIgnoreCase) || !File.Exists(path)) return null;
            FileStream input = null;
            try
            {
                CheckPath(path);
                for (var folder = new DirectoryInfo(Path.GetDirectoryName(path)); folder != null; folder = folder.Parent)
                    CheckPath(folder.FullName);
                input = File.OpenRead(path);
                if (!Matches(input, asset)) return null;
                input.Position = 0;
                var verified = input;
                input = null;
                return verified;
            }
            catch (IOException) { return null; }
            catch (UnauthorizedAccessException) { return null; }
            catch (InvalidDataException) { return null; }
            finally { if (input != null) input.Dispose(); }
        }

        private void PrepareFile(Asset asset, string local, long prior, string count)
        {
            string path = Path.Combine(cache, asset.name);
            string partial = path + ".partial";
            report("检查缓存 · " + count, prior);
            if (File.Exists(path))
            {
                using (var existing = OpenCache(path))
                    if (Matches(existing, asset)) return;
                File.Delete(path);
            }
            using (var output = OpenCache(partial))
            {
                if (!Matches(output, asset))
                {
                    if (output.Length >= asset.bytes) output.SetLength(0);
                    if (local == null || asset.url != null)
                    {
                        // 旧发行会在安装阶段被清理。复用时复制已核对的内容，不链接到旧目录。
                        using (var input = ReusableModel(asset))
                        {
                            if (input == null) Download(asset, output, prior, "正在下载 · " + count);
                            else
                            {
                                output.SetLength(0);
                                output.Position = 0;
                                Copy(input, output, asset, prior, "正在复制 · " + count);
                                report("复用本机模型 · " + count, prior + asset.bytes);
                            }
                        }
                    }
                    else
                    {
                        string source = Path.Combine(local, asset.name);
                        if (!File.Exists(source) || new FileInfo(source).Length != asset.bytes)
                            throw new InvalidDataException("文件缺失或大小不符，需包含 " + asset.name);
                        using (var input = File.OpenRead(source))
                        {
                            if (!Matches(input, asset))
                                throw new InvalidDataException("本地文件与此版本不符，已保留下载进度。");
                            input.Position = 0;
                            output.SetLength(0);
                            output.Position = 0;
                            Copy(input, output, asset, prior, "读取本地文件 · " + count);
                        }
                    }
                    report("正在校验 · " + count, prior + asset.bytes);
                    if (!Matches(output, asset))
                    {
                        output.SetLength(0);
                        throw new InvalidDataException(count + " 校验失败。请重试或重新获取该文件。");
                    }
                }
                output.Flush(true);
            }
            stop.ThrowIfCancellationRequested();
            File.Move(partial, path);
        }

        internal FileStream OpenVerifiedSetup()
        {
            CheckFolder();
            var input = File.OpenRead(Path.Combine(cache, setup));
            try
            {
                if (!Matches(input, files.Single(f => f.name == setup)))
                    throw new InvalidDataException("安装程序在系统检查后与发行文件不一致。");
                return input;
            }
            catch
            {
                input.Dispose();
                throw;
            }
        }

        internal string Prepare(string local)
        {
            Directory.CreateDirectory(cache);
            for (var folder = new DirectoryInfo(cache); folder != null; folder = folder.Parent)
                CheckPath(folder.FullName);
            using (OpenCache(Path.Combine(cache, "transfer.lock")))
            {
                CheckFolder();
                long needed = files.Sum(f => f.bytes);
                foreach (var file in files)
                {
                    string path = Path.Combine(cache, file.name);
                    if (!File.Exists(path)) path += ".partial";
                    if (File.Exists(path)) needed -= Math.Min(file.bytes, new FileInfo(path).Length);
                }
                if (new DriveInfo(Path.GetPathRoot(cache)).AvailableFreeSpace < needed)
                    throw new IOException("磁盘空间不足，请清理下载缓存所在磁盘后重试。");
                long prior = 0;
                for (int i = 0; i < files.Length; i++)
                {
                    stop.ThrowIfCancellationRequested();
                    string label = files[i].url == null
                        ? "GitHub " + (i + 1) + "/" + files.Count(f => f.url == null)
                        : "魔搭模型 " + i + "/" + (files.Length - 1);
                    if (local != null && files[i].url == null) label = files[i].name;
                    PrepareFile(files[i], local, prior, label);
                    prior += files[i].bytes;
                }
                stop.ThrowIfCancellationRequested();
                CheckFolder();
                return Path.Combine(cache, setup);
            }
        }
    }
}
