// Compile beside installer.cs with /main:VerifyInstaller; never bundled.
using System;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Windows.Forms;
internal static class VerifyInstaller {
    [STAThread]
    static int Main() {
        Application.EnableVisualStyles();
        using (var form = new InstallWindow()) {
            form.Show(); Application.DoEvents();
            if (form.Controls.OfType<Button>().Any(b => b.Text == "설치 기록")) throw new Exception("Removed log button must not be present");
            var checkbox = form.Controls.OfType<CheckBox>().Single();
            if (!checkbox.Checked || !checkbox.Visible) throw new Exception("Missing default desktop choice");
            checkbox.Checked = false;
            if (checkbox.Checked) throw new Exception("Cannot opt out");
            using (var bitmap = new Bitmap(form.Width, form.Height)) {
                form.DrawToBitmap(bitmap, new Rectangle(0, 0, form.Width, form.Height));
                bitmap.Save("installer-preview.png");
            }
            form.Controls.OfType<Button>().Single(b => b.Text == "취소").PerformClick();
            if (form.Result != 1 || form.Visible) throw new Exception("Cancel must not install");
        }
        // A hung child must return control without terminating it or reporting success.
        using (var child = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("cmd.exe", "/c ping -n 4 127.0.0.1 > nul") { UseShellExecute = false, CreateNoWindow = true })) {
            bool timedOut = false;
            try { InstallJob.WaitForCompletion(child, 10); }
            catch (TimeoutException) { timedOut = true; }
            if (!timedOut || child.HasExited) throw new Exception("Timeout must preserve a running child");
            child.WaitForExit();
        }
        using (var child = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("cmd.exe", "/c exit /b 7") { UseShellExecute = false, CreateNoWindow = true })) {
            if (InstallJob.WaitForCompletion(child, 10000) != 7) throw new Exception("Lost child exit code");
        }
        VerifyOnlinePayload();
        Console.WriteLine("Installer choice and cancellation verification passed.");
        return 0;
    }

    private static void VerifyOnlinePayload() {
        byte[] payload = { 1, 2, 3 };
        string digest;
        using (var sha = SHA256.Create()) digest = BitConverter.ToString(sha.ComputeHash(payload)).Replace("-", "");
        var repo = new Uri("https://github.com/example/bakuri/");
        var folder = Path.Combine(Path.GetTempPath(), "BakuriDownloadVerify-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        var target = Path.Combine(folder, "Setup.exe");
        try {
            int calls = 0;
            Action<Uri, string, long> fetch = (url, path, limit) => {
                if (calls++ % 2 == 0) {
                    if (url != new Uri(repo, "releases/latest/download/bakuri-installer.txt")) throw new Exception("Unexpected manifest URL");
                    File.WriteAllLines(path, new[] { "1.0.12", "3", digest });
                } else {
                    if (url != new Uri(repo, "releases/download/v1.0.12/BakuriSetup.exe") || limit != 3) throw new Exception("Installer version or limit not pinned");
                    File.WriteAllBytes(path, payload);
                }
            };
            InstallerDownload.Fetch(repo, target, fetch, _ => {});
            if (calls != 2 || !File.ReadAllBytes(target).SequenceEqual(payload)) throw new Exception("Verified payload missing");
            payload[0] = 9;
            try {
                InstallerDownload.Fetch(repo, target, fetch, _ => {});
                throw new Exception("Corrupt installer payload passed verification");
            } catch (IOException) {}
        } finally {
            Directory.Delete(folder, true);
        }
    }
}
