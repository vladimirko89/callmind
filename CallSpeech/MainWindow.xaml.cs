using System.ComponentModel;
using System.Windows;
using System.Windows.Media;
using System.Windows.Threading;
using Forms = System.Windows.Forms;
using MediaBrush = System.Windows.Media.Brush;
using MediaColor = System.Windows.Media.Color;
using WpfApplication = System.Windows.Application;
using WpfMessageBox = System.Windows.MessageBox;

namespace CallSpeech;

public partial class MainWindow : Window
{
    private readonly SettingsStore _store = new();
    private readonly AppSettings _settings;
    private readonly CallMindClient _client = new();
    private readonly AudioRecorderService _recorder = new();
    private readonly AppLog _log = new();
    private readonly UploadQueueService _queue;
    private readonly CancellationTokenSource _shutdown = new();
    private readonly DispatcherTimer _heartbeatTimer = new() { Interval = TimeSpan.FromMinutes(1) };
    private readonly DispatcherTimer _sessionTimer = new() { Interval = TimeSpan.FromSeconds(1) };
    private readonly Forms.NotifyIcon _tray;
    private readonly Forms.ToolStripMenuItem _trayRecording;
    private bool _connected;
    private bool _allowExit;
    private bool _loaded;
    private int _sentCount;
    private DateTimeOffset? _sessionStarted;

    public MainWindow(bool startMinimized, bool suppressAutomaticRecording = false)
    {
        InitializeComponent();
        _settings = _store.Load();
        var token = SettingsStore.UnprotectToken(_settings.ProtectedToken);
        TryConfigureClient(token);
        _queue = new UploadQueueService(_store.QueueDirectory, _client, _log);

        _trayRecording = new Forms.ToolStripMenuItem("Начать запись", null, (_, _) => Dispatcher.Invoke(ToggleRecording));
        _tray = new Forms.NotifyIcon
        {
            Text = "CallSpeech",
            Icon = System.Drawing.SystemIcons.Application,
            Visible = true,
            ContextMenuStrip = new Forms.ContextMenuStrip()
        };
        _tray.ContextMenuStrip.Items.Add("Открыть CallSpeech", null, (_, _) => Dispatcher.Invoke(ShowWindow));
        _tray.ContextMenuStrip.Items.Add(_trayRecording);
        _tray.ContextMenuStrip.Items.Add(new Forms.ToolStripSeparator());
        _tray.ContextMenuStrip.Items.Add("Выход", null, (_, _) => Dispatcher.Invoke(ExitApplication));
        _tray.DoubleClick += (_, _) => Dispatcher.Invoke(ShowWindow);

        ServerUrlBox.Text = _settings.ServerUrl;
        PointNameText.Text = string.IsNullOrWhiteSpace(_settings.PointName) ? "не подключена" : _settings.PointName;
        AutoStartCheck.IsChecked = _settings.AutoStart;
        RecordOnLaunchCheck.IsChecked = _settings.StartRecordingOnLaunch;
        QueueCountText.Text = _queue.PendingCount.ToString();
        RefreshMicrophones();
        WireEvents();
        _loaded = true;

        _ = _queue.RunAsync(() => _connected && !string.IsNullOrWhiteSpace(CurrentToken()), _shutdown.Token);
        _heartbeatTimer.Tick += async (_, _) => await SendHeartbeatAsync();
        _sessionTimer.Tick += (_, _) => UpdateSessionTime();
        _heartbeatTimer.Start();
        _sessionTimer.Start();
        Loaded += async (_, _) =>
        {
            await ValidateConnectionAsync();
            if (_settings.StartRecordingOnLaunch && _connected && !suppressAutomaticRecording) StartRecording();
            if (startMinimized) Hide();
        };
    }

    private void WireEvents()
    {
        _log.EntryAdded += line => Dispatcher.Invoke(() =>
        {
            LogList.Items.Add(line);
            while (LogList.Items.Count > 250) LogList.Items.RemoveAt(0);
            LogList.ScrollIntoView(line);
        });
        _recorder.LevelChanged += (level, speaking) => Dispatcher.BeginInvoke(() =>
        {
            LevelBar.Value = level * 100;
            SpeechStateText.Text = speaking ? "Обнаружена речь — идёт запись фрагмента" : "Слушаю локально — ожидаю речь";
            SpeechStateText.Foreground = speaking ? new SolidColorBrush(MediaColor.FromRgb(71, 50, 206)) : (MediaBrush)FindResource("MutedBrush");
            SpeechBadge.Background = speaking ? new SolidColorBrush(MediaColor.FromRgb(238, 235, 255)) : new SolidColorBrush(MediaColor.FromRgb(238, 240, 246));
        });
        _recorder.SegmentReady += segment => _ = HandleSegmentAsync(segment);
        _recorder.RecordingError += message => Dispatcher.Invoke(() =>
        {
            _log.Error("Микрофон: " + message);
            StopRecording();
        });
        _queue.QueueChanged += count => Dispatcher.Invoke(() => QueueCountText.Text = count.ToString());
        _queue.Uploaded += _ => Dispatcher.Invoke(() => SentCountText.Text = (++_sentCount).ToString());
        _queue.AuthorizationLost += error => Dispatcher.Invoke(() => HandleAuthorizationLost(error.Message));
    }

