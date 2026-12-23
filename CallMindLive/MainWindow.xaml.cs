using System.Buffers.Binary;
using System.Diagnostics;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Net.WebSockets;
using System.Text.Json;
using System.Threading.Channels;
using System.Windows;
using NAudio.CoreAudioApi;
using NAudio.Wave;

namespace CallMindLive;

public partial class MainWindow : Window
{
    private readonly HttpClient _http = new() { Timeout = TimeSpan.FromSeconds(8) };
    private CancellationTokenSource? _run;
    private ClientWebSocket? _socket;
    private WasapiRecorder? _microphone;
    private readonly List<WasapiRecorder> _talkers = [];
    private readonly List<WasapiRecorder> _probes = [];
    private readonly object _probeLock = new();
    private long _probeStartTicks;
    private long _lastProbeSignalTicks;
    private long _lastActivityPostTicks;
    private int _fallbackSessionId;
    private readonly object _clientAudioLock = new();
    private int _activeClientPid;
    private long _lastClientSignalTicks;
    private Channel<byte[]>? _audio;
    private Task? _sender;
    private string _server = "";
    private string _token = "";
    private int _sessionId;

    private sealed record ProcessChoice(int Id, string Label);

    public MainWindow()
    {
        InitializeComponent();
        RefreshProcesses();
    }

    private void RefreshProcessesClick(object sender, RoutedEventArgs e) => RefreshProcesses();

    private void RefreshProcesses()
    {
        var oldId = (ProcessBox.SelectedItem as ProcessChoice)?.Id;
        var choices = Process.GetProcesses().Select(p =>
        {
            try
            {
                var name = p.ProcessName;
                var label = name.Equals("mpoint", StringComparison.OrdinalIgnoreCase)
                    ? $"Mango Contact Center (mpoint) · PID {p.Id}"
                    : $"{name} · PID {p.Id}";
                return new ProcessChoice(p.Id, label);
            }
            catch { return null; }
            finally { p.Dispose(); }
        }).Where(p => p is not null).Cast<ProcessChoice>()
          .OrderBy(p => p.Label.StartsWith("Mango Contact Center", StringComparison.OrdinalIgnoreCase) ? 0
              : p.Label.Contains("mango", StringComparison.OrdinalIgnoreCase) ? 1 : 2)
          .ThenBy(p => p.Label).ToList();
        if (choices.Any(p => p.Label.StartsWith("Mango Contact Center", StringComparison.OrdinalIgnoreCase)))
            choices.Insert(0, new ProcessChoice(0, "Mango Contact Center — определить звук автоматически"));
        ProcessBox.ItemsSource = choices;
        ProcessBox.SelectedItem = choices.FirstOrDefault(p => p.Id == oldId)
            ?? choices.FirstOrDefault(p => p.Id == 0)
            ?? choices.FirstOrDefault(p => p.Label.Contains("mango", StringComparison.OrdinalIgnoreCase));
    }

    private async void LoginClick(object sender, RoutedEventArgs e)
    {
        try
        {
            var input = ServerBox.Text.Trim().TrimEnd('/');
            if (!Uri.TryCreate(input, UriKind.Absolute, out var uri) ||
                (uri.Scheme != "https" && !(uri.IsLoopback && uri.Scheme == "http")) ||
                !string.IsNullOrEmpty(uri.UserInfo) || !string.IsNullOrEmpty(uri.Query) || !string.IsNullOrEmpty(uri.Fragment))
                throw new InvalidOperationException("Укажите HTTPS-адрес CallMind");
            if (ProcessBox.SelectedItem is not ProcessChoice)
                throw new InvalidOperationException("Выберите процесс приложения телефонии");
            await StopAsync();
            _server = input;
            var response = await _http.PostAsJsonAsync(_server + "/api/live/agent/login",
                new { email = EmailBox.Text.Trim(), password = PasswordBox.Password });
            if (!response.IsSuccessStatusCode) throw new InvalidOperationException("Вход не выполнен: " + (int)response.StatusCode);
            using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
            _token = json.RootElement.GetProperty("token").GetString() ?? "";
            PasswordBox.Clear();
            _run = new CancellationTokenSource();
            LoginButton.IsEnabled = false;
            StatusText.Text = "Подключено. Ожидание звонка Mango…";
            await StartProbesAsync();
            _ = MonitorAsync(_run.Token);
        }
        catch (Exception ex) { StatusText.Text = ex.Message; LoginButton.IsEnabled = true; }
    }

