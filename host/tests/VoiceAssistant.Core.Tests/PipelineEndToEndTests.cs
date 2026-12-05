using System.Diagnostics;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Mcp;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using Xunit;

namespace VoiceAssistant.Core.Tests;

/// <summary>
/// End-to-end scenario with real module processes: wake → listen.start → memory + persona.compose → brain.complete → speak
/// → memory ingest/summary. Personality and Memory are real; Brain is fake (no keys/network) or the real module without
/// keys; Voice is fake (no microphone/models) or the real module without audio packages (degradation).
/// </summary>
public sealed class PipelineEndToEndTests : IAsyncLifetime
{
    private readonly TestModules _t = new();
    private readonly List<ModuleManager> _managers = [];

    public Task InitializeAsync()
    {
        TestModules.RequireVenvs(ModuleNames.Personality, ModuleNames.Memory);
        return Task.CompletedTask;
    }

    public async Task DisposeAsync()
    {
        foreach (var m in _managers) await m.DisposeAsync();
        _t.Dispose();
    }

    private ModuleManager Manager(params ModuleDefinition[] modules)
    {
        var mm = new ModuleManager(TestModules.Registry(modules));
        _managers.Add(mm);
        return mm;
    }

    private ModuleManager Standard(Dictionary<string, string>? memoryEnv = null, ModuleDefinition? brain = null, ModuleDefinition? voice = null) =>
        Manager(_t.Real(ModuleNames.Personality), _t.Real(ModuleNames.Memory, env: memoryEnv),
            brain ?? _t.Fake(ModuleNames.Brain), voice ?? _t.Fake(ModuleNames.Voice));

    private static async Task<int> MessageCount(ModuleManager mm)
    {
        var r = await mm.CallAsync<System.Text.Json.JsonElement>(ModuleNames.Memory, MemoryTools.Stats, null, TimeSpan.FromSeconds(20));
        return r.GetProperty("messages").GetInt32();
    }

    [Fact]
    public async Task Wake_word_turn_runs_voice_memory_personality_brain_and_speaks_the_reply()
    {
        var mm = Standard();
        var pipeline = new AssistantPipeline(mm);
        var states = new List<AssistantState>();
        pipeline.StateChanged += states.Add;
        var turn = new TaskCompletionSource<(string User, string Reply)>();
        pipeline.TurnCompleted += (u, r) => turn.TrySetResult((u, r));
        var errors = new List<string>();
        pipeline.ErrorOccurred += errors.Add;

        using var loop = new CancellationTokenSource();
        var loopTask = pipeline.RunWakeLoopAsync(loop.Token);
        var (user, reply) = await turn.Task.WaitAsync(TimeSpan.FromSeconds(30));

        Assert.Equal("привет", user);
        Assert.StartsWith("echo: привет (system=True", reply); // persona system prompt reached the Brain
        Assert.Contains(AssistantState.Listening, states);       // voice/wake event
        Assert.Contains(AssistantState.Thinking, states);
        Assert.Contains(AssistantState.Speaking, states);
        await TestModules.WaitUntil(() => _t.VoiceCalls().Any(l => l.Contains("\"speak\"") && l.Contains(reply)), what: "speak(reply)");
        Assert.Contains(_t.VoiceCalls(), l => l.Contains("models.preload") && l.Contains("tts")); // TTS prewarm on wake
        await TestModules.WaitUntil(async () => await MessageCount(mm) == 2, what: "memory ingest ×2");

        // While the wake loop runs Voice is KeepAlive and waits in listen.start; stopping the loop calls listen.stop.
        await Task.Delay(1500);
        Assert.Equal(ModuleState.Running, mm.GetStatuses().Single(s => s.Name == ModuleNames.Voice).State);
        loop.Cancel();
        await loopTask.WaitAsync(TimeSpan.FromSeconds(10));
        Assert.Contains(_t.VoiceCalls(), l => l.Contains("listen.stop"));
        Assert.Empty(errors);
    }