    private async Task HandleSegmentAsync(AudioSegment segment)
    {
        try { await _queue.EnqueueAsync(segment, _shutdown.Token); }
        catch (OperationCanceledException) { }
        catch (Exception ex) { _log.Error("Не удалось сохранить запись: " + ex.Message); }
    }

    private string CurrentToken() => SettingsStore.UnprotectToken(_settings.ProtectedToken);

    private void TryConfigureClient(string token)
    {
        try { _client.Configure(_settings.ServerUrl, token); }
        catch { }
    }

    private async void ActivateButton_Click(object sender, RoutedEventArgs e)
    {
        var code = ActivationCodeBox.Text.Trim();
        if (string.IsNullOrWhiteSpace(code)) { WpfMessageBox.Show("Введите одноразовый код из CallMind.", "CallSpeech"); return; }
        ActivateButton.IsEnabled = false;
        ActivateButton.Content = "Подключаю…";
        try
        {
            var response = await _client.ActivateAsync(ServerUrlBox.Text, code, _settings.DeviceId, _shutdown.Token);
            _settings.ServerUrl = CallMindClient.NormalizeServerUrl(ServerUrlBox.Text);
            _settings.ProtectedToken = SettingsStore.ProtectToken(response.Token);
            _settings.PointName = response.Point.Name;
            _store.Save(_settings);
            _client.Configure(_settings.ServerUrl, response.Token);
            var config = await _client.GetConfigAsync(_shutdown.Token);
            _recorder.ConfigureEndSilence(config.SpeechEndSilenceSeconds);
            ActivationCodeBox.Clear();
            PointNameText.Text = response.Point.Name;
            SetConnected(true, "Подключено");
            _log.Info($"Точка «{response.Point.Name}» подключена");
        }
        catch (Exception ex) { SetConnected(false, "Не подключено"); WpfMessageBox.Show(ex.Message, "Не удалось подключить", MessageBoxButton.OK, MessageBoxImage.Warning); }
        finally { ActivateButton.IsEnabled = true; ActivateButton.Content = "Подключить"; }
    }

    private async Task ValidateConnectionAsync()
    {
        var token = CurrentToken();
        if (string.IsNullOrWhiteSpace(token)) { SetConnected(false, "Не подключено"); return; }
        try
        {
            _client.Configure(_settings.ServerUrl, token);
            var config = await _client.GetConfigAsync(_shutdown.Token);
            _recorder.ConfigureEndSilence(config.SpeechEndSilenceSeconds);
            _settings.PointName = config.Point.Name;
            _store.Save(_settings);
            PointNameText.Text = config.Point.Name;
            SetConnected(true, "Подключено");
            _log.Info($"Связь с точкой «{config.Point.Name}» установлена; пауза фрагмента {config.SpeechEndSilenceSeconds:0.#} сек.");
        }
        catch (ApiException ex) when (ex.IsUnauthorized) { HandleAuthorizationLost(ex.Message); }
        catch (Exception ex) { SetConnected(false, "Нет связи"); _log.Info("CallMind временно недоступен: " + ex.Message); }
    }

    private async Task SendHeartbeatAsync()
    {
        if (string.IsNullOrWhiteSpace(CurrentToken())) return;
        try { await _client.HeartbeatAsync(_shutdown.Token); SetConnected(true, "Подключено"); }
        catch (ApiException ex) when (ex.IsUnauthorized) { HandleAuthorizationLost(ex.Message); }
        catch { SetConnected(false, "Нет связи"); }
    }

    private void HandleAuthorizationLost(string message)
    {
        StopRecording();
        _settings.ProtectedToken = "";
        _settings.PointName = "";
        _store.Save(_settings);
        PointNameText.Text = "требуется новый код";
        SetConnected(false, "Токен отозван");
        _log.Error(message + ". Получите новый код в CallMind.");
    }

