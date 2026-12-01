namespace CallSpeech;

public sealed class AppLog
{
    private readonly object _sync = new();
    private readonly Queue<string> _entries = new();
    private readonly string _path;
    public event Action<string>? EntryAdded;

    public AppLog()
    {
        var directory = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CallSpeech");
        Directory.CreateDirectory(directory);
        _path = Path.Combine(directory, "callspeech.log");
        try
        {
            if (File.Exists(_path) && new FileInfo(_path).Length > 2 * 1024 * 1024)
                File.Move(_path, _path + ".1", true);
        }
        catch { }
    }

    public void Info(string message) => Add(message);
    public void Error(string message) => Add("Ошибка: " + message);

    private void Add(string message)
    {
        var line = $"{DateTime.Now:HH:mm:ss}  {message}";
        lock (_sync)
        {
            _entries.Enqueue(line);
            while (_entries.Count > 250) _entries.Dequeue();
            try { File.AppendAllText(_path, line + Environment.NewLine); } catch { }
        }
        EntryAdded?.Invoke(line);
    }
}

