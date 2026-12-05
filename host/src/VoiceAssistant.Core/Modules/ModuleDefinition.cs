using System.Text.Json;

namespace VoiceAssistant.Core.Modules;

/// <summary>One entry of host/modules.json.</summary>
public sealed class ModuleDefinition
{
    public required string Name { get; init; }
    public string? DisplayName { get; init; }
    /// <summary>Relative to the modules.json directory.</summary>
    public string WorkingDirectory { get; init; } = ".";
    public required string Command { get; init; }
    public string? CommandWindows { get; init; }
    public List<string> Args { get; init; } = [];
    public Dictionary<string, string> Env { get; init; } = [];
    /// <summary>Kill the process after this many idle seconds; 0 = never.</summary>
    public int IdleTimeoutSeconds { get; set; } = 300;
    public bool Autostart { get; init; }
    /// <summary>Never idle-kill (e.g. Voice while always-on wake word is enabled).</summary>
    public bool KeepAlive { get; set; }
    public bool RestartOnCrash { get; init; } = true;
    public int StartupTimeoutSeconds { get; init; } = 30;
}

public sealed class ModuleRegistry
{
    public int IdleCheckIntervalSeconds { get; set; } = 5;
    /// <summary>ARCHITECTURE §5.2: MCP ping of every running module this often; 0 = off.</summary>
    public int HealthCheckIntervalSeconds { get; init; } = 10;
    public int HealthCheckTimeoutSeconds { get; init; } = 5;
    /// <summary>Consecutive failed pings before the module is killed (and restarted if it must stay up).</summary>
    public int HealthFailuresBeforeRestart { get; init; } = 3;
    /// <summary>§5.2 restart policy: backoff 1 s, 2 s, 4 s … capped; at most MaxRestarts within RestartWindowSeconds.</summary>
    public int RestartBackoffMaxSeconds { get; init; } = 30;
    public int MaxRestarts { get; init; } = 3;
    public int RestartWindowSeconds { get; init; } = 300;
    public List<ModuleDefinition> Modules { get; init; } = [];

    /// <summary>Directory of modules.json; relative paths are resolved against it.</summary>
    public string BaseDirectory { get; private set; } = ".";

    public ModuleDefinition Get(string name) =>
        Modules.FirstOrDefault(m => m.Name == name) ?? throw new UnknownModuleException($"Unknown module '{name}'");

    public static ModuleRegistry Load(string path)
    {
        var options = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            ReadCommentHandling = JsonCommentHandling.Skip,
            AllowTrailingCommas = true,
        };
        var registry = JsonSerializer.Deserialize<ModuleRegistry>(File.ReadAllText(path), options)
                       ?? throw new InvalidDataException($"Empty module registry: {path}");
        registry.BaseDirectory = Path.GetDirectoryName(Path.GetFullPath(path))!;
        registry.ApplyIdleOverride(Environment.GetEnvironmentVariable(IdleOverrideEnv));
        return registry;
    }

    /// <summary>E2E/manual tests: short idle unload without editing modules.json (e.g. VA_IDLE_TIMEOUT_OVERRIDE_SEC=10).</summary>
    public const string IdleOverrideEnv = "VA_IDLE_TIMEOUT_OVERRIDE_SEC";

    /// <summary>Positive integer → every module that idles (IdleTimeoutSeconds &gt; 0) gets this timeout and the idle check runs at
    /// least every second-ish (≤ timeout/2). Modules with 0 (never idle) stay as they are. Returns true when applied.</summary>
    public bool ApplyIdleOverride(string? value)
    {
        if (!int.TryParse(value, out var sec) || sec <= 0) return false;
        foreach (var m in Modules.Where(m => m.IdleTimeoutSeconds > 0)) m.IdleTimeoutSeconds = sec;
        IdleCheckIntervalSeconds = Math.Max(1, Math.Min(IdleCheckIntervalSeconds, sec / 2));
        return true;
    }

    /// <summary>VA_MODULES_CONFIG, else the first host/modules.json found walking up from the app directory.</summary>
    public static string FindConfigPath()
    {
        var env = Environment.GetEnvironmentVariable("VA_MODULES_CONFIG");
        if (!string.IsNullOrEmpty(env)) return env;
        for (var dir = new DirectoryInfo(AppContext.BaseDirectory); dir != null; dir = dir.Parent)
        {
            foreach (var candidate in new[] { Path.Combine(dir.FullName, "modules.json"), Path.Combine(dir.FullName, "host", "modules.json") })
                if (File.Exists(candidate)) return candidate;
        }
        throw new FileNotFoundException("modules.json not found (set VA_MODULES_CONFIG)");
    }
}

public sealed class UnknownModuleException(string message) : Exception(message);
