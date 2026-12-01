using System.Windows;
using System.Windows.Threading;

namespace CallSpeech;

public partial class App : System.Windows.Application
{
    public App()
    {
        DispatcherUnhandledException += OnDispatcherUnhandledException;
    }

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        try
        {
            var window = new MainWindow(
                e.Args.Contains("--minimized", StringComparer.OrdinalIgnoreCase),
                e.Args.Contains("--diagnostic", StringComparer.OrdinalIgnoreCase));
            MainWindow = window;
            window.Show();
            if (e.Args.Contains("--minimized", StringComparer.OrdinalIgnoreCase)) window.Hide();
        }
        catch (Exception ex)
        {
            ShowStartupError(ex);
        }
    }

    private void OnDispatcherUnhandledException(object sender, DispatcherUnhandledExceptionEventArgs e)
    {
        e.Handled = true;
        ShowStartupError(e.Exception);
    }

    private void ShowStartupError(Exception exception)
    {
        var path = WriteCrashLog(exception);
        System.Windows.MessageBox.Show($"CallSpeech не удалось запустить.\n\n{exception.Message}\n\nДиагностика сохранена:\n{path}",
            "Ошибка запуска CallSpeech", MessageBoxButton.OK, MessageBoxImage.Error);
        Shutdown(-1);
    }

    private static string WriteCrashLog(Exception exception)
    {
        var directory = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CallSpeech");
        var path = Path.Combine(directory, "crash.log");
        try
        {
            Directory.CreateDirectory(directory);
            File.AppendAllText(path, $"{DateTimeOffset.Now:O}\nCallSpeech {CallMindClient.AppVersion}\n{exception}\n\n");
        }
        catch { }
        return path;
    }
}

