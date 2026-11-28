using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Mcp;
using VoiceAssistant.Core.Modules;
using Xunit;
using Xunit.Abstractions;

namespace VoiceAssistant.Core.Tests;

/// <summary>ARCHITECTURE §5.2 supervisor: lazy start, idle stop, KeepAlive, health-check, restart with backoff, crash-loop
/// limit, .env reload, shutdown without orphans. Uses fixtures/fake_brain.py as the supervised module.</summary>
public sealed class SupervisorTests(ITestOutputHelper output) : IAsyncLifetime
{
    private readonly TestModules _t = new();
    private ModuleManager? _mm;

    public Task InitializeAsync()
    {
        TestModules.RequireVenvs(ModuleNames.Personality);
        return Task.CompletedTask;
    }

    public async Task DisposeAsync()
    {
        if (_mm != null) await _mm.DisposeAsync();
        _t.Dispose();
    }

    private ModuleManager Create(ModuleRegistry registry, IReadOnlyDictionary<string, string>? env = null)
    {
        _mm = new ModuleManager(registry, env);
        _mm.Log += (m, line) =>
        {
            try { output.WriteLine($"{DateTime.Now:HH:mm:ss.fff} [{m}] {line}"); } catch (InvalidOperationException) { }
        };
        return _mm;
    }

    private ModuleStatus Brain => _mm!.GetStatuses().Single(s => s.Name == ModuleNames.Brain);

    private Task<McpToolResult> Echo() => _mm!.CallAsync(ModuleNames.Brain, BrainTools.Complete,
        new { messages = new[] { new ChatMessage("user", "x") } }, TimeSpan.FromSeconds(20));

    [Fact]
    public async Task Module_starts_lazily_on_first_call()
    {
        Create(TestModules.Registry(_t.Fake(ModuleNames.Brain)));
        Assert.Equal(ModuleState.Stopped, Brain.State);
        Assert.Null(Brain.ProcessId);
        await Echo();
        Assert.Equal(ModuleState.Running, Brain.State);
        Assert.NotNull(Brain.ProcessId);
    }

    [Fact]
    public async Task KeepAlive_module_is_not_idle_stopped_but_is_after_keepalive_ends()
    {
        Create(TestModules.Registry(_t.Fake(ModuleNames.Brain, idle: 1)));
        _mm!.SetKeepAlive(ModuleNames.Brain, true);
        await Echo();
        await Task.Delay(3000);
        Assert.Equal(ModuleState.Running, Brain.State);
        _mm.SetKeepAlive(ModuleNames.Brain, false);
        await TestModules.WaitUntil(() => Brain.State == ModuleState.Stopped, 10, "idle stop");
    }

    [Fact]
    public async Task Unresponsive_module_is_killed_by_health_check_and_restarted_when_it_must_stay_up()
    {
        var registry = TestModules.Registry(_t.Fake(ModuleNames.Brain));
        registry = new ModuleRegistry
        {
            IdleCheckIntervalSeconds = 1, HealthCheckIntervalSeconds = 1, HealthCheckTimeoutSeconds = 1,
            HealthFailuresBeforeRestart = 2, Modules = registry.Modules,
        };
        Create(registry);
        _mm!.SetKeepAlive(ModuleNames.Brain, true);
        await Echo();
        var pid = Brain.ProcessId!.Value;
        _ = _mm.CallAsync(ModuleNames.Brain, "freeze", new { seconds = 60 }, TimeSpan.FromSeconds(90))
            .ContinueWith(_ => { }, TaskScheduler.Default); // the event loop hangs; the call fails when the module is killed
        await TestModules.WaitUntil(() => Brain.ProcessId is { } p && p != pid && Brain.State == ModuleState.Running, 20,
            "restart after failed health-checks");
        Assert.False(TestModules.ProcessAlive(pid));
        Assert.Equal("fake", (await Echo()).As<CompleteResult>().Provider);
    }

    [Fact]
    public async Task Healthy_module_passes_health_checks()
    {
        Create(new ModuleRegistry
        {
            IdleCheckIntervalSeconds = 1, HealthCheckIntervalSeconds = 1, HealthCheckTimeoutSeconds = 2,
            Modules = [_t.Fake(ModuleNames.Brain)],
        });
        await Echo();
        var pid = Brain.ProcessId;
        await _mm!.CheckHealthAsync();
        await Task.Delay(2500);
        Assert.Equal(pid, Brain.ProcessId);
        Assert.Null(Brain.LastError);
    }

    [Fact]
    public async Task Crashed_keepalive_module_is_restarted_with_backoff()
    {
        Create(TestModules.Registry(_t.Fake(ModuleNames.Brain)));
        _mm!.SetKeepAlive(ModuleNames.Brain, true);
        await Echo();
        var pid = Brain.ProcessId;
        await Assert.ThrowsAnyAsync<McpException>(() => _mm.CallAsync(ModuleNames.Brain, "crash", null, TimeSpan.FromSeconds(20)));
        // no call needed: the supervisor restarts it by itself (first backoff step = 1 s)
        await TestModules.WaitUntil(() => Brain.State == ModuleState.Running && Brain.ProcessId != pid, 10, "auto-restart");
    }