    private async Task MonitorAsync(CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            try
            {
                using var request = new HttpRequestMessage(HttpMethod.Get, _server + "/api/live/agent/active");
                request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _token);
                using var response = await _http.SendAsync(request, ct);
                if (response.StatusCode == System.Net.HttpStatusCode.Unauthorized ||
                    response.StatusCode == System.Net.HttpStatusCode.Forbidden)
                    throw new InvalidOperationException("Сеанс входа завершён. Войдите снова.");
                response.EnsureSuccessStatusCode();
                using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync(ct));
                var root = json.RootElement;
                var active = root.GetProperty("active").GetBoolean();
                var state = root.TryGetProperty("state", out var stateValue) ? stateValue.GetString() : "";
                var id = root.TryGetProperty("id", out var idValue) ? idValue.GetInt32() : 0;
                if (_sessionId != 0 && (_sender?.IsFaulted == true || _socket?.State != WebSocketState.Open))
                    await StopAudioAsync();
                if (active && id != _sessionId)
                {
                    await StopAudioAsync();
                    await StartAudioAsync(id, ct);
                }
                else if (!active && _sessionId != 0)
                {
                    await StopAudioAsync();
                    StatusText.Text = state == "onhold" ? "Звонок на удержании" : "Ожидание звонка Mango…";
                }
                if (id > 0)
                {
                    TranscriptText.Text = root.GetProperty("transcript").GetString() ?? "";
                    AdviceText.Text = root.GetProperty("advice").GetString() ?? "";
                    var sourceNames = root.GetProperty("sources").EnumerateArray()
                        .Select(x => x.GetProperty("name").GetString()).Distinct();
                    SourcesText.Text = string.Join(" · ", sourceNames);
                }
                await UpdateAudioFallbackAsync(active, ct);
            }
            catch (OperationCanceledException) { break; }
            catch (Exception ex)
            {
                StatusText.Text = "Связь: " + ex.Message;
                await StopAudioAsync();
            }
            try { await Task.Delay(1500, ct); } catch (OperationCanceledException) { break; }
        }
    }

    private int[] SelectedProcessIds()
    {
        if (ProcessBox.SelectedItem is not ProcessChoice process)
            return [];
        return process.Id == 0
            ? Process.GetProcessesByName("mpoint").Select(p =>
                { try { return p.Id; } finally { p.Dispose(); } }).Distinct().Take(12).ToArray()
            : [process.Id];
    }

    private async Task StartProbesAsync()
    {
        var format = new WaveFormat(16000, 16, 1);
        foreach (var pid in SelectedProcessIds())
        {
            WasapiRecorder? recorder = null;
            try
            {
                recorder = await new WasapiRecorderBuilder()
                    .WithProcessLoopback((uint)pid, ProcessLoopbackMode.IncludeTargetProcessTree)
                    .WithFormat(format).BuildAsync();
                recorder.DataAvailable += (buffer, _, _, _) => ObserveProcessAudio(buffer);
                recorder.StartRecording();
                _probes.Add(recorder);
            }
            catch
            {
                if (recorder is not null) await recorder.DisposeAsync();
                // Mango's API remains the primary detector if audio observation fails.
            }
        }
    }

    private void ObserveProcessAudio(ReadOnlySpan<byte> buffer)
    {
        var signal = false;
        for (var i = 0; i + 1 < buffer.Length; i += 32)
            if (Math.Abs((int)BinaryPrimitives.ReadInt16LittleEndian(buffer.Slice(i, 2))) > 120)
            { signal = true; break; }
        if (!signal) return;
        lock (_probeLock)
        {
            var now = Stopwatch.GetTimestamp();
            if (_lastProbeSignalTicks == 0 ||
                Stopwatch.GetElapsedTime(_lastProbeSignalTicks, now) > TimeSpan.FromSeconds(2))
                _probeStartTicks = now;
            _lastProbeSignalTicks = now;
        }
    }

    private async Task<(int Id, string Source)> PostAudioActivityAsync(bool active, CancellationToken ct)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, _server + "/api/live/agent/audio-activity");
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _token);
        request.Content = JsonContent.Create(new { active });
        using var response = await _http.SendAsync(request, ct);
        response.EnsureSuccessStatusCode();
        using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync(ct));
        var root = json.RootElement;
        return (root.TryGetProperty("id", out var id) ? id.GetInt32() : 0,
                root.TryGetProperty("source", out var source) ? source.GetString() ?? "" : "");
    }

    private async Task UpdateAudioFallbackAsync(bool mangoOrLocalActive, CancellationToken ct)
    {
        if (_probes.Count == 0) return;
        long start, last;
        lock (_probeLock) { start = _probeStartTicks; last = _lastProbeSignalTicks; }
        var now = Stopwatch.GetTimestamp();
        var recentSignal = last != 0 &&
            Stopwatch.GetElapsedTime(last, now) < TimeSpan.FromSeconds(2);
        if (_fallbackSessionId != 0)
        {
            if (last == 0 || Stopwatch.GetElapsedTime(last, now) > TimeSpan.FromSeconds(12))
            {
                await PostAudioActivityAsync(false, ct);
                _fallbackSessionId = 0;
            }
            else if (recentSignal && (_lastActivityPostTicks == 0 ||
                     Stopwatch.GetElapsedTime(_lastActivityPostTicks, now) > TimeSpan.FromSeconds(5)))
            {
                var result = await PostAudioActivityAsync(true, ct);
                _fallbackSessionId = result.Source == "audio" ? result.Id : 0;
                _lastActivityPostTicks = now;
            }
        }
        else if (!mangoOrLocalActive && recentSignal && start != 0 &&
                 Stopwatch.GetElapsedTime(start, now) > TimeSpan.FromSeconds(5))
        {
            var result = await PostAudioActivityAsync(true, ct);
            _fallbackSessionId = result.Source == "audio" ? result.Id : 0;
            _lastActivityPostTicks = now;
        }
    }

    private async Task StartAudioAsync(int id, CancellationToken ct)
    {
        if (ProcessBox.SelectedItem is not ProcessChoice process)
            throw new InvalidOperationException("Выберите процесс приложения телефонии");
        var uri = new Uri(_server);
        var wsUri = new UriBuilder(uri) { Scheme = uri.Scheme == "https" ? "wss" : "ws",
            Port = uri.IsDefaultPort ? -1 : uri.Port, Path = $"/api/live/stream/{id}" }.Uri;
        var socket = new ClientWebSocket();
        socket.Options.AddSubProtocol("agent." + _token);
        await socket.ConnectAsync(wsUri, ct);
        _socket = socket;
        _audio = Channel.CreateBounded<byte[]>(new BoundedChannelOptions(100)
            { SingleReader = true, FullMode = BoundedChannelFullMode.DropOldest });
        _sender = SendAudioAsync(socket, _audio.Reader, ct);
        var format = new WaveFormat(16000, 16, 1);
        var processIds = SelectedProcessIds();
        foreach (var pid in processIds)
        {
            WasapiRecorder? recorder = null;
            try
            {
                recorder = await new WasapiRecorderBuilder()
                    .WithProcessLoopback((uint)pid, ProcessLoopbackMode.IncludeTargetProcessTree)
                    .WithFormat(format).BuildAsync();
                recorder.DataAvailable += (buffer, _, _, _) => QueueClientAudio(pid, buffer);
                recorder.StartRecording();
                _talkers.Add(recorder);
            }
            catch (Exception) when (process.Id == 0 && !ct.IsCancellationRequested)
            {
                if (recorder is not null) await recorder.DisposeAsync();
                // Another Mango instance may have exited; try the remaining ones.
            }
        }
        if (_talkers.Count == 0) throw new InvalidOperationException("Не удалось открыть звук Mango Contact Center");
        _microphone = new WasapiRecorderBuilder().WithFormat(format).Build();
        _microphone.DataAvailable += (buffer, _, _, _) => QueueAudio(0, buffer);
        _microphone.StartRecording();
        _sessionId = id;
        ClientAudioText.Text = "Ожидание звука клиента…";
        StatusText.Text = "Разговор идёт · микрофон передаётся";
    }

    private void QueueClientAudio(int pid, ReadOnlySpan<byte> buffer)
    {
        var signal = false;
        for (var i = 0; i + 1 < buffer.Length; i += 32)
            if (Math.Abs((int)BinaryPrimitives.ReadInt16LittleEndian(buffer.Slice(i, 2))) > 120)
            { signal = true; break; }
        var switched = false;
        lock (_clientAudioLock)
        {
            var now = Stopwatch.GetTimestamp();
            if (_activeClientPid != pid)
            {
                if (!signal || (_activeClientPid != 0 &&
                    Stopwatch.GetElapsedTime(_lastClientSignalTicks, now) < TimeSpan.FromSeconds(2))) return;
                _activeClientPid = pid;
                switched = true;
            }
            if (signal) _lastClientSignalTicks = now;
        }
        if (switched) Dispatcher.BeginInvoke(() =>
        {
            if (_sessionId == 0) return;
            ClientAudioText.Text = $"Звук клиента: PID {pid}";
            StatusText.Text = "Разговор идёт · звук передаётся";
        });
        QueueAudio(1, buffer);
    }

    private void QueueAudio(byte channel, ReadOnlySpan<byte> buffer)
    {
        if (buffer.Length == 0 || buffer.Length > 64000 || buffer.Length % 2 != 0) return;
        var frame = new byte[buffer.Length + 1];
        frame[0] = channel;
        buffer.CopyTo(frame.AsSpan(1));
        _audio?.Writer.TryWrite(frame);
    }

    private static async Task SendAudioAsync(ClientWebSocket socket, ChannelReader<byte[]> reader, CancellationToken ct)
    {
        await foreach (var frame in reader.ReadAllAsync(ct))
            await socket.SendAsync(frame, WebSocketMessageType.Binary, true, ct);
    }

    private async Task StopAudioAsync()
    {
        _sessionId = 0;
        if (_microphone is not null) { _microphone.StopRecording(); await _microphone.DisposeAsync(); _microphone = null; }
        foreach (var recorder in _talkers)
        {
            try { recorder.StopRecording(); } catch { }
            try { await recorder.DisposeAsync(); } catch { }
        }
        _talkers.Clear();
        lock (_clientAudioLock) { _activeClientPid = 0; _lastClientSignalTicks = 0; }
        ClientAudioText.Text = "";
        _audio?.Writer.TryComplete(); _audio = null;
        if (_socket is not null) { _socket.Dispose(); _socket = null; }
        if (_sender is not null)
        {
            try { await _sender; } catch { }
            _sender = null;
        }
    }

    private async Task StopAsync()
    {
        _run?.Cancel(); _run?.Dispose(); _run = null;
        if (_fallbackSessionId != 0 && !string.IsNullOrEmpty(_token))
        {
            try { await PostAudioActivityAsync(false, CancellationToken.None); } catch { }
            _fallbackSessionId = 0;
        }
        foreach (var recorder in _probes)
        {
            try { recorder.StopRecording(); } catch { }
            try { await recorder.DisposeAsync(); } catch { }
        }
        _probes.Clear();
        lock (_probeLock) { _probeStartTicks = 0; _lastProbeSignalTicks = 0; }
        _lastActivityPostTicks = 0;
        await StopAudioAsync();
        _token = "";
        LoginButton.IsEnabled = true;
    }

    private async void LogoutClick(object sender, RoutedEventArgs e)
    {
        await StopAsync();
        StatusText.Text = "Отключено";
    }

    protected override async void OnClosed(EventArgs e)
    {
        await StopAsync();
        _http.Dispose();
        base.OnClosed(e);
    }
}
