using System.Text.Json;

namespace CallSpeech;

public sealed class UploadQueueService
{
    private readonly string _directory;
    private readonly CallMindClient _client;
    private readonly AppLog _log;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private readonly JsonSerializerOptions _json = new() { WriteIndented = true };

    public event Action<int>? QueueChanged;
    public event Action<QueueItem>? Uploaded;
    public event Action<ApiException>? AuthorizationLost;

    public UploadQueueService(string directory, CallMindClient client, AppLog log)
    {
        _directory = directory;
        _client = client;
        _log = log;
        Directory.CreateDirectory(_directory);
    }

    public int PendingCount => Directory.Exists(_directory)
        ? Directory.EnumerateFiles(_directory, "*.json").Count()
        : 0;

    public async Task EnqueueAsync(AudioSegment segment, CancellationToken ct)
    {
        var id = $"callspeech-{segment.StartedAt:yyyyMMddHHmmss}-{Guid.NewGuid():N}";
        var audioName = id + ".wav";
        var item = new QueueItem
        {
            ExternalId = id,
            AudioFile = audioName,
            StartedAt = segment.StartedAt,
            DurationSeconds = segment.DurationSeconds,
            NextAttemptAt = DateTimeOffset.UtcNow
        };
        await _gate.WaitAsync(ct);
        try
        {
            var audioPath = Path.Combine(_directory, audioName);
            var metadataPath = Path.Combine(_directory, id + ".json");
            await File.WriteAllBytesAsync(audioPath + ".tmp", segment.WavBytes, ct);
            File.Move(audioPath + ".tmp", audioPath, true);
            await WriteItemAsync(metadataPath, item, ct);
        }
        finally { _gate.Release(); }
        _log.Info($"Речевая запись добавлена в очередь ({segment.DurationSeconds} сек.)");
        QueueChanged?.Invoke(PendingCount);
    }

    public async Task RunAsync(Func<bool> canSend, CancellationToken ct)
    {
        QueueChanged?.Invoke(PendingCount);
        while (!ct.IsCancellationRequested)
        {
            try
            {
                if (canSend()) await ProcessOneAsync(ct);
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested) { break; }
            catch (Exception ex) { _log.Error("Очередь отправки: " + ex.Message); }
            try { await Task.Delay(TimeSpan.FromSeconds(4), ct); }
            catch (OperationCanceledException) { break; }
        }
    }

    private async Task ProcessOneAsync(CancellationToken ct)
    {
        await _gate.WaitAsync(ct);
        try
        {
            foreach (var metadataPath in Directory.EnumerateFiles(_directory, "*.json").OrderBy(x => x))
            {
                QueueItem? item;
                try { item = JsonSerializer.Deserialize<QueueItem>(await File.ReadAllTextAsync(metadataPath, ct), _json); }
                catch { Quarantine(metadataPath); continue; }
                if (item is null) { Quarantine(metadataPath); continue; }
                if (item.NextAttemptAt > DateTimeOffset.UtcNow) continue;
                var audioPath = Path.Combine(_directory, item.AudioFile);
                if (!File.Exists(audioPath)) { Quarantine(metadataPath); continue; }
                try
                {
                    await _client.UploadAsync(item, audioPath, ct);
                    File.Delete(audioPath);
                    File.Delete(metadataPath);
                    _log.Info($"Запись отправлена в CallMind ({item.DurationSeconds} сек.)");
                    Uploaded?.Invoke(item);
                    QueueChanged?.Invoke(PendingCount);
                }
                catch (ApiException ex)
                {
                    if (ex.IsUnauthorized)
                    {
                        AuthorizationLost?.Invoke(ex);
                        return;
                    }
                    item.Attempts++;
                    item.LastError = ex.Message;
                    item.NextAttemptAt = DateTimeOffset.UtcNow + RetryDelay(item.Attempts);
                    await WriteItemAsync(metadataPath, item, ct);
                    _log.Error($"Отправка отложена: {ex.Message}");
                }
                catch (HttpRequestException ex)
                {
                    item.Attempts++;
                    item.LastError = ex.Message;
                    item.NextAttemptAt = DateTimeOffset.UtcNow + RetryDelay(item.Attempts);
                    await WriteItemAsync(metadataPath, item, ct);
                    _log.Info("Нет связи с CallMind — запись сохранена локально");
                }
                return;
            }
        }
        finally { _gate.Release(); }
    }

    private async Task WriteItemAsync(string path, QueueItem item, CancellationToken ct)
    {
        var temp = path + ".tmp";
        await File.WriteAllTextAsync(temp, JsonSerializer.Serialize(item, _json), ct);
        File.Move(temp, path, true);
    }

    private static TimeSpan RetryDelay(int attempts) => TimeSpan.FromSeconds(Math.Min(900, 5 * Math.Pow(2, Math.Min(attempts, 8))));

    private static void Quarantine(string path)
    {
        try { File.Move(path, path + ".invalid", true); } catch { }
    }
}