    [Fact]
    public async Task Crash_loop_stops_auto_restart_with_an_error_for_the_ui()
    {
        Create(new ModuleRegistry
        {
            IdleCheckIntervalSeconds = 1, HealthCheckIntervalSeconds = 0, MaxRestarts = 2, RestartBackoffMaxSeconds = 1,
            Modules = [_t.Fake(ModuleNames.Brain)],
        });
        _mm!.SetKeepAlive(ModuleNames.Brain, true);
        // Crash it again every time it is up (restarted by the supervisor or lazily by our own call) until the supervisor gives up.
        // The exact number of crashes needed depends on whether the lazy call beats the 1 s backoff, so the loop is bounded, not fixed.
        for (var i = 0; i < 8 && Brain.LastError?.Contains("слишком часто") != true; i++)
        {
            await TestModules.WaitUntil(async () =>
            {
                try { await Echo(); return true; } catch (McpException) { return false; }
            }, 15, $"running before crash {i}");
            await Assert.ThrowsAnyAsync<McpException>(() => _mm.CallAsync(ModuleNames.Brain, "crash", null, TimeSpan.FromSeconds(20)));
            await Task.Delay(300);
        }
        await TestModules.WaitUntil(() => Brain.LastError?.Contains("слишком часто") == true, 10, "crash-loop error");
        await Task.Delay(2000);
        Assert.Equal(ModuleState.Crashed, Brain.State);
        // a manual/lazy call still starts it again
        Assert.Equal("fake", (await Echo()).As<CompleteResult>().Provider);
    }

    [Fact]
    public async Task Not_installed_module_fails_with_an_actionable_message()
    {
        Create(TestModules.Registry(new ModuleDefinition
        {
            Name = ModuleNames.Brain, Command = ".venv/bin/python", CommandWindows = ".venv\\Scripts\\python.exe",
            Args = ["-m", "va_brain"], WorkingDirectory = Path.Combine(_t.DataDir, "missing"),
        }));
        var ex = await Assert.ThrowsAsync<ModuleNotInstalledException>(Echo);
        Assert.Contains("setup.ps1", ex.Message);
        Assert.Equal(ModuleState.Crashed, Brain.State);
    }

    [Fact]
    public async Task Env_change_restarts_only_the_module_that_reads_it()
    {
        TestModules.RequireVenvs(ModuleNames.Memory);
        Create(TestModules.Registry(_t.Fake(ModuleNames.Brain), _t.Real(ModuleNames.Memory)),
            new Dictionary<string, string> { ["GEMINI_API_KEY"] = "old-key-123" });
        await Echo();
        await _mm!.CallAsync(ModuleNames.Memory, MemoryTools.Health, null, TimeSpan.FromSeconds(20));
        var brainPid = Brain.ProcessId;
        var memoryPid = _mm.GetStatuses().Single(s => s.Name == ModuleNames.Memory).ProcessId;

        var restarted = await _mm.UpdateEnvironmentAsync(new Dictionary<string, string> { ["GEMINI_API_KEY"] = "new-key-456" });
        Assert.Equal([ModuleNames.Brain], restarted);
        var value = (await _mm.CallAsync<System.Text.Json.JsonElement>(ModuleNames.Brain, "env", new { name = "GEMINI_API_KEY" },
            TimeSpan.FromSeconds(20))).GetProperty("value").GetString();
        Assert.Equal("new-key-456", value);
        Assert.NotEqual(brainPid, Brain.ProcessId);
        Assert.Equal(memoryPid, _mm.GetStatuses().Single(s => s.Name == ModuleNames.Memory).ProcessId);
        Assert.Empty(await _mm.UpdateEnvironmentAsync(new Dictionary<string, string> { ["GEMINI_API_KEY"] = "new-key-456" }));
    }

    [Fact]
    public async Task Shutdown_leaves_no_module_processes()
    {
        TestModules.RequireVenvs(ModuleNames.Memory);
        Create(TestModules.Registry(_t.Fake(ModuleNames.Brain), _t.Real(ModuleNames.Memory)));
        await Echo();
        await _mm!.CallAsync(ModuleNames.Memory, MemoryTools.Health, null, TimeSpan.FromSeconds(20));
        var pids = _mm.RunningProcessIds();
        Assert.Equal(2, pids.Count);
        _mm.Shutdown(TimeSpan.FromSeconds(10));
        foreach (var pid in pids) Assert.False(TestModules.ProcessAlive(pid), $"pid {pid} survived shutdown");
        Assert.All(_mm.GetStatuses(), s => Assert.NotEqual(ModuleState.Running, s.State));
    }
}