    [Fact]
    public async Task Typed_text_uses_the_same_pipeline_without_starting_voice()
    {
        var mm = Standard();
        var pipeline = new AssistantPipeline(mm);
        var lines = new List<ChatLine>();
        pipeline.LineAdded += lines.Add;
        var reply = await pipeline.HandleUserTextAsync("как дела?", speak: false);
        Assert.StartsWith("echo: как дела? (system=True, n=2)", reply);
        Assert.Equal(["user", "assistant"], lines.Select(l => l.Role));
        Assert.Equal("fake · echo", lines[1].Meta);
        Assert.Equal(ModuleState.Stopped, mm.GetStatuses().Single(s => s.Name == ModuleNames.Voice).State);
        await pipeline.PendingMemoryWork;
        Assert.Equal(2, await MessageCount(mm));
    }

    [Fact]
    public async Task Memory_is_summarized_periodically_through_the_brain()
    {
        var cfg = Path.Combine(_t.DataDir, "memory.toml");
        await File.WriteAllTextAsync(cfg, "[memory]\nsummarize_after = 3\nkeep_recent = 2\n");
        var mm = Standard(memoryEnv: new() { ["MEMORY_CONFIG"] = cfg });
        var pipeline = new AssistantPipeline(mm);
        await pipeline.HandleUserTextAsync("первый вопрос", speak: false);
        await pipeline.PendingMemoryWork;
        await pipeline.HandleUserTextAsync("второй вопрос", speak: false);
        await pipeline.PendingMemoryWork; // ingest → needs_summary → summarize_now → complete → upsert_summary
        var session = await mm.CallAsync<SessionResult>(ModuleNames.Memory, MemoryTools.GetSession,
            new { session_id = "default" }, TimeSpan.FromSeconds(20));
        Assert.NotNull(session.Summary);
        Assert.StartsWith("echo: ", session.Summary!.Text);
        Assert.True(session.Messages.Count <= 2, $"kept {session.Messages.Count} recent messages");
    }

    [Fact]
    public async Task Without_api_keys_the_real_brain_degrades_to_a_clear_message()
    {
        TestModules.RequireVenvs(ModuleNames.Brain);
        await File.WriteAllTextAsync(Path.Combine(_t.DataDir, "none.toml"), ""); // ignore a developer's brain.toml
        var noKeys = new Dictionary<string, string>
        {
            ["NVIDIA_API_KEY"] = "", ["GEMINI_API_KEY"] = "", ["OPENROUTER_API_KEY"] = "",
            ["BRAIN_CONFIG"] = Path.Combine(_t.DataDir, "none.toml"), ["BRAIN_OLLAMA"] = "0",
        };
        var mm = Standard(brain: _t.Real(ModuleNames.Brain, env: noKeys));
        var pipeline = new AssistantPipeline(mm);
        var lines = new List<ChatLine>();
        pipeline.LineAdded += lines.Add;
        var reply = await pipeline.HandleUserTextAsync("расскажи анекдот", speak: false);
        Assert.NotNull(reply);
        Assert.Matches("ключ|API_KEY|не настроен", reply!); // host text (v1 brain) or the in-character no_provider reply
        Assert.Equal("Мозги не настроены", lines.Last().Meta);
        Assert.Equal(AssistantState.Idle, pipeline.State);
        await Task.Delay(500);
        Assert.Equal(0, await MessageCount(mm)); // not a conversation turn: not stored
    }

    [Fact]
    public async Task Missing_brain_install_is_reported_not_thrown()
    {
        var brokenBrain = new ModuleDefinition
        {
            Name = ModuleNames.Brain, Command = ".venv/bin/python", CommandWindows = ".venv\\Scripts\\python.exe",
            Args = ["-m", "va_brain"], WorkingDirectory = Path.Combine(_t.DataDir, "no-such-module"),
        };
        var mm = Standard(brain: brokenBrain);
        Assert.False(mm.IsInstalled(ModuleNames.Brain));
        var pipeline = new AssistantPipeline(mm);
        var errors = new List<string>();
        pipeline.ErrorOccurred += errors.Add;
        var reply = await pipeline.HandleUserTextAsync("привет", speak: false);
        Assert.Contains("не установлены", reply);
        Assert.Contains(errors, e => e.Contains("setup.ps1"));
        var st = mm.GetStatuses().Single(s => s.Name == ModuleNames.Brain);
        Assert.Equal(ModuleState.Crashed, st.State);
        Assert.Contains("не установлен", st.LastError);
    }

