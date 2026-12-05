using System.Diagnostics;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Core.Skills;
using Xunit;

namespace VoiceAssistant.Core.Tests;

public sealed class LocalTimersTests
{
    [Fact]
    public async Task Timer_fires_once_and_is_removed()
    {
        using var timers = new LocalTimers();
        var fired = new TaskCompletionSource<LocalTimer>();
        timers.Fired += t => fired.TrySetResult(t);
        timers.Start(TimeSpan.FromMilliseconds(150), "готово", "чайник", "t1");
        Assert.Single(timers.Active);
        var t = await fired.Task.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.Equal("t1", t.Id);
        Assert.Equal("чайник", t.Label);
        Assert.Empty(timers.Active);
    }

    [Fact]
    public async Task Cancel_all_stops_pending_timers()
    {
        using var timers = new LocalTimers();
        var fired = 0;
        timers.Fired += _ => Interlocked.Increment(ref fired);
        timers.Start(TimeSpan.FromMilliseconds(200), "a");
        timers.Start(TimeSpan.FromMilliseconds(200), "b");
        Assert.Equal(2, timers.CancelAll());
        Assert.Equal(0, timers.CancelAll());
        await Task.Delay(500);
        Assert.Equal(0, fired);
    }

    [Fact]
    public void Rejects_bad_durations()
    {
        using var timers = new LocalTimers();
        Assert.Throws<ArgumentOutOfRangeException>(() => timers.Start(TimeSpan.Zero, "x"));
        Assert.Throws<ArgumentOutOfRangeException>(() => timers.Start(TimeSpan.FromHours(25), "x"));
    }
}

/// <summary>Real personality + real brain module with NO cloud keys (requires modules/*/.venv).</summary>
public sealed class LocalSkillsPipelineTests : IAsyncLifetime
{
    private static readonly string RepoRoot = FindRepoRoot();
    private readonly string _dataDir = Path.Combine(Path.GetTempPath(), "va-test-" + Guid.NewGuid().ToString("N"));
    private ModuleManager _mm = null!;

    private static string Py(string module) => Path.Combine(RepoRoot, "modules", module, ".venv",
        OperatingSystem.IsWindows() ? "Scripts\\python.exe" : "bin/python");

    private static string FindRepoRoot()
    {
        for (var d = new DirectoryInfo(AppContext.BaseDirectory); d != null; d = d.Parent)
            if (Directory.Exists(Path.Combine(d.FullName, "modules")) && Directory.Exists(Path.Combine(d.FullName, "host")))
                return d.FullName;
        throw new DirectoryNotFoundException("repo root");
    }

    private static readonly Dictionary<string, string> NoKeys = new()
    {
        ["NVIDIA_API_KEY"] = "", ["GEMINI_API_KEY"] = "", ["OPENROUTER_API_KEY"] = "",
        ["BRAIN_CONFIG"] = "", ["BRAIN_PROVIDER_ORDER"] = "",
    };

    public Task InitializeAsync()
    {
        _mm = new ModuleManager(new ModuleRegistry
        {
            IdleCheckIntervalSeconds = 1,
            Modules =
            [
                new ModuleDefinition
                {
                    Name = ModuleNames.Personality, Command = Py("personality"), Args = ["-m", "va_personality"],
                    WorkingDirectory = Path.Combine(RepoRoot, "modules", "personality"),
                    Env = new() { ["VA_DATA_DIR"] = _dataDir },
                },
                new ModuleDefinition
                {
                    Name = ModuleNames.Memory, Command = Py("memory"), Args = ["-m", "va_memory"],
                    WorkingDirectory = Path.Combine(RepoRoot, "modules", "memory"),
                    Env = new() { ["VA_DATA_DIR"] = _dataDir },
                },
                new ModuleDefinition
                {
                    Name = ModuleNames.Brain, Command = Py("brain"), Args = ["-m", "va_brain"],
                    WorkingDirectory = _dataDirParent, Env = new(NoKeys),
                },
            ],
        });
        return Task.CompletedTask;
    }

    // Not the module dir: a stray brain.toml there must not change the test.
    private static readonly string _dataDirParent = Path.GetTempPath();

    public async Task DisposeAsync()
    {
        await _mm.DisposeAsync();
        try { Directory.Delete(_dataDir, true); } catch { /* ignore */ }
    }

