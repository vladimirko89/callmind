using System.Buffers.Binary;
using CallSpeech;

static void Require(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
}

var wav = WaveFileBuilder.BuildPcm16Mono(new byte[3200], 16000);
Require(wav.Length == 3244, "Неверная длина WAV");
Require(System.Text.Encoding.ASCII.GetString(wav, 0, 4) == "RIFF", "Нет RIFF-заголовка");
Require(System.Text.Encoding.ASCII.GetString(wav, 8, 4) == "WAVE", "Нет WAVE-заголовка");

var segmenter = new SpeechSegmenter();
segmenter.ConfigureEndSilence(1);
AudioSegment? result = null;
segmenter.SegmentReady += value => result = value;
var now = DateTimeOffset.UtcNow;
for (var i = 0; i < 25; i++) segmenter.ProcessFrame(new byte[SpeechSegmenter.FrameBytes], now.AddMilliseconds(i * 20));
for (var frameNo = 0; frameNo < 50; frameNo++)
{
    var frame = new byte[SpeechSegmenter.FrameBytes];
    for (var sampleNo = 0; sampleNo < frame.Length / 2; sampleNo++)
    {
        var sample = (short)(8000 * Math.Sin(2 * Math.PI * 440 * sampleNo / 16000d));
        BinaryPrimitives.WriteInt16LittleEndian(frame.AsSpan(sampleNo * 2, 2), sample);
    }
    segmenter.ProcessFrame(frame, now.AddMilliseconds((25 + frameNo) * 20));
}
for (var i = 0; i < 60; i++) segmenter.ProcessFrame(new byte[SpeechSegmenter.FrameBytes], now.AddMilliseconds((75 + i) * 20));
Require(result is not null, "Речевой фрагмент не сформирован");
var captured = result!;
Require(captured.WavBytes.Length > 44, "Речевой WAV пуст");
Require(captured.DurationSeconds >= 1, "Неверная длительность фрагмента");

Require(CallMindClient.NormalizeServerUrl("https://skmed.callmind.ru/") == "https://skmed.callmind.ru", "URL не нормализован");
var unsafeRejected = false;
try { CallMindClient.NormalizeServerUrl("http://example.com"); } catch (ApiException) { unsafeRejected = true; }
Require(unsafeRejected, "Незащищённый внешний HTTP должен отклоняться");

var secret = "cmic.test.secret";
Require(SettingsStore.UnprotectToken(SettingsStore.ProtectToken(secret)) == secret, "DPAPI не восстановил токен");

Console.WriteLine("CallSpeech self-test: OK");

