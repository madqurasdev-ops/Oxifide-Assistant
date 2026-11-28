using System.Diagnostics;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Mcp;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using Xunit;

namespace VoiceAssistant.Core.Tests;

/// <summary>Talks to the real Python MCP servers (requires modules/*/.venv, see scripts/setup_dev.sh).</summary>
/// <remarks>Personality and Memory are the real modules, Brain is fixtures/fake_brain.py.</remarks>
public sealed class HostIntegrationTests : IAsyncLifetime
{
    private static readonly string RepoRoot = FindRepoRoot();
    private static string VenvPython(string module) => Path.Combine(RepoRoot, "modules", module, ".venv",
        OperatingSystem.IsWindows() ? "Scripts\\python.exe" : "bin/python");

    private static readonly string Python = VenvPython(ModuleNames.Personality);

    private readonly string _dataDir = Path.Combine(Path.GetTempPath(), "va-test-" + Guid.NewGuid().ToString("N"));
    private ModuleManager _mm = null!;

    private static string FindRepoRoot()
    {
        for (var d = new DirectoryInfo(AppContext.BaseDirectory); d != null; d = d.Parent)
            if (Directory.Exists(Path.Combine(d.FullName, "modules")) && Directory.Exists(Path.Combine(d.FullName, "host")))
                return d.FullName;
        throw new DirectoryNotFoundException("repo root");
    }

    private ModuleRegistry Registry(int idleSeconds = 300) => new()
    {
        IdleCheckIntervalSeconds = 1,
        Modules =
        [
            new ModuleDefinition
            {
                Name = ModuleNames.Personality, Command = Python, Args = ["-m", "va_personality"],
                WorkingDirectory = Path.Combine(RepoRoot, "modules", "personality"),
                Env = new() { ["VA_DATA_DIR"] = _dataDir }, IdleTimeoutSeconds = idleSeconds,
            },
            new ModuleDefinition
            {
                Name = ModuleNames.Memory, Command = VenvPython(ModuleNames.Memory), Args = ["-m", "va_memory"],
                WorkingDirectory = Path.Combine(RepoRoot, "modules", "memory"),
                Env = new() { ["VA_DATA_DIR"] = _dataDir }, IdleTimeoutSeconds = idleSeconds,
            },
            new ModuleDefinition
            {
                Name = ModuleNames.Brain, Command = Python,
                Args = [Path.Combine(AppContext.BaseDirectory, "fixtures", "fake_brain.py")],
                WorkingDirectory = AppContext.BaseDirectory, IdleTimeoutSeconds = idleSeconds,
            },
        ],
    };

    /// <summary>Fail fast with an actionable message instead of an obscure process-start error.</summary>
    private static void RequireModuleVenvs()
    {
        var missing = new[] { ModuleNames.Personality, ModuleNames.Memory }.Where(m => !File.Exists(VenvPython(m))).ToList();
        if (missing.Count > 0)
            throw new InvalidOperationException(
                $"Host integration tests need module venvs: {string.Join(", ", missing.Select(VenvPython))} not found. " +
                "Run scripts/setup_dev.sh (Linux/macOS) — CI does this in the host job before `dotnet test`.");
    }

    public Task InitializeAsync()
    {
        RequireModuleVenvs();
        _mm = new ModuleManager(Registry());
        return Task.CompletedTask;
    }

    public async Task DisposeAsync()
    {
        await _mm.DisposeAsync();
        try { Directory.Delete(_dataDir, true); } catch { /* ignore */ }
    }

    [Fact]
    public async Task Initialize_and_list_tools()
    {
        var client = await _mm.GetClientAsync(ModuleNames.Personality);
        Assert.Equal(ServerNames.Personality, client.ServerInfo!.Name);
        var tools = await client.ListToolsAsync();
        Assert.Equal(PersonalityTools.All.OrderBy(x => x), tools.Select(t => t.Name).OrderBy(x => x));

        var memory = await _mm.GetClientAsync(ModuleNames.Memory);
        Assert.Equal(ServerNames.Memory, memory.ServerInfo!.Name);
        Assert.Equal(MemoryTools.All.OrderBy(x => x), (await memory.ListToolsAsync()).Select(t => t.Name).OrderBy(x => x));
    }

    [Fact]
    public async Task Health_tool_on_every_module()
    {
        foreach (var module in new[] { ModuleNames.Personality, ModuleNames.Memory, ModuleNames.Brain })
        {
            var h = await _mm.CallAsync<HealthResult>(module, PersonalityTools.Health, null, TimeSpan.FromSeconds(20));
            Assert.True(h.Ok, module);
            Assert.False(string.IsNullOrEmpty(h.Version));
        }
    }

    [Fact]
    public void Registry_file_lists_the_contract_modules_and_optional_secondary_processes()
    {
        var registry = ModuleRegistry.Load(Path.Combine(RepoRoot, "host", "modules.json"));
        var names = registry.Modules.Select(m => m.Name).ToHashSet();
        Assert.True(ModuleNames.All.All(names.Contains), "modules.json must list every contract module");
        Assert.Empty(names.Except(ModuleNames.All).Except(["voice-wake"]));
    }

    [Fact]
    public async Task Tool_error_surfaces_message()
    {
        var ex = await Assert.ThrowsAsync<McpToolException>(() => _mm.CallAsync<UpsertSummaryResult>(
            ModuleNames.Memory, MemoryTools.UpsertSummary, new { session_id = "default", text = "s", request_id = "nope" },
            TimeSpan.FromSeconds(20)));
        Assert.Contains("Unknown or expired", ex.Message);
    }

