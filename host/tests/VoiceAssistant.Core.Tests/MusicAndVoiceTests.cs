using System.Text.Json;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using Xunit;

namespace VoiceAssistant.Core.Tests;

/// <summary>Brain + Voice + Music supervised together (fakes): on-demand start, idle unload, music ducking around speech,
/// VA_TTS_ENGINE / VA_VOICE_REF from .env reaching the Voice process.</summary>
public sealed class MusicAndVoiceTests : IAsyncLifetime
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

    private ModuleManager Create(ModuleRegistry registry, IReadOnlyDictionary<string, string>? env = null) =>
        _mm = new ModuleManager(registry, env);

    private ModuleStatus Status(string module) => _mm!.GetStatuses().Single(s => s.Name == module);

    private static readonly TimeSpan Timeout = TimeSpan.FromSeconds(20);

    [Fact]
    public async Task Brain_voice_and_music_start_on_demand_and_are_unloaded_when_idle()
    {
        var mm = Create(TestModules.Registry(_t.Fake(ModuleNames.Brain, idle: 2), _t.Fake(ModuleNames.Voice, idle: 2),
            _t.Fake(ModuleNames.Music, idle: 2)));
        Assert.All(mm.GetStatuses(), s => Assert.Equal(ModuleState.Stopped, s.State));

        await mm.CallAsync(ModuleNames.Brain, BrainTools.Complete, new { messages = new[] { new ChatMessage("user", "x") } }, Timeout);
        Assert.Equal(ModuleState.Running, Status(ModuleNames.Brain).State);
        Assert.Equal(ModuleState.Stopped, Status(ModuleNames.Voice).State); // only the called module starts
        Assert.Equal(ModuleState.Stopped, Status(ModuleNames.Music).State);
        await mm.CallAsync(ModuleNames.Voice, VoiceTools.ModelsPreload, new { components = new[] { "tts" } }, Timeout);
        await mm.CallAsync(ModuleNames.Music, MusicTools.NowPlaying, null, Timeout);
        Assert.All([ModuleNames.Brain, ModuleNames.Voice, ModuleNames.Music], m => Assert.Equal(ModuleState.Running, Status(m).State));
        var pids = new[] { ModuleNames.Brain, ModuleNames.Voice, ModuleNames.Music }.Select(m => Status(m).ProcessId!.Value).ToList();

        await TestModules.WaitUntil(() => mm.GetStatuses().All(s => s.State == ModuleState.Stopped), 15, "idle unload of all three");
        Assert.All(pids, p => Assert.False(TestModules.ProcessAlive(p)));

        await mm.CallAsync(ModuleNames.Music, MusicTools.NowPlaying, null, Timeout); // comes back on demand
        Assert.Equal(ModuleState.Running, Status(ModuleNames.Music).State);
    }

    [Fact]
    public async Task Playing_music_is_paused_while_the_assistant_speaks_and_resumed_after()
    {
        var mm = Create(TestModules.Registry(_t.Fake(ModuleNames.Voice), _t.Fake(ModuleNames.Music,
            env: new() { ["FAKE_MUSIC_PLAYING"] = "1" })));
        var pipeline = new AssistantPipeline(mm);

        // Music module not running (nobody asked for music): speaking must not start it.
        await pipeline.SpeakAsync("раз");
        Assert.Equal(ModuleState.Stopped, Status(ModuleNames.Music).State);
        Assert.DoesNotContain(_t.VoiceCalls(), l => l.Contains("music."));

        await mm.CallAsync(ModuleNames.Music, MusicTools.Play, new { }, Timeout); // the user started music through the assistant
        await pipeline.SpeakAsync("два");
        var calls = _t.VoiceCalls().SkipWhile(l => !l.Contains("music.play")).Skip(1).ToList();
        string[] expected = ["music.now_playing", "music.pause", "\"speak\"", "music.play"];
        Assert.Equal(expected, calls.Select(l => expected.First(l.Contains)).ToArray());

        // Already paused by the user → nothing to pause or resume.
        await mm.CallAsync(ModuleNames.Music, MusicTools.Pause, null, Timeout);
        var before = _t.VoiceCalls().Count;
        await pipeline.SpeakAsync("три");
        var after = _t.VoiceCalls().Skip(before).ToList();
        Assert.DoesNotContain(after, l => l.Contains("music.pause") || l.Contains("music.play"));
        Assert.Contains(after, l => l.Contains("\"speak\""));
    }

    [Fact]
    public async Task Spoken_turn_starts_music_on_demand_pauses_it_around_speech_and_idle_unloads_it()
    {
        // Settings «Музыка» on → PrewarmMusic: brain, voice and music all come up for one spoken turn and all go away.
        var mm = Create(TestModules.Registry(_t.Fake(ModuleNames.Brain, idle: 2), _t.Fake(ModuleNames.Voice, idle: 2),
            _t.Fake(ModuleNames.Music, idle: 2, env: new() { ["FAKE_MUSIC_PLAYING"] = "1" })));
        var pipeline = new AssistantPipeline(mm, new PipelineOptions { PrewarmMusic = true, MusicDuckTimeout = TimeSpan.FromSeconds(15) });
        var diag = new List<string>();
        pipeline.Diagnostic += d => { lock (diag) diag.Add(d); };
        Assert.All(mm.GetStatuses(), s => Assert.Equal(ModuleState.Stopped, s.State));

        var reply = await pipeline.HandleUserTextAsync("привет", speak: true);
        Assert.NotNull(reply);
        var calls = _t.VoiceCalls().Where(l => l.Contains("music.") || l.Contains("\"speak\"")).ToList();
        string[] expected = ["music.now_playing", "music.pause", "\"speak\"", "music.play"];
        Assert.Equal(expected, calls.Select(l => expected.First(l.Contains)).ToArray());
        lock (diag)
        {
            Assert.Contains("music duck: pause", diag);
            Assert.Contains("music duck: resume", diag);
        }
        var pids = new[] { ModuleNames.Brain, ModuleNames.Voice, ModuleNames.Music }.Select(m => Status(m).ProcessId!.Value).ToList();

        await TestModules.WaitUntil(() => mm.GetStatuses().All(s => s.State == ModuleState.Stopped), 15, "idle unload after the turn");
        Assert.All(pids, p => Assert.False(TestModules.ProcessAlive(p)));
    }

    [Fact]
    public void Idle_override_env_shortens_every_idling_module_but_not_never_idle_ones()
    {
        var reg = new ModuleRegistry
        {
            IdleCheckIntervalSeconds = 5,
            Modules = [_t.Fake(ModuleNames.Brain, idle: 300), _t.Fake(ModuleNames.Music, idle: 0)],
        };
        Assert.False(reg.ApplyIdleOverride(null));
        Assert.False(reg.ApplyIdleOverride("abc"));
        Assert.True(reg.ApplyIdleOverride("4"));
        Assert.Equal(4, reg.Get(ModuleNames.Brain).IdleTimeoutSeconds);
        Assert.Equal(0, reg.Get(ModuleNames.Music).IdleTimeoutSeconds);
        Assert.Equal(2, reg.IdleCheckIntervalSeconds);
    }

    [Fact]
    public async Task Ducking_can_be_disabled()
    {
        var mm = Create(TestModules.Registry(_t.Fake(ModuleNames.Voice), _t.Fake(ModuleNames.Music,
            env: new() { ["FAKE_MUSIC_PLAYING"] = "1" })));
        var pipeline = new AssistantPipeline(mm, new PipelineOptions { DuckMusic = false });
        await mm.CallAsync(ModuleNames.Music, MusicTools.NowPlaying, null, Timeout);
        await pipeline.SpeakAsync("тихо");
        Assert.DoesNotContain(_t.VoiceCalls(), l => l.Contains("music.pause"));
    }

    [Fact]
    public async Task Tts_engine_and_voice_reference_from_dotenv_reach_only_the_voice_module()
    {
        var env = new Dictionary<string, string> { ["VA_TTS_ENGINE"] = "xtts-v2", ["VA_VOICE_REF"] = "/home/u/voices" };
        var mm = Create(TestModules.Registry(_t.Fake(ModuleNames.Brain), _t.Fake(ModuleNames.Voice)), env);
        async Task<string?> Voice(string name) => (await mm.CallAsync<JsonElement>(ModuleNames.Voice, "env", new { name }, Timeout))
            .GetProperty("value").GetString();
        Assert.Equal("xtts-v2", await Voice("VA_TTS_ENGINE"));
        Assert.Equal("/home/u/voices", await Voice("VA_VOICE_REF"));

        // The owner edits .env while the app runs: Voice restarts with the new engine, Brain is untouched.
        await mm.CallAsync(ModuleNames.Brain, BrainTools.Health, null, Timeout);
        var brainPid = Status(ModuleNames.Brain).ProcessId;
        var restarted = await mm.UpdateEnvironmentAsync(new Dictionary<string, string>
            { ["VA_TTS_ENGINE"] = "silero", ["VA_VOICE_REF"] = "/home/u/voices" });
        Assert.Equal([ModuleNames.Voice], restarted);
        Assert.Equal("silero", await Voice("VA_TTS_ENGINE"));
        Assert.Equal(brainPid, Status(ModuleNames.Brain).ProcessId);
    }

    [Fact]
    public async Task Voice_error_no_microphone_sets_the_mic_flag_without_an_error_line()
    {
        var micFile = Path.Combine(_t.DataDir, "mic.txt");
        await File.WriteAllTextAsync(micFile, "coded");
        var mm = Create(TestModules.Registry(_t.Fake(ModuleNames.Voice, env: new() { ["FAKE_MIC_FILE"] = micFile })));
        var pipeline = new AssistantPipeline(mm);
        var errors = new List<string>();
        pipeline.ErrorOccurred += errors.Add;
        using var cts = new CancellationTokenSource();
        var loop = pipeline.RunWakeLoopAsync(cts.Token);
        await TestModules.WaitUntil(() => Task.FromResult(pipeline.MicUnavailable), 20, "no_microphone flag");
        Assert.Empty(errors);
        Assert.NotEqual(AssistantState.Error, pipeline.State);
        await File.WriteAllTextAsync(micFile, "ok");
        await TestModules.WaitUntil(() => Task.FromResult(!pipeline.MicUnavailable), 15, "mic picked up");
        cts.Cancel();
        await loop;
    }

    [Theory]
    [InlineData("VA_TTS_ENGINE", "voice")]
    [InlineData("VA_VOICE_REF", "voice")]
    [InlineData("VA_MUSIC_BACKEND", "music")]
    [InlineData("GEMINI_API_KEY", "brain")]
    [InlineData("VA_WAKE_THRESHOLD", "voice-wake")]
    public void Env_keys_map_to_the_module_that_reads_them(string key, string module) =>
        Assert.Equal(module, ModuleManager.ModuleForEnvKey(key));

    [Fact]
    public async Task Wake_threshold_from_env_reaches_the_voice_wake_process()
    {
        var env = new Dictionary<string, string> { ["VA_WAKE_THRESHOLD"] = "0.55" };
        // Fake(name) looks for fake_{name}.py; the wake fixture is fake_voice_wake.py (underscore).
        var wake = new ModuleDefinition
        {
            Name = WakeModule.Name,
            Command = TestModules.FakePython,
            Args = [Path.Combine(AppContext.BaseDirectory, "fixtures", "fake_voice_wake.py")],
            WorkingDirectory = AppContext.BaseDirectory,
            IdleTimeoutSeconds = 300,
        };
        var mm = Create(TestModules.Registry(wake, _t.Fake(ModuleNames.Voice), _t.Fake(ModuleNames.Brain)), env);
        async Task<string?> Wake(string name) => (await mm.CallAsync<JsonElement>(WakeModule.Name, "env", new { name }, Timeout))
            .GetProperty("value").GetString();
        Assert.Equal("0.55", await Wake("VA_WAKE_THRESHOLD"));

        // Editing VA_WAKE_THRESHOLD restarts only voice-wake (shared env also reaches voice, which is harmless).
        await mm.CallAsync(ModuleNames.Voice, VoiceTools.Health, null, Timeout);
        await mm.CallAsync(ModuleNames.Brain, BrainTools.Health, null, Timeout);
        var voicePid = Status(ModuleNames.Voice).ProcessId;
        var brainPid = Status(ModuleNames.Brain).ProcessId;
        var restarted = await mm.UpdateEnvironmentAsync(new Dictionary<string, string> { ["VA_WAKE_THRESHOLD"] = "0.60" });
        Assert.Equal([WakeModule.Name], restarted);
        Assert.Equal("0.60", await Wake("VA_WAKE_THRESHOLD"));
        Assert.Equal(voicePid, Status(ModuleNames.Voice).ProcessId);
        Assert.Equal(brainPid, Status(ModuleNames.Brain).ProcessId);
    }
}
