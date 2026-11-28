using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using Xunit;

namespace VoiceAssistant.Core.Tests;

/// <summary>
/// End-to-end chain from the host's MCP client, no cloud keys:
/// question (text; STT lands in the same HandleUserTextAsync) → personality.compose → brain.complete (real module) →
/// reply line (the UI field) → voice.speak (fake voice records the text). Requires modules/*/.venv.
/// </summary>
public sealed class ChainTests : IAsyncLifetime
{
    private static readonly string RepoRoot = FindRepoRoot();
    private readonly string _dir = Path.Combine(Path.GetTempPath(), "va-chain-" + Guid.NewGuid().ToString("N"));
    private string SpeakLog => Path.Combine(_dir, "speak.log");
    private ModuleManager _mm = null!;

    private static string FindRepoRoot()
    {
        for (var d = new DirectoryInfo(AppContext.BaseDirectory); d != null; d = d.Parent)
            if (Directory.Exists(Path.Combine(d.FullName, "modules")) && Directory.Exists(Path.Combine(d.FullName, "host")))
                return d.FullName;
        throw new DirectoryNotFoundException("repo root");
    }

    private static string Py(string module) => Path.Combine(RepoRoot, "modules", module, ".venv",
        OperatingSystem.IsWindows() ? "Scripts\\python.exe" : "bin/python");

    public Task InitializeAsync()
    {
        Directory.CreateDirectory(_dir);
        var noKeys = new Dictionary<string, string>
        {
            ["NVIDIA_API_KEY"] = "", ["GEMINI_API_KEY"] = "", ["OPENROUTER_API_KEY"] = "",
            ["BRAIN_CONFIG"] = "", ["BRAIN_PROVIDER_ORDER"] = "",
        };
        ModuleDefinition Real(string name, string pyModule, string dir, Dictionary<string, string> env) => new()
        {
            Name = name, Command = Py(dir), Args = ["-m", pyModule],
            WorkingDirectory = Path.Combine(RepoRoot, "modules", dir), Env = env,
        };
        _mm = new ModuleManager(new ModuleRegistry
        {
            IdleCheckIntervalSeconds = 1,
            Modules =
            [
                Real(ModuleNames.Personality, "va_personality", "personality", new() { ["VA_DATA_DIR"] = _dir }),
                Real(ModuleNames.Memory, "va_memory", "memory", new() { ["VA_DATA_DIR"] = _dir }),
                // WorkingDirectory = temp: a stray brain.toml in the module dir must not change the test.
                new ModuleDefinition
                {
                    Name = ModuleNames.Brain, Command = Py("brain"), Args = ["-m", "va_brain"],
                    WorkingDirectory = _dir, Env = noKeys,
                },
                new ModuleDefinition
                {
                    Name = ModuleNames.Voice, Command = Py("brain"),
                    Args = [Path.Combine(AppContext.BaseDirectory, "fixtures", "fake_voice.py")],
                    WorkingDirectory = _dir, Env = new() { ["FAKE_VOICE_LOG"] = SpeakLog },
                },
            ],
        });
        return Task.CompletedTask;
    }

    public async Task DisposeAsync()
    {
        await _mm.DisposeAsync();
        try { Directory.Delete(_dir, true); } catch { /* ignore */ }
    }

    private static (AssistantPipeline p, List<ChatLine> lines, List<string> errors, List<AssistantState> states) Make(ModuleManager mm)
    {
        var p = new AssistantPipeline(mm, new PipelineOptions { SpeakReplies = true });
        var lines = new List<ChatLine>();
        var errors = new List<string>();
        var states = new List<AssistantState>();
        p.LineAdded += lines.Add;
        p.ErrorOccurred += errors.Add;
        p.StateChanged += states.Add;
        return (p, lines, errors, states);
    }

    [Fact]
    public async Task Time_question_goes_through_brain_to_reply_line_and_voice_speak()
    {
        var (p, lines, errors, states) = Make(_mm);

        var reply = await p.HandleUserTextAsync("Который час?", speak: true);

        Assert.Empty(errors);
        Assert.Equal("навык · time", lines.Last().Meta);
        Assert.Matches(@"\d{1,2}:\d{2}", lines.Last().Text);
        Assert.Equal(reply, (await File.ReadAllLinesAsync(SpeakLog)).Single()); // voice.speak got the spoken text
        Assert.Equal([AssistantState.Thinking, AssistantState.Speaking, AssistantState.Idle],
            states.Distinct().ToArray());
    }

    [Theory]
    [InlineData("exposed")] // the host sees "PortAudioError: …"
    [InlineData("hidden")]  // the SDK hides it: bare "Error executing tool listen.start", recognised on the 2nd failure
    public async Task Missing_input_device_sets_mic_flag_and_clears_after_pickup(string mode)
    {
        var micFile = Path.Combine(_dir, "mic.txt");
        await File.WriteAllTextAsync(micFile, mode);
        var mm = new ModuleManager(new ModuleRegistry
        {
            IdleCheckIntervalSeconds = 1,
            Modules =
            [
                new ModuleDefinition
                {
                    Name = ModuleNames.Voice, Command = Py("brain"),
                    Args = [Path.Combine(AppContext.BaseDirectory, "fixtures", "fake_voice.py")],
                    WorkingDirectory = _dir,
                    Env = new() { ["FAKE_VOICE_LOG"] = SpeakLog, ["FAKE_MIC_FILE"] = micFile },
                },
            ],
        });
        try
        {
            var (p, _, errors, states) = Make(mm);
            var flags = new List<bool>();
            p.MicUnavailableChanged += flags.Add;
            using var cts = new CancellationTokenSource();
            var loop = p.RunWakeLoopAsync(cts.Token);

            await Until(() => p.MicUnavailable, seconds: 20);   // listen.start failed with the device error
            if (mode == "exposed")
            {
                Assert.Empty(errors);                                // not an error line…
                Assert.DoesNotContain(AssistantState.Error, states); // …and not the Error state
            }
            Assert.Equal(AssistantState.Idle, p.State);

            await File.WriteAllTextAsync(micFile, "ok");        // the mic is plugged in: the 3 s retry opens it
            await Until(() => !p.MicUnavailable, seconds: 15);
            Assert.Equal([true, false], flags);

            cts.Cancel();
            await loop;
        }
        finally { await mm.DisposeAsync(); }
    }

    private static async Task Until(Func<bool> cond, int seconds = 10)
    {
        var end = DateTime.UtcNow.AddSeconds(seconds);
        while (!cond())
        {
            if (DateTime.UtcNow > end) throw new TimeoutException("condition not reached");
            await Task.Delay(50);
        }
    }

    [Theory]
    [InlineData("sounddevice.PortAudioError: Error querying device -1", true)]
    [InlineData("No Default Input Device Available", true)]
    [InlineData("no_microphone", true)]
    [InlineData("device_unavail", true)]
    [InlineData("Module 'brain' timed out", false)]
    [InlineData("", false)]
    public void Device_errors_are_recognised(string message, bool expected) =>
        Assert.Equal(expected, AssistantPipeline.LooksLikeNoMicrophone(message));

    [Fact]
    public async Task Free_question_without_keys_is_honest_reply_in_field_and_is_spoken()
    {
        var (p, lines, errors, _) = Make(_mm);

        var reply = await p.HandleUserTextAsync("Расскажи про себя", speak: true);

        Assert.Empty(errors);
        Assert.Equal("Мозги не настроены", lines.Last().Meta);
        Assert.Contains("NVIDIA_API_KEY", lines.Last().Text);
        Assert.Equal(reply, (await File.ReadAllLinesAsync(SpeakLog)).Single());
    }
}