    [Fact]
    public async Task Time_question_is_answered_by_local_skill_without_keys_and_not_remembered()
    {
        var pipeline = new AssistantPipeline(_mm, new PipelineOptions { SpeakReplies = false });
        var lines = new List<ChatLine>();
        var errors = new List<string>();
        pipeline.LineAdded += lines.Add;
        pipeline.ErrorOccurred += errors.Add;

        var reply = await pipeline.HandleUserTextAsync("Который час?", speak: false);

        Assert.False(string.IsNullOrWhiteSpace(reply));
        Assert.Contains("час", reply);
        Assert.Equal(AssistantState.Idle, pipeline.State);
        var answer = lines.Last();
        Assert.Equal("навык · time", answer.Meta);
        Assert.Matches(@"\d{1,2}:\d{2}", answer.Text); // UI line shows digits, TTS text uses words
        Assert.Empty(errors);
        await Task.Delay(500);
        Assert.Equal(0, await MessagesStored());
    }

    [Fact]
    public async Task Timer_skill_starts_host_timer_that_fires_and_cancel_reports_nothing_to_cancel()
    {
        var pipeline = new AssistantPipeline(_mm, new PipelineOptions { SpeakReplies = false });
        var lines = new List<ChatLine>();
        pipeline.LineAdded += l => { lock (lines) lines.Add(l); };
        var fired = new TaskCompletionSource<LocalTimer>();
        pipeline.TimerFired += t => fired.TrySetResult(t);

        await pipeline.HandleUserTextAsync("Поставь таймер на 1 секунду", speak: false);
        Assert.Single(pipeline.Timers.Active);
        var t = await fired.Task.WaitAsync(TimeSpan.FromSeconds(10));
        Assert.Equal(TimeSpan.FromSeconds(1), t.Duration);
        lock (lines) Assert.Contains(lines, l => l.Meta == "таймер" && l.Text == t.FireText);

        await pipeline.HandleUserTextAsync("Поставь таймер на 10 минут", speak: false);
        var cancelled = await pipeline.HandleUserTextAsync("Отмени таймер", speak: false);
        Assert.Empty(pipeline.Timers.Active);
        var none = await pipeline.HandleUserTextAsync("Отмени таймер", speak: false);
        Assert.NotEqual(cancelled, none); // second cancel: "nothing to cancel" text from the skill
    }

    [Fact]
    public async Task Without_keys_free_question_gets_honest_not_configured_reply_not_an_error()
    {
        var pipeline = new AssistantPipeline(_mm, new PipelineOptions { SpeakReplies = false });
        var lines = new List<ChatLine>();
        var errors = new List<string>();
        pipeline.LineAdded += lines.Add;
        pipeline.ErrorOccurred += errors.Add;

        var reply = await pipeline.HandleUserTextAsync("Расскажи про себя", speak: false);

        Assert.NotNull(reply);
        Assert.Contains("Мозги", reply);
        Assert.Equal(AssistantState.Idle, pipeline.State);
        Assert.Empty(errors);
        Assert.Equal("Мозги не настроены", lines.Last().Meta);
        Assert.Contains("NVIDIA_API_KEY", lines.Last().Text); // UI line carries the hint where to put a key
        await Task.Delay(500);
        Assert.Equal(0, await MessagesStored());
    }

    [Fact]
    public async Task Broken_brain_module_gives_in_character_reply_and_reports_reason_separately()
    {
        await using var mm = new ModuleManager(new ModuleRegistry
        {
            Modules =
            [
                new ModuleDefinition
                {
                    Name = ModuleNames.Personality, Command = Py("personality"), Args = ["-m", "va_personality"],
                    WorkingDirectory = Path.Combine(RepoRoot, "modules", "personality"),
                    Env = new() { ["VA_DATA_DIR"] = _dataDir },
                },
                new ModuleDefinition
                {
                    Name = ModuleNames.Memory, Command = Py("memory"), Args = ["-m", "va_memory"],
                    WorkingDirectory = Path.Combine(RepoRoot, "modules", "memory"),
                    Env = new() { ["VA_DATA_DIR"] = _dataDir },
                },
                new ModuleDefinition
                {
                    Name = ModuleNames.Brain, Command = Py("brain"), Args = ["-c", "import sys; sys.exit(3)"],
                    WorkingDirectory = _dataDirParent, RestartOnCrash = false, StartupTimeoutSeconds = 10,
                },
            ],
        });
        var pipeline = new AssistantPipeline(mm, new PipelineOptions { SpeakReplies = false });
        var errors = new List<string>();
        pipeline.ErrorOccurred += errors.Add;

        var reply = await pipeline.HandleUserTextAsync("Расскажи про себя", speak: false);

        Assert.Equal(AssistantPipeline.BrainDownText, reply);
        Assert.Equal(AssistantState.Idle, pipeline.State);
        Assert.Contains(errors, e => e.StartsWith("Мозги:"));
    }

    private async Task<int> MessagesStored()
    {
        var r = await _mm.CallAsync(ModuleNames.Memory, MemoryTools.Stats, null, TimeSpan.FromSeconds(20));
        return r.Structured!.Value.GetProperty("messages").GetInt32();
    }
}
