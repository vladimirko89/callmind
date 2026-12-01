using System.Buffers.Binary;
using System.IO;

namespace CallSpeech;

public sealed class SpeechSegmenter
{
    public const int SampleRate = 16000;
    public const int FrameMilliseconds = 20;
    public const int FrameBytes = SampleRate * 2 * FrameMilliseconds / 1000;
    private const int PreRollFrames = 15;
    private const int StartFrames = 3;
    private int _endSilenceFrames = 200;
    private const int MinimumVoicedFrames = 15;
    private const int MaximumFrames = 90_000 / FrameMilliseconds;

    private readonly Queue<byte[]> _preRoll = new();
    private MemoryStream? _segment;
    private int _aboveThreshold;
    private int _silentFrames;
    private int _voicedFrames;
    private int _segmentFrames;
    private double _noiseFloor = 0.006;
    private DateTimeOffset _segmentStartedAt;

    public bool IsSpeaking => _segment is not null;
    public double LastLevel { get; private set; }
    public event Action<AudioSegment>? SegmentReady;
    public event Action<double, bool>? LevelChanged;

    public void ConfigureEndSilence(double seconds)
    {
        var safeSeconds = Math.Clamp(seconds, 1, 15);
        _endSilenceFrames = Math.Max(1, (int)Math.Round(safeSeconds * 1000 / FrameMilliseconds));
    }

    public void ProcessFrame(byte[] frame, DateTimeOffset capturedAt)
    {
        if (frame.Length != FrameBytes) throw new ArgumentException($"Ожидался кадр {FrameBytes} байт", nameof(frame));
        var rms = CalculateRms(frame);
        LastLevel = Math.Clamp(rms / 0.25, 0, 1);
        var threshold = Math.Max(0.014, _noiseFloor * 3.2);
        var voiced = rms >= threshold;

        if (_segment is null)
        {
            if (!voiced && rms < threshold) _noiseFloor = (_noiseFloor * 0.985) + (rms * 0.015);
            _preRoll.Enqueue(frame);
            while (_preRoll.Count > PreRollFrames) _preRoll.Dequeue();
            _aboveThreshold = voiced ? _aboveThreshold + 1 : 0;
            if (_aboveThreshold >= StartFrames) StartSegment(capturedAt);
        }
        else
        {
            _segment.Write(frame);
            _segmentFrames++;
            if (voiced)
            {
                _voicedFrames++;
                _silentFrames = 0;
            }
            else _silentFrames++;

            if (_silentFrames >= _endSilenceFrames || _segmentFrames >= MaximumFrames)
                FinishSegment();
        }

        LevelChanged?.Invoke(LastLevel, IsSpeaking);
    }

    public void Flush()
    {
        if (_segment is not null) FinishSegment();
        _preRoll.Clear();
        _aboveThreshold = 0;
    }

    private void StartSegment(DateTimeOffset capturedAt)
    {
        _segment = new MemoryStream();
        foreach (var buffered in _preRoll) _segment.Write(buffered);
        _segmentFrames = _preRoll.Count;
        _voicedFrames = StartFrames;
        _silentFrames = 0;
        _segmentStartedAt = capturedAt - TimeSpan.FromMilliseconds(_preRoll.Count * FrameMilliseconds);
        _preRoll.Clear();
        _aboveThreshold = 0;
    }

    private void FinishSegment()
    {
        var pcm = _segment?.ToArray() ?? [];
        var started = _segmentStartedAt;
        var voicedFrames = _voicedFrames;
        ResetSegmentState();
        if (voicedFrames < MinimumVoicedFrames || pcm.Length == 0) return;
        var duration = Math.Max(1, (int)Math.Ceiling(pcm.Length / (SampleRate * 2d)));
        SegmentReady?.Invoke(new AudioSegment(WaveFileBuilder.BuildPcm16Mono(pcm, SampleRate), started, duration));
    }

    private void ResetSegmentState()
    {
        _segment?.Dispose();
        _segment = null;
        _silentFrames = 0;
        _voicedFrames = 0;
        _segmentFrames = 0;
        _aboveThreshold = 0;
    }

    private static double CalculateRms(byte[] pcm)
    {
        double sum = 0;
        var samples = pcm.Length / 2;
        for (var i = 0; i < pcm.Length; i += 2)
        {
            var sample = BinaryPrimitives.ReadInt16LittleEndian(pcm.AsSpan(i, 2)) / 32768d;
            sum += sample * sample;
        }
        return samples == 0 ? 0 : Math.Sqrt(sum / samples);
    }
}

public static class WaveFileBuilder
{
    public static byte[] BuildPcm16Mono(byte[] pcm, int sampleRate)
    {
        using var output = new MemoryStream(44 + pcm.Length);
        using var writer = new BinaryWriter(output);
        writer.Write("RIFF"u8.ToArray());
        writer.Write(36 + pcm.Length);
        writer.Write("WAVE"u8.ToArray());
        writer.Write("fmt "u8.ToArray());
        writer.Write(16);
        writer.Write((short)1);
        writer.Write((short)1);
        writer.Write(sampleRate);
        writer.Write(sampleRate * 2);
        writer.Write((short)2);
        writer.Write((short)16);
        writer.Write("data"u8.ToArray());
        writer.Write(pcm.Length);
        writer.Write(pcm);
        return output.ToArray();
    }
}

