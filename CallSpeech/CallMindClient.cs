using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;

namespace CallSpeech;

public sealed class CallMindClient : IDisposable
{
    public const string AppVersion = "1.1.0";
    private readonly HttpClient _http;
    private readonly JsonSerializerOptions _json = new() { PropertyNameCaseInsensitive = true };
    private string _serverUrl = "";
    private string _token = "";

    public CallMindClient()
    {
        var handler = new HttpClientHandler { UseProxy = false, AutomaticDecompression = DecompressionMethods.All };
        _http = new HttpClient(handler) { Timeout = TimeSpan.FromMinutes(3) };
        _http.DefaultRequestHeaders.UserAgent.ParseAdd($"CallSpeech/{AppVersion}");
    }

    public void Configure(string serverUrl, string token)
    {
        _serverUrl = NormalizeServerUrl(serverUrl);
        _token = token.Trim();
    }

    public static string NormalizeServerUrl(string value)
    {
        value = (value ?? "").Trim().TrimEnd('/');
        if (!Uri.TryCreate(value, UriKind.Absolute, out var uri)) throw new ApiException("Укажите корректный адрес CallMind");
        var loopback = uri.IsLoopback;
        if (!string.Equals(uri.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase) &&
            !(loopback && string.Equals(uri.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase)))
            throw new ApiException("Адрес CallMind должен использовать HTTPS");
        if (!string.IsNullOrEmpty(uri.UserInfo) || !string.IsNullOrEmpty(uri.Query) || !string.IsNullOrEmpty(uri.Fragment))
            throw new ApiException("В адресе CallMind не должно быть логина, параметров или фрагмента");
        return value;
    }

    public async Task<ActivationResponse> ActivateAsync(string serverUrl, string code, string deviceId, CancellationToken ct)
    {
        _serverUrl = NormalizeServerUrl(serverUrl);
        using var request = new HttpRequestMessage(HttpMethod.Post, Url("/api/microphones/v1/activate"));
        request.Content = JsonContent(new { activation_code = code.Trim().ToUpperInvariant(), device_id = deviceId, app_version = AppVersion });
        using var response = await _http.SendAsync(request, ct);
        return await ReadAsync<ActivationResponse>(response, ct);
    }

    public async Task<DeviceConfigResponse> GetConfigAsync(CancellationToken ct)
    {
        using var request = Authorized(HttpMethod.Get, "/api/microphones/v1/config");
        using var response = await _http.SendAsync(request, ct);
        return await ReadAsync<DeviceConfigResponse>(response, ct);
    }

    public async Task HeartbeatAsync(CancellationToken ct)
    {
        using var request = Authorized(HttpMethod.Post, "/api/microphones/v1/heartbeat");
        request.Content = JsonContent(new { app_version = AppVersion });
        using var response = await _http.SendAsync(request, ct);
        await EnsureSuccessAsync(response, ct);
    }

    public async Task UploadAsync(QueueItem item, string audioPath, CancellationToken ct)
    {
        using var request = Authorized(HttpMethod.Post, "/api/microphones/v1/recordings");
        using var form = new MultipartFormDataContent();
        form.Add(new StringContent(item.ExternalId), "external_id");
        form.Add(new StringContent(item.StartedAt.UtcDateTime.ToString("O")), "started_at");
        form.Add(new StringContent(item.DurationSeconds.ToString()), "duration");
        var stream = File.OpenRead(audioPath);
        var audio = new StreamContent(stream);
        audio.Headers.ContentType = new MediaTypeHeaderValue("audio/wav");
        form.Add(audio, "audio", Path.GetFileName(audioPath));
        request.Content = form;
        using var response = await _http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, ct);
        await EnsureSuccessAsync(response, ct);
    }

    private HttpRequestMessage Authorized(HttpMethod method, string path)
    {
        if (string.IsNullOrWhiteSpace(_token)) throw new ApiException("Точка CallSpeech не подключена", 401);
        var request = new HttpRequestMessage(method, Url(path));
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _token);
        return request;
    }

    private Uri Url(string path) => new(_serverUrl + path, UriKind.Absolute);
    private static StringContent JsonContent(object value) => new(
        JsonSerializer.Serialize(value), Encoding.UTF8, "application/json");

    private async Task<T> ReadAsync<T>(HttpResponseMessage response, CancellationToken ct)
    {
        await EnsureSuccessAsync(response, ct);
        await using var stream = await response.Content.ReadAsStreamAsync(ct);
        return await JsonSerializer.DeserializeAsync<T>(stream, _json, ct) ?? throw new ApiException("CallMind вернул пустой ответ");
    }

    private static async Task EnsureSuccessAsync(HttpResponseMessage response, CancellationToken ct)
    {
        if (response.IsSuccessStatusCode) return;
        var message = $"CallMind ответил: {(int)response.StatusCode}";
        try
        {
            var text = await response.Content.ReadAsStringAsync(ct);
            using var doc = JsonDocument.Parse(text);
            if (doc.RootElement.TryGetProperty("detail", out var detail)) message = detail.GetString() ?? message;
        }
        catch { }
        throw new ApiException(message, (int)response.StatusCode);
    }

    public void Dispose() => _http.Dispose();
}

