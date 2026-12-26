using System;
using System.Management.Automation;
using System.Management.Automation.Runspaces;
using System.Threading;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Windows.Forms;

[assembly: AssemblyTitle("BP L4D2 Studio")]
[assembly: AssemblyProduct("BP L4D2 Studio")]
[assembly: AssemblyVersion("1.0.0.2")]

internal static class Studio
{
    // env.cmd contains only quoted SET assignments. Expand their references
    // in order without opening a console or evaluating shell commands.
    static void ReadDefaults(string root)
    {
        foreach (string line in File.ReadLines(Path.Combine(root, "env.cmd")))
        {
            Match entry = Regex.Match(line, "^set \"(\\w+)=(.*)\"$", RegexOptions.IgnoreCase);
            if (!entry.Success) continue;
            string value = Regex.Replace(entry.Groups[2].Value, @"%~dp0|%(\w+)%",
                m => m.Value == "%~dp0" ? root : Environment.GetEnvironmentVariable(m.Groups[1].Value) ?? "");
            Environment.SetEnvironmentVariable(entry.Groups[1].Value, value);
        }
    }

    [STAThread]
    static int Main()
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string script = Path.Combine(root, "studio.ps1");
            if (!File.Exists(script)) throw new FileNotFoundException("缺少 studio.ps1，请完整解压试用包。");
            Directory.SetCurrentDirectory(root);
            ReadDefaults(root);
            // Host Windows PowerShell on the GUI thread. No shell or console child.
            var state = InitialSessionState.CreateDefault();
            state.ExecutionPolicy = Microsoft.PowerShell.ExecutionPolicy.Bypass;
            using (var space = RunspaceFactory.CreateRunspace(state))
            using (var ps = PowerShell.Create())
            {
                space.ApartmentState = ApartmentState.STA;
                space.ThreadOptions = PSThreadOptions.UseCurrentThread;
                space.Open();
                ps.Runspace = space;
                ps.AddCommand(script).Invoke();
                if (ps.Streams.Error.Count > 0)
                    throw new Exception(ps.Streams.Error[0].ToString());
                return 0;
            }
        }
        catch (Exception e)
        {
            MessageBox.Show("界面启动失败，请检查文件是否完整。\n\n" + e.Message,
                "BP L4D2 Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
