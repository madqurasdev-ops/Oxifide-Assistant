using Avalonia.Headless.XUnit;
using Avalonia.Threading;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Host.Services;
using VoiceAssistant.Host.ViewModels;
using Xunit;

namespace VoiceAssistant.Host.Tests;

/// <summary>
/// voice/error {code: no_microphone} (va_voice / fake_voice "coded") sets the same MicUnavailable flag as the
/// host-ui-v3 P0 state. Muting keeps the flag (error tray icon, banner hidden); a successful listen.start clears it.
/// </summary>
public sealed class VoiceErrorTrayTests : IAsyncLifetime
{
    private readonly string _dir = Directory.CreateTempSubdirectory("va-mic-").FullName;
    private ModuleManager? _mm;
    private MainViewModel? _vm;

    private static string RepoRoot()
    {
        for (var d = new DirectoryInfo(AppContext.BaseDirectory); d != null; d = d.Parent)
            if (Directory.Exists(Path.Combine(d.FullName, "modules")) && Directory.Exists(Path.Combine(d.FullName, "host")))
                return d.FullName;
        throw new DirectoryNotFoundException("repo root");
    }

    public Task InitializeAsync() => Task.CompletedTask;

    public async Task DisposeAsync()
    {
        _vm?.Dispose();
        if (_mm != null) await _mm.DisposeAsync();
        try { Directory.Delete(_dir, true); } catch { /* ignore */ }
    }

    private static async Task Until(Func<bool> cond, int seconds, string what)
    {
        var end = DateTime.UtcNow.AddSeconds(seconds);
        while (!cond())
        {
            Dispatcher.UIThread.RunJobs();
            if (DateTime.UtcNow > end) throw new TimeoutException(what);
            await Task.Delay(50);
        }
        Dispatcher.UIThread.RunJobs();
    }

    [AvaloniaFact]
    public async Task Voice_error_no_microphone_with_muted_mic_keeps_the_flag_and_error_icon_banner_hidden_until_listen_opens()
    {
        var repo = RepoRoot();
        var py = Path.Combine(repo, "modules", "personality", ".venv",
            OperatingSystem.IsWindows() ? "Scripts\\python.exe" : "bin/python");
        var fixture = Path.Combine(repo, "host", "tests", "VoiceAssistant.Core.Tests", "fixtures", "fake_voice.py");
        if (!File.Exists(py))
            throw new InvalidOperationException($"{py} not found: run scripts/setup_dev.sh (CI does this before dotnet test).");
        var micFile = Path.Combine(_dir, "mic.txt");
        await File.WriteAllTextAsync(micFile, "coded"); // voice/error {code: no_microphone} + coded ToolError

        _mm = new ModuleManager(new ModuleRegistry
        {
            IdleCheckIntervalSeconds = 1,
            Modules =
            [
                new ModuleDefinition
                {
                    Name = ModuleNames.Voice, Command = py, Args = [fixture], WorkingDirectory = _dir,
                    Env = new() { ["FAKE_MIC_FILE"] = micFile },
                },
                new ModuleDefinition { Name = ModuleNames.Personality, Command = "/nonexistent/python" },
                new ModuleDefinition { Name = ModuleNames.Brain, Command = "/nonexistent/python" },
                new ModuleDefinition { Name = ModuleNames.Memory, Command = "/nonexistent/python" },
            ],
        });
        var keys = new ProviderKeyStatus[] { new("nvidia", true), new("gemini", false), new("openrouter", true) };
        var settings = new SettingsViewModel(new SettingsStore(Fixtures.TempSettingsPath()), new HostSettings(),
            new FakeMemory(), keys);
        var pipeline = new AssistantPipeline(_mm);
        _vm = new MainViewModel(_mm, pipeline, settings, new FakeBrain(keys), runWakeLoop: true);

        await Until(() => _vm.MicUnavailable, 20, "voice/error no_microphone should set MicUnavailable");
        Assert.True(_vm.MicEnabled);
        Assert.True(_vm.IsNoMicBanner);
        Assert.Equal(TrayIconKind.Error, _vm.TrayIcon);

        _vm.MicEnabled = false; // muted: the wake loop stops, the flag must stay (error > muted, banner hidden)
        Dispatcher.UIThread.RunJobs();
        Assert.True(_vm.MicUnavailable);
        Assert.False(_vm.IsNoMicBanner);
        Assert.False(_vm.ShowMicErrorDot);
        Assert.Equal(TrayIconKind.Error, _vm.TrayIcon);
        Assert.Equal("Артём · нет микрофона", _vm.TrayToolTip);

        await File.WriteAllTextAsync(micFile, "ok");
        _vm.MicEnabled = true; // loop retries; listen.start opens (blocks on wake) → 1.5 s probe / success clears the flag
        await Until(() => !_vm.MicUnavailable, 15, "successful listen.start should clear MicUnavailable");
        Assert.True(_vm.MicEnabled);
        Assert.False(_vm.IsNoMicBanner);
        Assert.Equal(TrayIconKind.Normal, _vm.TrayIcon);
    }
}
