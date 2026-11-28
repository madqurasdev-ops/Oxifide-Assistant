using System.Diagnostics;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;

namespace VoiceAssistant.Core.Tests;

/// <summary>Registry builders for tests: real personality/memory/brain/voice modules (venvs from scripts/setup_dev.sh)
/// and the fakes in fixtures/ (fake_brain.py, fake_voice.py — run with the personality venv's python).</summary>
internal sealed class TestModules : IDisposable
{
    public static readonly string RepoRoot = FindRepoRoot();
    public string DataDir { get; } = Path.Combine(Path.GetTempPath(), "va-test-" + Guid.NewGuid().ToString("N"));
    public string VoiceLog => Path.Combine(DataDir, "fake-voice.log");

    public TestModules() => Directory.CreateDirectory(DataDir);

    public static string VenvPython(string module) => Path.Combine(RepoRoot, "modules", module, ".venv",
        OperatingSystem.IsWindows() ? "Scripts\\python.exe" : "bin/python");

    public static string FakePython => VenvPython(ModuleNames.Personality);

    private static string FindRepoRoot()
    {
        for (var d = new DirectoryInfo(AppContext.BaseDirectory); d != null; d = d.Parent)
            if (Directory.Exists(Path.Combine(d.FullName, "modules")) && Directory.Exists(Path.Combine(d.FullName, "host")))
                return d.FullName;
        throw new DirectoryNotFoundException("repo root");
    }

    /// <summary>Fail fast with an actionable message instead of an obscure process-start error.</summary>
    public static void RequireVenvs(params string[] modules)
    {
        var missing = modules.Where(m => !File.Exists(VenvPython(m))).ToList();
        if (missing.Count > 0)
            throw new InvalidOperationException(
                $"Host integration tests need module venvs: {string.Join(", ", missing.Select(VenvPython))} not found. " +
                "Run scripts/setup_dev.sh (Linux/macOS) or scripts\\setup.ps1 -Dev (Windows) — CI does this before `dotnet test`.");
    }

    public ModuleDefinition Real(string module, int idle = 300, Dictionary<string, string>? env = null) => new()
    {
        Name = module, Command = VenvPython(module), Args = ["-m", $"va_{module}"],
        WorkingDirectory = Path.Combine(RepoRoot, "modules", module),
        Env = new Dictionary<string, string>(env ?? []) { ["VA_DATA_DIR"] = DataDir }, IdleTimeoutSeconds = idle,
    };

    public ModuleDefinition Fake(string module, int idle = 300, Dictionary<string, string>? env = null) => new()
    {
        Name = module, Command = FakePython,
        Args = [Path.Combine(AppContext.BaseDirectory, "fixtures", $"fake_{module}.py")],
        WorkingDirectory = AppContext.BaseDirectory, IdleTimeoutSeconds = idle,
        Env = new Dictionary<string, string>(env ?? []) { ["FAKE_VOICE_JSONL"] = VoiceLog },
    };

    public static ModuleRegistry Registry(params ModuleDefinition[] modules) => new()
    {
        IdleCheckIntervalSeconds = 1,
        HealthCheckIntervalSeconds = 0, // health tests enable it explicitly
        Modules = [.. modules],
    };

    public List<string> VoiceCalls() => File.Exists(VoiceLog)
        ? File.ReadAllLines(VoiceLog).Where(l => l.Length > 0).ToList()
        : [];

    public static async Task WaitUntil(Func<Task<bool>> condition, int seconds = 15, string what = "condition")
    {
        var sw = Stopwatch.StartNew();
        while (sw.Elapsed < TimeSpan.FromSeconds(seconds))
        {
            if (await condition()) return;
            await Task.Delay(100);
        }
        throw new TimeoutException($"{what} not met in {seconds}s");
    }

    public static Task WaitUntil(Func<bool> condition, int seconds = 15, string what = "condition") =>
        WaitUntil(() => Task.FromResult(condition()), seconds, what);

    public static bool ProcessAlive(int pid)
    {
        try
        {
            using var p = Process.GetProcessById(pid);
            return !p.HasExited;
        }
        catch (ArgumentException)
        {
            return false;
        }
    }

    public void Dispose()
    {
        try { Directory.Delete(DataDir, true); } catch { /* ignore */ }
    }
}