    [Fact]
    public async Task Text_turn_runs_through_memory_personality_and_brain()
    {
        var pipeline = new AssistantPipeline(_mm, new PipelineOptions { SpeakReplies = false });
        var lines = new List<ChatLine>();
        pipeline.LineAdded += lines.Add;
        var reply = await pipeline.HandleUserTextAsync("привет", speak: false);
        Assert.StartsWith("echo: привет (system=True, n=2)", reply);
        Assert.Equal(["user", "assistant"], lines.Select(l => l.Role));

        // memory ingest runs in the background; the second turn must see the first one (via memory.get_session).
        await WaitUntil(async () => (int)(await Stats())["messages"] == 2);
        reply = await pipeline.HandleUserTextAsync("как дела?", speak: false);
        Assert.Contains("n=4", reply);
        var session = await _mm.CallAsync<SessionResult>(ModuleNames.Memory, MemoryTools.GetSession,
            new { session_id = "default" }, TimeSpan.FromSeconds(20));
        Assert.Equal("привет", session.Messages[0].Content);
    }

    [Fact]
    public async Task Summarization_is_orchestrated_by_host()
    {
        // force a summarize request, run it through the (fake) brain like the pipeline does, store the result
        var pipeline = new AssistantPipeline(_mm, new PipelineOptions { SpeakReplies = false });
        await pipeline.HandleUserTextAsync("первый вопрос", speak: false);
        await WaitUntil(async () => (int)(await Stats())["messages"] == 2);
        var req = await _mm.CallAsync<SummarizeNowResult>(ModuleNames.Memory, MemoryTools.SummarizeNow,
            new { session_id = "default", force = true }, TimeSpan.FromSeconds(20));
        Assert.True(req.NeedsLlm);
        var s = await _mm.CallAsync<CompleteResult>(ModuleNames.Brain, BrainTools.Complete,
            new { system = req.System, messages = new[] { new ChatMessage("user", req.Prompt!) } }, TimeSpan.FromSeconds(20));
        var saved = await _mm.CallAsync<UpsertSummaryResult>(ModuleNames.Memory, MemoryTools.UpsertSummary,
            new { session_id = "default", text = s.Text, request_id = req.RequestId }, TimeSpan.FromSeconds(20));
        Assert.Equal(2, saved.SummarizedCount);
        var session = await _mm.CallAsync<SessionResult>(ModuleNames.Memory, MemoryTools.GetSession,
            new { session_id = "default" }, TimeSpan.FromSeconds(20));
        Assert.Empty(session.Messages);
        Assert.NotNull(session.Summary);
    }

    [Fact]
    public async Task Notifications_are_parsed_as_module_events()
    {
        var got = new TaskCompletionSource<string>();
        _mm.Notification += (m, n) =>
        {
            if (n.TryGetModuleEvent(out var ev, out _)) got.TrySetResult($"{m}:{ev}");
        };
        await _mm.CallAsync(ModuleNames.Brain, "emit", new { name = VoiceEvents.Wake }, TimeSpan.FromSeconds(20));
        Assert.Equal($"brain:{VoiceEvents.Wake}", await got.Task.WaitAsync(TimeSpan.FromSeconds(5)));
    }

    [Fact]
    public async Task Crashed_module_restarts_lazily()
    {
        var first = await _mm.GetClientAsync(ModuleNames.Brain);
        await Assert.ThrowsAnyAsync<McpException>(() =>
            _mm.CallAsync(ModuleNames.Brain, "crash", null, TimeSpan.FromSeconds(20)));
        await WaitUntil(() => Task.FromResult(Status(ModuleNames.Brain).State == ModuleState.Crashed));
        var r = await _mm.CallAsync<CompleteResult>(ModuleNames.Brain, BrainTools.Complete,
            new { messages = new[] { new ChatMessage("user", "x") } }, TimeSpan.FromSeconds(20));
        Assert.Equal("fake", r.Provider);
        Assert.NotEqual(first.ProcessId, Status(ModuleNames.Brain).ProcessId);
    }

    [Fact]
    public async Task Idle_module_is_stopped_and_restarted_on_demand()
    {
        await using var mm = new ModuleManager(Registry(idleSeconds: 1));
        await mm.CallAsync(ModuleNames.Brain, BrainTools.Complete, new { messages = Array.Empty<ChatMessage>() },
            TimeSpan.FromSeconds(20));
        Assert.Equal(ModuleState.Running, mm.GetStatuses().Single(s => s.Name == ModuleNames.Brain).State);
        await WaitUntil(() => Task.FromResult(
            mm.GetStatuses().Single(s => s.Name == ModuleNames.Brain).State == ModuleState.Stopped), seconds: 10);
        var r = await mm.CallAsync<CompleteResult>(ModuleNames.Brain, BrainTools.Complete,
            new { messages = Array.Empty<ChatMessage>() }, TimeSpan.FromSeconds(20));
        Assert.Equal("echo:  (system=False, n=0)", r.Text);
    }

    private ModuleStatus Status(string name) => _mm.GetStatuses().Single(s => s.Name == name);

    private async Task<Dictionary<string, object>> Stats()
    {
        var r = await _mm.CallAsync(ModuleNames.Memory, MemoryTools.Stats, null, TimeSpan.FromSeconds(20));
        var dict = new Dictionary<string, object>();
        foreach (var p in r.Structured!.Value.EnumerateObject())
            dict[p.Name] = p.Value.ValueKind == System.Text.Json.JsonValueKind.Number ? p.Value.GetInt32() : p.Value.ToString();
        return dict;
    }

    private static async Task WaitUntil(Func<Task<bool>> condition, int seconds = 15)
    {
        var sw = Stopwatch.StartNew();
        while (sw.Elapsed < TimeSpan.FromSeconds(seconds))
        {
            if (await condition()) return;
            await Task.Delay(200);
        }
        throw new TimeoutException("condition not met");
    }
}
