using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static void Main()
    {
        try
        {
            string folder = AppDomain.CurrentDomain.BaseDirectory;
            string script = Path.Combine(folder, "studio.py");
            string python = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Programs", "Python", "Python314-arm64", "pythonw.exe");
            if (!File.Exists(python) || !File.Exists(script))
                throw new FileNotFoundException("The local Python runtime or studio script could not be found.");
            Process.Start(new ProcessStartInfo(python, "\"" + script + "\" --open")
            { WorkingDirectory = folder, UseShellExecute = false, CreateNoWindow = true });
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Local Image Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
