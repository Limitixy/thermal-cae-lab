using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

// AutoSim boot installer.
//
// The payload (staged AutoSim folder + install scripts) is embedded as the
// "payload.zip" resource.  At run time it is extracted to a temp folder,
// install.ps1 performs the per-user installation, and the temp folder is
// removed again.  The EXE is linked against asinvoker.manifest so a file
// named *Setup*.exe never trips Windows' UAC "installer detection".
internal static class Program
{
    private static int exitCode;
    private static string errorText;
    private static Form window;
    private static volatile bool finished;

    [STAThread]
    private static int Main(string[] args)
    {
        string temp = Path.Combine(Path.GetTempPath(),
            "AutoSim-install-" + Guid.NewGuid().ToString("N"));
        try
        {
            Directory.CreateDirectory(temp);
            string zip = Path.Combine(temp, "payload.zip");
            using (Stream source = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            {
                if (source == null) throw new InvalidOperationException("installer payload is missing");
                using (FileStream target = File.Create(zip)) source.CopyTo(target);
            }

            string stage = Path.Combine(temp, "stage");
            ZipFile.ExtractToDirectory(zip, stage);
            string script = Path.Combine(stage, "install.ps1");
            if (!File.Exists(script)) throw new FileNotFoundException("install.ps1 is missing from the payload", script);

            window = new Form();
            window.Text = "AutoSim 安装程序";
            window.FormBorderStyle = FormBorderStyle.FixedDialog;
            window.StartPosition = FormStartPosition.CenterScreen;
            window.MaximizeBox = false;
            window.MinimizeBox = false;
            window.ControlBox = false;
            window.ClientSize = new Size(420, 110);
            Label label = new Label();
            label.Text = "正在安装 AutoSim，请稍候…";
            label.SetBounds(18, 20, 384, 24);
            ProgressBar bar = new ProgressBar();
            bar.Style = ProgressBarStyle.Marquee;
            bar.MarqueeAnimationSpeed = 30;
            bar.SetBounds(18, 56, 384, 18);
            window.Controls.Add(label);
            window.Controls.Add(bar);
            window.FormClosing += delegate(object sender, FormClosingEventArgs e) { e.Cancel = !finished; };

            Thread worker = new Thread(delegate()
            {
                try
                {
                    ProcessStartInfo psi = new ProcessStartInfo("powershell.exe",
                        "-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\"");
                    psi.WorkingDirectory = stage;
                    psi.UseShellExecute = false;
                    psi.CreateNoWindow = true;
                    psi.RedirectStandardOutput = true;
                    psi.RedirectStandardError = true;
                    Process p = Process.Start(psi);
                    string output = p.StandardOutput.ReadToEnd();
                    string errors = p.StandardError.ReadToEnd();
                    p.WaitForExit();
                    exitCode = p.ExitCode;
                    try
                    {
                        File.WriteAllText(Path.Combine(Path.GetTempPath(), "AutoSim-install.log"),
                            output + Environment.NewLine + errors);
                    }
                    catch { }
                    if (exitCode != 0)
                    {
                        errorText = "安装失败（退出码 " + exitCode + "）。日志：%TEMP%\\AutoSim-install.log";
                    }
                }
                catch (Exception ex)
                {
                    errorText = ex.Message;
                }
                finally
                {
                    finished = true;
                    CloseWindow();
                }
            });
            worker.IsBackground = true;
            worker.Start();
            Application.Run(window);
        }
        catch (Exception ex)
        {
            errorText = ex.Message;
            exitCode = 1;
        }
        finally
        {
            try { Directory.Delete(temp, true); } catch { }
        }
        if (errorText != null)
        {
            MessageBox.Show(errorText, "AutoSim 安装程序", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        return exitCode;
    }

    private static void CloseWindow()
    {
        Form form = window;
        if (form == null) return;
        try { form.BeginInvoke(new MethodInvoker(delegate() { form.Close(); })); }
        catch { }
    }
}
