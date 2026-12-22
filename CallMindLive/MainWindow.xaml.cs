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
    private WasapiRecorder? _talker;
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
        ProcessBox.ItemsSource = choices;
        ProcessBox.SelectedItem = choices.FirstOrDefault(p => p.Id == oldId)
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
        _talker = await new WasapiRecorderBuilder()
            .WithProcessLoopback((uint)process.Id, ProcessLoopbackMode.IncludeTargetProcessTree)
            .WithFormat(format).BuildAsync();
        _microphone = new WasapiRecorderBuilder().WithFormat(format).Build();
        _talker.DataAvailable += (buffer, _, _, _) => QueueAudio(1, buffer);
        _microphone.DataAvailable += (buffer, _, _, _) => QueueAudio(0, buffer);
        _talker.StartRecording();
        _microphone.StartRecording();
        _sessionId = id;
        StatusText.Text = "Разговор идёт · поток передаётся";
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
        if (_talker is not null) { _talker.StopRecording(); await _talker.DisposeAsync(); _talker = null; }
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
