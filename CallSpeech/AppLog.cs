namespace CallSpeech;

public sealed class AppLog
{
    private readonly object _sync = new();
    private readonly Queue<string> _entries = new();
    public event Action<string>? EntryAdded;

    public void Info(string message) => Add(message);
    public void Error(string message) => Add("Ошибка: " + message);

    private void Add(string message)
    {
        var line = $"{DateTime.Now:HH:mm:ss}  {message}";
        lock (_sync)
        {
            _entries.Enqueue(line);
            while (_entries.Count > 250) _entries.Dequeue();
        }
        EntryAdded?.Invoke(line);
    }
}
