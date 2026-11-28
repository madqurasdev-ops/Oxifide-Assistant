using Avalonia;
using Avalonia.Headless;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Host.Services;
using VoiceAssistant.Host.ViewModels;

[assembly: AvaloniaTestApplication(typeof(VoiceAssistant.Host.Tests.TestAppBuilder))]

namespace VoiceAssistant.Host.Tests;

public static class TestAppBuilder
{
    // Real App (tokens, control themes, fonts) with Skia rendering so frames can be captured.
    public static AppBuilder BuildAvaloniaApp() => AppBuilder.Configure<App>()
        .UseSkia()
        .UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false })
        .WithInterFont();
}

public sealed class FakeMemory : IMemoryActions
{
    public MemoryStats? Stats { get; set; }
    public int ForgetCalls, ClearCalls;
    public Task<MemoryStats?> GetStatsAsync(CancellationToken ct = default) => Task.FromResult(Stats);
    public Task<bool> ForgetLastAsync(CancellationToken ct = default) { ForgetCalls++; return Task.FromResult(false); }
    public Task<bool> ClearAllAsync(CancellationToken ct = default) { ClearCalls++; return Task.FromResult(false); }
}

public sealed class FakeBrain(params ProviderKeyStatus[] keys) : IBrainStatus
{
    public List<IReadOnlyList<string>> Orders { get; } = [];
    public Task<IReadOnlyList<ProviderKeyStatus>> GetKeyStatusAsync(CancellationToken ct = default) =>
        Task.FromResult<IReadOnlyList<ProviderKeyStatus>>(keys);
    public Task SetProviderOrderAsync(IReadOnlyList<string> order, CancellationToken ct = default)
    {
        Orders.Add(order);
        return Task.CompletedTask;
    }
}

/// <summary>Module registry whose processes are never started (commands do not exist).</summary>
public static class Fixtures
{
    public static ModuleManager Modules()
    {
        var dir = Directory.CreateTempSubdirectory("va-ui-");
        var path = Path.Combine(dir.FullName, "modules.json");
        File.WriteAllText(path, """
        { "modules": [
          { "name": "voice", "displayName": "Голос", "command": "/nonexistent/python" },
          { "name": "personality", "displayName": "Личность", "command": "/nonexistent/python" },
          { "name": "brain", "displayName": "Мозги", "command": "/nonexistent/python" },
          { "name": "memory", "displayName": "Память", "command": "/nonexistent/python" }
        ] }
        """);
        return new ModuleManager(ModuleRegistry.Load(path));
    }

    public static string TempSettingsPath() =>
        Path.Combine(Directory.CreateTempSubdirectory("va-settings-").FullName, "settings.json");

    public static MainViewModel MainVm(out FakeMemory memory, out FakeBrain brain, out ModuleManager modules,
        ProviderKeyStatus[]? keys = null)
    {
        modules = Modules();
        keys ??= [new("nvidia", true), new("gemini", false), new("openrouter", true)];
        memory = new FakeMemory();
        brain = new FakeBrain(keys);
        var settings = new SettingsViewModel(new SettingsStore(TempSettingsPath()), new HostSettings(), memory, keys);
        return new MainViewModel(modules, new AssistantPipeline(modules), settings, brain, runWakeLoop: false);
    }
}
