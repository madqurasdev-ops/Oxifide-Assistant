using System.Diagnostics;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Mcp;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using Xunit;

namespace VoiceAssistant.Core.Tests;

/// <summary>Talks to the real Python MCP servers (requires modules/*/.venv, see scripts/setup_dev.sh).</summary>
public sealed class HostIntegrationTests : IAsyncLifetime
{
    private static readonly string RepoRoot = FindRepoRoot();
    private static readonly string Python = Path.Combine(RepoRoot, "modules", "personality", ".venv",
        OperatingSystem.IsWindows() ? "Scripts\\python.exe" : "bin/python");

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
                Name = ModuleNames.Brain, Command = Python,
                Args = [Path.Combine(AppContext.BaseDirectory, "fixtures", "fake_brain.py")],
                WorkingDirectory = AppContext.BaseDirectory, IdleTimeoutSeconds = idleSeconds,
            },
        ],
    };

    public Task InitializeAsync()
    {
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
        Assert.Equal("va-personality", client.ServerInfo!.Name);
        var tools = await client.ListToolsAsync();
        Assert.Contains(tools, t => t.Name == PersonalityTools.BuildContext);
        Assert.Contains(tools, t => t.Name == PersonalityTools.Remember);
    }

    [Fact]
    public async Task Tool_error_surfaces_message()
    {
        var ex = await Assert.ThrowsAsync<McpToolException>(() => _mm.CallAsync<ApplySummaryResult>(
            ModuleNames.Personality, PersonalityTools.ApplySummary, new { request_id = "nope", summary = "s" },
            TimeSpan.FromSeconds(20)));
        Assert.Contains("Unknown or expired", ex.Message);
    }

    [Fact]
    public async Task Text_turn_runs_through_personality_and_brain()
    {
        var pipeline = new AssistantPipeline(_mm, new PipelineOptions { SpeakReplies = false });
        var lines = new List<ChatLine>();
        pipeline.LineAdded += lines.Add;
        var reply = await pipeline.HandleUserTextAsync("привет", speak: false);
        Assert.StartsWith("echo: привет (system=True, n=2)", reply);
        Assert.Equal(["user", "assistant"], lines.Select(l => l.Role));

        // remember() runs in the background; the second turn must see the first one.
        await WaitUntil(async () => (int)(await Stats())["messages"] == 2);
        reply = await pipeline.HandleUserTextAsync("как дела?", speak: false);
        Assert.Contains("n=4", reply);
    }

    [Fact]
    public async Task Notifications_are_parsed_as_module_events()
    {
        var got = new TaskCompletionSource<string>();
        _mm.Notification += (m, n) =>
        {
            if (n.TryGetModuleEvent(out var ev, out _)) got.TrySetResult($"{m}:{ev}");
        };
        await _mm.CallAsync(ModuleNames.Brain, "emit", new { name = VoiceEvents.WakeDetected }, TimeSpan.FromSeconds(20));
        Assert.Equal($"brain:{VoiceEvents.WakeDetected}", await got.Task.WaitAsync(TimeSpan.FromSeconds(5)));
    }

    [Fact]
    public async Task Crashed_module_restarts_lazily()
    {
        var first = await _mm.GetClientAsync(ModuleNames.Brain);
        await Assert.ThrowsAnyAsync<McpException>(() =>
            _mm.CallAsync(ModuleNames.Brain, "crash", null, TimeSpan.FromSeconds(20)));
        await WaitUntil(() => Task.FromResult(Status(ModuleNames.Brain).State == ModuleState.Crashed));
        var r = await _mm.CallAsync<ChatResult>(ModuleNames.Brain, BrainTools.Chat,
            new { messages = new[] { new ChatMessage("user", "x") } }, TimeSpan.FromSeconds(20));
        Assert.Equal("fake", r.Provider);
        Assert.NotEqual(first.ProcessId, Status(ModuleNames.Brain).ProcessId);
    }

    [Fact]
    public async Task Idle_module_is_stopped_and_restarted_on_demand()
    {
        await using var mm = new ModuleManager(Registry(idleSeconds: 1));
        await mm.CallAsync(ModuleNames.Brain, BrainTools.Summarize, new { messages = Array.Empty<ChatMessage>() },
            TimeSpan.FromSeconds(20));
        Assert.Equal(ModuleState.Running, mm.GetStatuses().Single(s => s.Name == ModuleNames.Brain).State);
        await WaitUntil(() => Task.FromResult(
            mm.GetStatuses().Single(s => s.Name == ModuleNames.Brain).State == ModuleState.Stopped), seconds: 10);
        var r = await mm.CallAsync<SummarizeResult>(ModuleNames.Brain, BrainTools.Summarize,
            new { messages = Array.Empty<ChatMessage>() }, TimeSpan.FromSeconds(20));
        Assert.Equal("0 messages", r.Summary);
    }

    private ModuleStatus Status(string name) => _mm.GetStatuses().Single(s => s.Name == name);

    private async Task<Dictionary<string, object>> Stats()
    {
        var r = await _mm.CallAsync(ModuleNames.Personality, PersonalityTools.Stats, null, TimeSpan.FromSeconds(20));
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