    private void SetConnected(bool connected, string text)
    {
        _connected = connected;
        ConnectionText.Text = text;
        ConnectionDot.Fill = new SolidColorBrush(connected ? MediaColor.FromRgb(77, 220, 147) : MediaColor.FromRgb(247, 185, 85));
        FooterStatusText.Text = connected ? $"Подключено: {_settings.PointName}" : text;
    }

    private void RefreshMicrophones_Click(object sender, RoutedEventArgs e) => RefreshMicrophones();

    private void RefreshMicrophones()
    {
        var devices = AudioRecorderService.GetDevices();
        MicrophoneBox.ItemsSource = devices;
        MicrophoneBox.SelectedItem = devices.FirstOrDefault(x => x.Number == _settings.MicrophoneDeviceNumber) ?? devices.FirstOrDefault();
        if (devices.Count == 0) _log.Info("Windows не обнаружила доступных микрофонов");
    }

    private void MicrophoneBox_SelectionChanged(object sender, System.Windows.Controls.SelectionChangedEventArgs e)
    {
        if (!_loaded || MicrophoneBox.SelectedItem is not MicrophoneDevice device) return;
        _settings.MicrophoneDeviceNumber = device.Number;
        _store.Save(_settings);
    }

    private void StartStopButton_Click(object sender, RoutedEventArgs e) => ToggleRecording();
    private void ToggleRecording() { if (_recorder.IsRecording) StopRecording(); else StartRecording(); }

    private void StartRecording()
    {
        if (!_connected) { WpfMessageBox.Show("Сначала подключите CallSpeech к точке в CallMind.", "CallSpeech"); return; }
        if (MicrophoneBox.SelectedItem is not MicrophoneDevice device) { WpfMessageBox.Show("Выберите микрофон.", "CallSpeech"); return; }
        try
        {
            _recorder.Start(device.Number);
            _sessionStarted = DateTimeOffset.Now;
            StartStopButton.Content = "Остановить запись";
            StartStopButton.Background = new SolidColorBrush(MediaColor.FromRgb(210, 65, 85));
            _trayRecording.Text = "Остановить запись";
            SpeechStateText.Text = "Слушаю локально — ожидаю речь";
            FooterStatusText.Text = "Микрофон активен; отправляются только речевые фрагменты";
            _log.Info($"Запись включена: {device.Name}");
        }
        catch (Exception ex) { WpfMessageBox.Show(ex.Message, "Не удалось включить микрофон", MessageBoxButton.OK, MessageBoxImage.Warning); }
    }

    private void StopRecording()
    {
        if (!_recorder.IsRecording) return;
        _recorder.Stop();
        StartStopButton.Content = "Начать запись";
        StartStopButton.SetResourceReference(BackgroundProperty, "BrandBrush");
        _trayRecording.Text = "Начать запись";
        SpeechStateText.Text = "Запись остановлена";
        LevelBar.Value = 0;
        _sessionStarted = null;
        _log.Info("Запись остановлена");
    }

    private void UpdateSessionTime()
    {
        var elapsed = _sessionStarted.HasValue ? DateTimeOffset.Now - _sessionStarted.Value : TimeSpan.Zero;
        SessionTimeText.Text = elapsed.TotalHours >= 1 ? elapsed.ToString(@"hh\:mm\:ss") : elapsed.ToString(@"mm\:ss");
    }

    private void SettingsCheck_Changed(object sender, RoutedEventArgs e)
    {
        if (!_loaded) return;
        _settings.AutoStart = AutoStartCheck.IsChecked == true;
        _settings.StartRecordingOnLaunch = RecordOnLaunchCheck.IsChecked == true;
        try { AutoStartService.SetEnabled(_settings.AutoStart); }
        catch (Exception ex) { _log.Error("Автозапуск: " + ex.Message); }
        _store.Save(_settings);
    }

    private void ClearLog_Click(object sender, RoutedEventArgs e) => LogList.Items.Clear();
    private void ShowWindow() { Show(); WindowState = WindowState.Normal; Activate(); }

    private void Window_Closing(object? sender, CancelEventArgs e)
    {
        if (_allowExit) return;
        e.Cancel = true;
        Hide();
        _tray.ShowBalloonTip(2000, "CallSpeech работает в фоне", "Для выхода используйте меню значка в области уведомлений.", Forms.ToolTipIcon.Info);
    }

    private void ExitApplication()
    {
        _allowExit = true;
        _heartbeatTimer.Stop();
        _sessionTimer.Stop();
        StopRecording();
        _shutdown.Cancel();
        _recorder.Dispose();
        _client.Dispose();
        _tray.Visible = false;
        _tray.Dispose();
        Close();
        WpfApplication.Current.Shutdown();
    }
}

