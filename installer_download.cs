using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.RegularExpressions;

internal sealed class OnlineInstallException : IOException {
    internal OnlineInstallException(Exception cause)
        : base("온라인 설치 파일을 받지 못했습니다. 인터넷 연결을 확인하거나 오프라인 설치 파일을 사용해 주세요.", cause) {}
}

internal static class InstallerDownload {
    private const string Manifest = "bakuri-installer.txt";
    private const string OfflineInstaller = "BakuriSetup.exe";
    private const long MaxInstallerBytes = 512L * 1024 * 1024;

    internal static void Prepare(string target, Action<string> progress) {
        using (var file = Assembly.GetExecutingAssembly().GetManifestResourceStream("Bakuri.Repository"))
        using (var reader = new StreamReader(file)) {
            var repository = new Uri(reader.ReadToEnd().Trim().TrimEnd('/') + "/");
            progress("최신 설치 파일 정보를 확인하고 있습니다.");
            try {
                Fetch(repository, target, Download, progress);
            } catch (Exception error) {
                if (!(error is IOException) && !(error is WebException))
                    throw;
                throw new OnlineInstallException(error);
            }
        }
    }

    internal static void Fetch(Uri repository, string target, Action<Uri, string, long> download, Action<string> progress) {
        var manifest = Path.Combine(Path.GetDirectoryName(target), Manifest);
        download(new Uri(repository, "releases/latest/download/" + Manifest), manifest, 1024);
        var lines = File.ReadAllLines(manifest);
        long size;
        if (lines.Length != 3
            || !Regex.IsMatch(lines[0], @"\A[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?\z")
            || !long.TryParse(lines[1], NumberStyles.None, CultureInfo.InvariantCulture, out size)
            || size <= 0 || size > MaxInstallerBytes
            || !Regex.IsMatch(lines[2], @"\A[0-9a-fA-F]{64}\z"))
            throw new IOException("Invalid installation manifest");

        progress("바꾸리 " + lines[0] + " 설치 파일을 다운로드하고 있습니다.");
        download(new Uri(repository, "releases/download/v" + lines[0] + "/" + OfflineInstaller), target, size);
        using (var stream = File.OpenRead(target))
        using (var sha = SHA256.Create()) {
            if (stream.Length != size
                || !string.Equals(BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", ""), lines[2], StringComparison.OrdinalIgnoreCase))
                throw new IOException("Installation file failed its integrity check");
        }
    }

    private static void Download(Uri uri, string path, long limit) {
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        var elapsed = Stopwatch.StartNew();
        for (int redirects = 0; redirects < 6; redirects++) {
            if (uri.Scheme != Uri.UriSchemeHttps || uri.Port != 443 || uri.UserInfo.Length != 0
                || !(uri.Host == "github.com" || uri.Host.EndsWith(".githubusercontent.com", StringComparison.Ordinal)))
                throw new IOException("Unexpected installation download address");
            var request = (HttpWebRequest)WebRequest.Create(uri);
            request.UserAgent = "Bakuri-Online-Installer";
            request.AllowAutoRedirect = false;
            request.Timeout = 25000;
            request.ReadWriteTimeout = 25000;
            using (var response = (HttpWebResponse)request.GetResponse()) {
                int status = (int)response.StatusCode;
                if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308) {
                    Uri next;
                    if (!Uri.TryCreate(uri, response.Headers[HttpResponseHeader.Location], out next))
                        throw new IOException("Missing download redirect");
                    uri = next;
                    continue;
                }
                if (status != 200 || response.ContentLength > limit)
                    throw new IOException("Unexpected installation download response");
                using (var input = response.GetResponseStream())
                using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write)) {
                    byte[] buffer = new byte[128 * 1024];
                    int count;
                    while ((count = input.Read(buffer, 0, buffer.Length)) != 0) {
                        if (output.Length + count > limit || elapsed.Elapsed > TimeSpan.FromMinutes(8))
                            throw new IOException("Installation download exceeded its limit");
                        output.Write(buffer, 0, count);
                    }
                }
                return;
            }
        }
        throw new IOException("Too many installation download redirects");
    }
}
