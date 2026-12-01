using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace CallSpeech;

public sealed class SettingsStore
{
    private static readonly byte[] Entropy = Encoding.UTF8.GetBytes("CallSpeech.DeviceToken.v1");
    private readonly JsonSerializerOptions _json = new() { WriteIndented = true };

    public string DataDirectory { get; } = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CallSpeech");
    public string QueueDirectory => Path.Combine(DataDirectory, "Queue");
    private string SettingsPath => Path.Combine(DataDirectory, "settings.json");

    public SettingsStore()
    {
        Directory.CreateDirectory(DataDirectory);
        Directory.CreateDirectory(QueueDirectory);
    }

    public AppSettings Load()
    {
        try
        {
            if (!File.Exists(SettingsPath)) return new AppSettings();
            return JsonSerializer.Deserialize<AppSettings>(File.ReadAllText(SettingsPath), _json) ?? new AppSettings();
        }
        catch
        {
            return new AppSettings();
        }
    }

    public void Save(AppSettings settings)
    {
        Directory.CreateDirectory(DataDirectory);
        var temp = SettingsPath + ".tmp";
        File.WriteAllText(temp, JsonSerializer.Serialize(settings, _json), new UTF8Encoding(false));
        File.Move(temp, SettingsPath, true);
    }

    public static string ProtectToken(string token)
    {
        if (string.IsNullOrWhiteSpace(token)) return "";
        var encrypted = ProtectedData.Protect(Encoding.UTF8.GetBytes(token), Entropy, DataProtectionScope.CurrentUser);
        return Convert.ToBase64String(encrypted);
    }

    public static string UnprotectToken(string protectedToken)
    {
        if (string.IsNullOrWhiteSpace(protectedToken)) return "";
        try
        {
            var clear = ProtectedData.Unprotect(Convert.FromBase64String(protectedToken), Entropy, DataProtectionScope.CurrentUser);
            return Encoding.UTF8.GetString(clear);
        }
        catch
        {
            return "";
        }
    }
}
