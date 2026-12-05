using System.Globalization;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace VoiceAssistant.Host.Services;

/// <summary>User-facing host settings (Mainframe → «Настройки»), persisted as settings.json in the user profile.</summary>
public sealed class HostSettings
{
    public static readonly string[] SttModels = ["tiny", "base", "small"];
    public static readonly string[] TtsEngines = ["piper", "xtts"];
    public static readonly string[] BrainProviders = ["nvidia", "gemini", "openrouter"];
    /// <summary>va_music.config.BACKENDS (VA_MUSIC_BACKEND).</summary>
    public static readonly string[] MusicBackends = ["auto", "dotyfi", "smtc", "keys", "stub"];
    public const string DefaultDotyfiAppIds = "dotify,dotyfi";

    public string SttModel { get; set; } = "base";
    public string TtsEngine { get; set; } = "piper";
    public double WakeThreshold { get; set; } = 0.50;
    /// <summary>Always-on wake-word at launch (env VA_WAKE_WORD_ENABLED overrides the saved file).</summary>
    public bool WakeWordEnabled { get; set; } = true;
    /// <summary>Speak the assistant's replies (persisted with the rest of settings.json).</summary>
    public bool SpeakReplies { get; set; } = true;
    /// <summary>Load/validation messages; not persisted.</summary>
    [JsonIgnore]
    public List<string> Warnings { get; set; } = [];
    /// <summary>null = pick by key presence (NVIDIA if its key is set, else first provider with a key).</summary>
    public string? BrainProvider { get; set; }
    /// <summary>Local Ollama provider in the Brain (env BRAIN_OLLAMA).</summary>
    public bool BrainOllama { get; set; }
    /// <summary>Time/date/timer/calculator answered without an LLM (env BRAIN_LOCAL_SKILLS).</summary>
    public bool BrainLocalSkills { get; set; } = true;
    /// <summary>Music integration (module music): pause the player while the assistant speaks. On by default; ducking only
    /// acts when a player is actually playing.</summary>
    public bool MusicEnabled { get; set; } = true;
    /// <summary>Saved only: the music contract has no volume tool yet.</summary>
    public int MusicVolume { get; set; } = 70;
    /// <summary>Player backend (env VA_MUSIC_BACKEND): auto | dotyfi | smtc | keys | stub.</summary>
    public string MusicBackend { get; set; } = "auto";
    /// <summary>Comma-separated substrings of DotyFi's SMTC app id (env VA_MUSIC_DOTYFI_APP_IDS); empty = default.</summary>
    public string MusicDotyfiAppIds { get; set; } = "";
    /// <summary>v1 pill window; it will be removed later, so it has no UI toggle.</summary>
    public bool ShowPill { get; set; } = true;

    public HostSettings Normalized()
    {
        var s = (HostSettings)MemberwiseClone();
        const string sttWarn = "Неизвестная модель Whisper";
        s.Warnings = [.. Warnings.Where(w => !w.StartsWith(sttWarn, StringComparison.Ordinal))];
        if (!SttModels.Contains(s.SttModel))
        {
            s.Warnings.Add($"{sttWarn} «{s.SttModel}», используется base.");
            s.SttModel = "base";
        }
        s.TtsEngine = NormalizeTtsEngine(s.TtsEngine) ?? "piper";
        s.WakeThreshold = Math.Round(Math.Clamp(s.WakeThreshold, 0.10, 0.90) / 0.05) * 0.05;
        s.BrainProvider = BrainProviders.Contains(s.BrainProvider) ? s.BrainProvider : null;
        s.MusicVolume = Math.Clamp(s.MusicVolume, 0, 100);
        s.MusicBackend = NormalizeMusicBackend(s.MusicBackend) ?? "auto";
        s.MusicDotyfiAppIds = (s.MusicDotyfiAppIds ?? "").Trim();
        return s;
    }

    /// <summary>Same aliases as va_voice.config.normalize_tts_engine; null when the engine is not offered in the UI.</summary>
    public static string? NormalizeTtsEngine(string? value) => value?.Trim().ToLowerInvariant() switch
    {
        "piper" or "piper-tts" => "piper",
        "xtts" or "xtts-v2" or "xtts_v2" or "xttsv2" or "coqui" => "xtts",
        _ => null,
    };

    /// <summary>Same aliases as va_music.config.normalize_backend; null when unknown.</summary>
    public static string? NormalizeMusicBackend(string? value)
    {
        var v = value?.Trim().ToLowerInvariant() switch
        {
            null or "" => "auto",
            "dotify" or "doty" => "dotyfi",
            "media_keys" or "mediakeys" => "keys",
            "none" => "stub",
            var x => x,
        };
        return MusicBackends.Contains(v) ? v : null;
    }

    /// <summary>
    /// Environment passed to module processes (ModuleManager extraEnv). Keys:
    /// voice: VA_STT_MODEL, VA_TTS_ENGINE; voice-wake: VA_WAKE_THRESHOLD; brain: BRAIN_PROVIDER_ORDER, BRAIN_OLLAMA, BRAIN_LOCAL_SKILLS;
    /// music: VA_MUSIC_ENABLED, VA_MUSIC_VOLUME, VA_MUSIC_BACKEND, VA_MUSIC_DOTYFI_APP_IDS.
    /// </summary>
    public IReadOnlyDictionary<string, string> ToModuleEnv(string effectiveProvider)
    {
        var order = new[] { effectiveProvider }.Concat(BrainProviders.Where(p => p != effectiveProvider));
        return new Dictionary<string, string>
        {
            [EnvKeys.SttModel] = SttModel,
            [EnvKeys.TtsEngine] = TtsEngine,
            [EnvKeys.WakeThreshold] = WakeThreshold.ToString("0.00", CultureInfo.InvariantCulture),
            [EnvKeys.BrainProviderOrder] = string.Join(",", order),
            [EnvKeys.BrainOllama] = BrainOllama ? "1" : "0",
            [EnvKeys.BrainLocalSkills] = BrainLocalSkills ? "1" : "0",
            [EnvKeys.MusicEnabled] = MusicEnabled ? "1" : "0",
            [EnvKeys.MusicVolume] = MusicVolume.ToString(CultureInfo.InvariantCulture),
            [EnvKeys.MusicBackend] = MusicBackend,
            [EnvKeys.MusicDotyfiAppIds] = string.IsNullOrWhiteSpace(MusicDotyfiAppIds) ? DefaultDotyfiAppIds : MusicDotyfiAppIds,
        };
    }
}