    [Fact]
    public async Task Real_voice_without_audio_packages_switches_to_text_mode()
    {
        TestModules.RequireVenvs(ModuleNames.Voice);
        var voice = _t.Real(ModuleNames.Voice, env: new() { ["VOICE_AUDIO_BACKEND"] = "null", ["VA_MODELS_DIR"] = Path.Combine(_t.DataDir, "models") });
        var mm = Standard(voice: voice);
        var pipeline = new AssistantPipeline(mm);
        var unavailable = new TaskCompletionSource<string>();
        pipeline.VoiceInputUnavailable += r => unavailable.TrySetResult(r);
        var errors = new List<string>();
        pipeline.ErrorOccurred += errors.Add;

        // Health works even without models: the module itself starts (only mcp is installed in CI's voice venv).
        var h = await mm.CallAsync<HealthResult>(ModuleNames.Voice, VoiceTools.Health, null, TimeSpan.FromSeconds(30));
        Assert.True(h.Ok);

        using var loop = new CancellationTokenSource(TimeSpan.FromSeconds(60));
        await pipeline.RunWakeLoopAsync(loop.Token); // must return by itself (permanent problem), not spin
        Assert.False(loop.IsCancellationRequested);
        var reason = await unavailable.Task.WaitAsync(TimeSpan.FromSeconds(1));
        Assert.Contains("текстовом режиме", reason);

        // Text input keeps working; TTS problem is reported once, then replies are text-only.
        var r1 = await pipeline.HandleUserTextAsync("привет", speak: true);
        Assert.StartsWith("echo: привет", r1);
        Assert.NotNull(pipeline.VoiceOutputProblem);
        var r2 = await pipeline.HandleUserTextAsync("ещё раз", speak: true);
        Assert.StartsWith("echo: ещё раз", r2);
        Assert.Single(errors, e => e.Contains("отвечаю только текстом"));
    }

    [Fact]
    public async Task Interrupt_cancels_a_running_brain_request()
    {
        var mm = Standard();
        var pipeline = new AssistantPipeline(mm);
        var turn = pipeline.HandleUserTextAsync("ответь медленно", speak: false);
        await TestModules.WaitUntil(() => pipeline.State == AssistantState.Thinking
            && mm.GetStatuses().Single(s => s.Name == ModuleNames.Brain).ActiveCalls > 0, what: "brain call running");
        var sw = Stopwatch.StartNew();
        await pipeline.CancelTurnAsync();
        Assert.Null(await turn.WaitAsync(TimeSpan.FromSeconds(10)));
        Assert.True(sw.Elapsed < TimeSpan.FromSeconds(10));
        Assert.Equal(AssistantState.Idle, pipeline.State);
        // The pipeline is usable right after an interrupt.
        Assert.StartsWith("echo: снова", await pipeline.HandleUserTextAsync("снова", speak: false));
    }

    [Fact]
    public async Task Brain_tool_calls_are_executed_by_the_host_through_the_bridge()
    {
        var mm = Standard();
        var pipeline = new AssistantPipeline(mm, new PipelineOptions { EnableToolCalling = true });
        pipeline.Tools.Register(ModuleNames.Memory, MemoryTools.Remember, "Запомнить факт о пользователе");
        Assert.Equal("memory_remember", pipeline.Tools.All.Single().Name);
        var reply = await pipeline.HandleUserTextAsync("меня зовут Артём", speak: false);
        // fake brain: round 1 asks for memory_remember(text=user), round 2 echoes the tool result
        Assert.StartsWith("echo: {", reply);
        var hits = await mm.CallAsync<SearchResult>(ModuleNames.Memory, MemoryTools.Search,
            new { query = "зовут Артём", min_score = 0.0 }, TimeSpan.FromSeconds(20));
        Assert.Contains(hits.Hits, h => h.Text.Contains("меня зовут Артём"));
    }
}
