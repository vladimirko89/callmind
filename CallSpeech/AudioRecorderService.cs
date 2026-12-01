using NAudio.Wave;
using System.IO;

namespace CallSpeech;

public sealed class AudioRecorderService : IDisposable
{
    private readonly SpeechSegmenter _segmenter = new();
    private readonly object _sync = new();
    private readonly MemoryStream _pending = new();
    private WaveInEvent? _capture;

    public bool IsRecording => _capture is not null;
    public event Action<AudioSegment>? SegmentReady;
    public event Action<double, bool>? LevelChanged;
    public event Action<string>? RecordingError;

    public AudioRecorderService()
    {
        _segmenter.SegmentReady += segment => SegmentReady?.Invoke(segment);
        _segmenter.LevelChanged += (level, speaking) => LevelChanged?.Invoke(level, speaking);
    }

    public static IReadOnlyList<MicrophoneDevice> GetDevices()
    {
        var devices = new List<MicrophoneDevice>();
        for (var i = 0; i < WaveIn.DeviceCount; i++)
        {
            var caps = WaveIn.GetCapabilities(i);
            devices.Add(new MicrophoneDevice(i, caps.ProductName));
        }
        return devices;
    }

    public void ConfigureEndSilence(double seconds)
    {
        lock (_sync) _segmenter.ConfigureEndSilence(seconds);
    }

    public void Start(int deviceNumber)
    {
        if (IsRecording) return;
        if (deviceNumber < 0 || deviceNumber >= WaveIn.DeviceCount) throw new InvalidOperationException("Выберите доступный микрофон");
        lock (_sync) _pending.SetLength(0);
        var capture = new WaveInEvent
        {
            DeviceNumber = deviceNumber,
            WaveFormat = new WaveFormat(SpeechSegmenter.SampleRate, 16, 1),
            BufferMilliseconds = SpeechSegmenter.FrameMilliseconds,
            NumberOfBuffers = 4
        };
        capture.DataAvailable += OnDataAvailable;
        capture.RecordingStopped += OnRecordingStopped;
        try
        {
            capture.StartRecording();
            _capture = capture;
        }
        catch
        {
            capture.Dispose();
            throw;
        }
    }

    public void Stop()
    {
        var capture = _capture;
        _capture = null;
        if (capture is null) return;
        capture.StopRecording();
        lock (_sync)
        {
            _pending.SetLength(0);
            _segmenter.Flush();
        }
    }

    private void OnDataAvailable(object? sender, WaveInEventArgs e)
    {
        try
        {
            lock (_sync)
            {
                _pending.Position = _pending.Length;
                _pending.Write(e.Buffer, 0, e.BytesRecorded);
                while (_pending.Length >= SpeechSegmenter.FrameBytes)
                {
                    _pending.Position = 0;
                    var frame = new byte[SpeechSegmenter.FrameBytes];
                    _pending.ReadExactly(frame);
                    var remaining = _pending.Length - SpeechSegmenter.FrameBytes;
                    if (remaining > 0)
                    {
                        var rest = new byte[remaining];
                        _pending.ReadExactly(rest);
                        _pending.SetLength(0);
                        _pending.Write(rest);
                    }
                    else _pending.SetLength(0);
                    _segmenter.ProcessFrame(frame, DateTimeOffset.UtcNow);
                }
            }
        }
        catch (Exception ex)
        {
            RecordingError?.Invoke(ex.Message);
        }
    }

    private void OnRecordingStopped(object? sender, StoppedEventArgs e)
    {
        if (e.Exception is not null) RecordingError?.Invoke(e.Exception.Message);
        (sender as IDisposable)?.Dispose();
    }

    public void Dispose()
    {
        Stop();
        _pending.Dispose();
    }
}