public static class EnvKeys
{
    public const string SttModel = "VA_STT_MODEL";
    public const string TtsEngine = "VA_TTS_ENGINE";
    public const string WakeThreshold = "VA_WAKE_THRESHOLD";
    public const string WakeWordEnabled = "VA_WAKE_WORD_ENABLED";
    public const string BrainProviderOrder = "BRAIN_PROVIDER_ORDER";
    public const string BrainOllama = "BRAIN_OLLAMA";
    public const string BrainLocalSkills = "BRAIN_LOCAL_SKILLS";
    public const string MusicEnabled = "VA_MUSIC_ENABLED";
    public const string MusicVolume = "VA_MUSIC_VOLUME";
    public const string MusicBackend = "VA_MUSIC_BACKEND";
    public const string MusicDotyfiAppIds = "VA_MUSIC_DOTYFI_APP_IDS";

    public static readonly IReadOnlyDictionary<string, string> ProviderKeys = new Dictionary<string, string>
    {
        ["nvidia"] = "NVIDIA_API_KEY",
        ["gemini"] = "GEMINI_API_KEY",
        ["openrouter"] = "OPENROUTER_API_KEY",
    };
}

/// <summary>Loads/saves <see cref="HostSettings"/>. Path: VA_SETTINGS_PATH, else the per-user config dir.</summary>
public sealed class SettingsStore(string path)
{
    private static readonly JsonSerializerOptions Json = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        DefaultIgnoreCondition = JsonIgnoreCondition.Never,
        ReadCommentHandling = JsonCommentHandling.Skip,
        AllowTrailingCommas = true,
    };

    public string Path { get; } = path;

    public static string DefaultPath()
    {
        if (Environment.GetEnvironmentVariable("VA_SETTINGS_PATH") is { Length: > 0 } p) return p;
        var dir = OperatingSystem.IsWindows()
            ? System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VoiceAssistant")
            : System.IO.Path.Combine(Environment.GetEnvironmentVariable("XDG_CONFIG_HOME") is { Length: > 0 } x
                ? x : System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config"), "voice-assistant");
        return System.IO.Path.Combine(dir, "settings.json");
    }

    public bool Exists => File.Exists(Path);

    /// <summary>Reads settings; when there is no file yet, seeds STT/TTS from the .env values so existing setups keep working.</summary>
    public HostSettings Load(IReadOnlyDictionary<string, string>? env = null)
    {
        HostSettings s;
        var fromFile = false;
        try
        {
            if (File.Exists(Path))
            {
                s = JsonSerializer.Deserialize<HostSettings>(File.ReadAllText(Path), Json) ?? new HostSettings();
                fromFile = true;
            }
            else
                s = new HostSettings();
        }
        catch (Exception ex) when (ex is JsonException or IOException or UnauthorizedAccessException)
        {
            // A broken settings file must not keep the host from starting: fall back to defaults.
            s = new HostSettings();
            s.Warnings.Add("Файл настроек повреждён, используются значения по умолчанию.");
        }
        if (env != null)
        {
            if (!fromFile)
            {
                if (env.TryGetValue(EnvKeys.SttModel, out var stt)) s.SttModel = stt.Trim().ToLowerInvariant();
                if (env.TryGetValue(EnvKeys.TtsEngine, out var tts) && HostSettings.NormalizeTtsEngine(tts) is { } engine) s.TtsEngine = engine;
                if (env.TryGetValue(EnvKeys.BrainOllama, out var ol)) s.BrainOllama = Flag(ol, false);
                if (env.TryGetValue(EnvKeys.BrainLocalSkills, out var ls)) s.BrainLocalSkills = Flag(ls, true);
                if (env.TryGetValue(EnvKeys.MusicBackend, out var mb) && HostSettings.NormalizeMusicBackend(mb) is { } backend) s.MusicBackend = backend;
                if (env.TryGetValue(EnvKeys.MusicDotyfiAppIds, out var ids)) s.MusicDotyfiAppIds = ids.Trim();
            }
            // Wake-word can be forced from the environment even when settings.json already exists.
            if (env.TryGetValue(EnvKeys.WakeWordEnabled, out var wake) && !string.IsNullOrWhiteSpace(wake))
                s.WakeWordEnabled = Flag(wake, true);
        }
        return s.Normalized();
    }

    /// <summary>Same parsing as va_brain.config._env_flag.</summary>
    private static bool Flag(string v, bool fallback) =>
        string.IsNullOrWhiteSpace(v) ? fallback : v.Trim().ToLowerInvariant() is not ("0" or "false" or "no" or "off");

    public void Save(HostSettings settings)
    {
        Directory.CreateDirectory(System.IO.Path.GetDirectoryName(System.IO.Path.GetFullPath(Path))!);
        var tmp = Path + ".tmp";
        File.WriteAllText(tmp, JsonSerializer.Serialize(settings.Normalized(), Json));
        File.Move(tmp, Path, overwrite: true);
    }
}
