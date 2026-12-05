using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using Xunit;

namespace VoiceAssistant.Core.Tests;

/// <summary>Pipeline reads PipelineOptions.WakeWordEnabled at start: wake → voice/vad → transcribe(utterance_id) → turn → re-arm.</summary>
public sealed class WakeAutostartTests : IAsyncLifetime
{
    private readonly TestModules _t = new();
    private ModuleManager _mm = null!;

    public Task InitializeAsync()
    {
        TestModules.RequireVenvs(ModuleNames.Personality, ModuleNames.Memory);
        _mm = new ModuleManager(TestModules.Registry(
            Fixture(WakeModule.Name, "fake_voice_wake.py", idle: 1),
            _t.Fake(ModuleNames.Voice),
            _t.Fake(ModuleNames.Brain),
            _t.Real(ModuleNames.Memory),
            _t.Real(ModuleNames.Personality)),
            extraEnv: new Dictionary<string, string> { ["VA_IDLE_TIMEOUT_OVERRIDE_SEC"] = "1" });
        return Task.CompletedTask;
    }

    private static ModuleDefinition Fixture(string name, string script, int idle = 300) => new()
    {
        Name = name,
        Command = TestModules.FakePython,
        Args = [Path.Combine(AppContext.BaseDirectory, "fixtures", script)],
        WorkingDirectory = AppContext.BaseDirectory,
        IdleTimeoutSeconds = idle,
    };

    public async Task DisposeAsync()
    {
        await _mm.DisposeAsync();
        _t.Dispose();
    }

    [Fact]
    public async Task Wake_starts_by_itself_and_rearms_after_turn()
    {
        var pipeline = new AssistantPipeline(_mm, new PipelineOptions()); // WakeWordEnabled defaults to true
        var lines = new List<ChatLine>();
        var done = new TaskCompletionSource();
        pipeline.LineAdded += l => { lock (lines) lines.Add(l); if (l.Role == "assistant") done.TrySetResult(); };
        var errors = new List<string>();
        pipeline.ErrorOccurred += errors.Add;

        Assert.True(pipeline.UsesWakeProcess);
        await pipeline.StartAsync();
        Assert.True(pipeline.WakeActive);
        await done.Task.WaitAsync(TimeSpan.FromSeconds(60));
        Assert.Equal("включи музыку", lines.First(l => l.Role == "user").Text);

        // Re-armed after the turn (2nd wake.set_enabled(true)); never idle-killed while wake is on (idle = 1 s).
        await TestModules.WaitUntil(async () => (await _mm.CallAsync(WakeModule.Name, WakeModule.Status, null, TimeSpan.FromSeconds(10)))
            .Structured!.Value.GetProperty("arms").GetInt32() >= 2);
        await Task.Delay(2500);
        Assert.Equal(ModuleState.Running, _mm.GetStatuses().Single(s => s.Name == WakeModule.Name).State);
        Assert.Empty(errors);

        await pipeline.SetWakeEnabledAsync(false);
        Assert.False(pipeline.WakeActive);
        Assert.False(pipeline.Options.WakeWordEnabled);
        await TestModules.WaitUntil(
            () => _mm.GetStatuses().Single(s => s.Name == WakeModule.Name).State == ModuleState.Stopped, seconds: 15);
    }

    [Fact]
    public async Task Wake_disabled_by_settings_does_not_start()
    {
        var pipeline = new AssistantPipeline(_mm, new PipelineOptions { WakeWordEnabled = false });
        await pipeline.StartAsync();
        Assert.False(pipeline.WakeActive);
        await Task.Delay(500);
        Assert.Equal(ModuleState.Stopped, _mm.GetStatuses().Single(s => s.Name == WakeModule.Name).State);
    }
}
