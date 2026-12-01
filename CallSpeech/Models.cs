using System.Text.Json.Serialization;

namespace CallSpeech;

public sealed class AppSettings
{
    public string ServerUrl { get; set; } = "https://skmed.callmind.ru";
    public string ProtectedToken { get; set; } = "";
    public string DeviceId { get; set; } = Guid.NewGuid().ToString("D");
    public string PointName { get; set; } = "";
    public int MicrophoneDeviceNumber { get; set; } = -1;
    public bool AutoStart { get; set; }
    public bool StartRecordingOnLaunch { get; set; }
}

public sealed class QueueItem
{
    public string ExternalId { get; set; } = "";
    public string AudioFile { get; set; } = "";
    public DateTimeOffset StartedAt { get; set; }
    public int DurationSeconds { get; set; }
    public int Attempts { get; set; }
    public DateTimeOffset NextAttemptAt { get; set; }
    public string LastError { get; set; } = "";
}

public sealed record AudioSegment(byte[] WavBytes, DateTimeOffset StartedAt, int DurationSeconds);
public sealed record MicrophoneDevice(int Number, string Name)
{
    public override string ToString() => Name;
}

public sealed class ActivationResponse
{
    [JsonPropertyName("token")] public string Token { get; set; } = "";
    [JsonPropertyName("point")] public PointInfo Point { get; set; } = new();
}

public sealed class PointInfo
{
    [JsonPropertyName("id")] public int Id { get; set; }
    [JsonPropertyName("name")] public string Name { get; set; } = "";
}

public sealed class DeviceConfigResponse
{
    [JsonPropertyName("point")] public PointInfo Point { get; set; } = new();
    [JsonPropertyName("max_upload_bytes")] public long MaxUploadBytes { get; set; }
    [JsonPropertyName("speech_end_silence_seconds")] public double SpeechEndSilenceSeconds { get; set; } = 4;
    [JsonPropertyName("conversation_gap_seconds")] public int ConversationGapSeconds { get; set; } = 20;
}

public sealed class ApiException(string message, int statusCode = 0) : Exception(message)
{
    public int StatusCode { get; } = statusCode;
    public bool IsUnauthorized => StatusCode is 401 or 403;
}

