using System.Windows;

namespace CallSpeech;

public partial class App : System.Windows.Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        var window = new MainWindow(e.Args.Contains("--minimized", StringComparer.OrdinalIgnoreCase));
        MainWindow = window;
        window.Show();
        if (e.Args.Contains("--minimized", StringComparer.OrdinalIgnoreCase)) window.Hide();
    }
}
