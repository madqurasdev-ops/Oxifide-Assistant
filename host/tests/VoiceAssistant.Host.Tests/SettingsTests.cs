using System.Text.Json;
using VoiceAssistant.Host.Services;
using VoiceAssistant.Host.ViewModels;
using Xunit;

namespace VoiceAssistant.Host.Tests;

public class SettingsTests
{
    private static readonly ProviderKeyStatus[] NoKeys = [new("nvidia", false), new("gemini", false), new("openrouter", false)];

    [Fact]
    public void Defaults_match_spec()
    {
        var s = new HostSettings();
        Assert.Equal("base", s.SttModel);
        Assert.Equal("piper", s.TtsEngine);
        Assert.Equal(0.50, s.WakeThreshold);
        Assert.Equal(70, s.MusicVolume);
        Assert.True(s.BrainLocalSkills);
        Assert.False(s.BrainOllama);
        Assert.True(s.WakeWordEnabled);
        Assert.True(s.SpeakReplies);
        Assert.True(new VoiceAssistant.Core.Pipeline.PipelineOptions().WakeWordEnabled);
    }

    [Fact]
    public void Env_overrides_wake_word_even_when_file_exists()
    {
        var path = Fixtures.TempSettingsPath();
        var store = new SettingsStore(path);
        store.Save(new HostSettings { WakeWordEnabled = false, SttModel = "small" });
        var loaded = store.Load(new Dictionary<string, string> { [EnvKeys.WakeWordEnabled] = "1" });
        Assert.True(loaded.WakeWordEnabled);
        Assert.Equal("small", loaded.SttModel); // STT: file still wins over VA_STT_MODEL
    }

    [Fact]
    public void Invalid_stt_model_warns_and_falls_back_to_base()
    {
        var s = new HostSettings { SttModel = "large-v3" }.Normalized();
        Assert.Equal("base", s.SttModel);
        Assert.Contains(s.Warnings, w => w.Contains("large-v3"));
    }

    [Fact]
    public void Broken_settings_file_has_a_warning()
    {
        var path = Fixtures.TempSettingsPath();
        File.WriteAllText(path, "{ not json");
        var s = new SettingsStore(path).Load();
        Assert.Equal("base", s.SttModel);
        Assert.True(s.WakeWordEnabled);
        Assert.NotEmpty(s.Warnings);
    }

    [Fact]
    public void Normalized_clamps_and_snaps()
    {
        var s = new HostSettings { SttModel = "large", TtsEngine = "xtts-v2", WakeThreshold = 0.97, MusicVolume = 150, BrainProvider = "x" }.Normalized();
        Assert.Equal("base", s.SttModel);
        Assert.Equal("xtts", s.TtsEngine);
        Assert.Equal(0.90, s.WakeThreshold, 3);
        Assert.Equal(100, s.MusicVolume);
        Assert.Null(s.BrainProvider);
    }

    [Fact]
    public void Module_env_puts_selected_provider_first()
    {
        var env = new HostSettings { SttModel = "small", TtsEngine = "xtts", WakeThreshold = 0.35 }.ToModuleEnv("gemini");
        Assert.Equal("small", env[EnvKeys.SttModel]);
        Assert.Equal("xtts", env[EnvKeys.TtsEngine]);
        Assert.Equal("0.35", env[EnvKeys.WakeThreshold]);
        Assert.Equal("gemini,nvidia,openrouter", env[EnvKeys.BrainProviderOrder]);
        Assert.Equal("1", env[EnvKeys.BrainLocalSkills]);
    }

    [Fact]
    public void Store_roundtrip_and_seed_from_env()
    {
        var path = Fixtures.TempSettingsPath();
        var store = new SettingsStore(path);
        var seeded = store.Load(new Dictionary<string, string> { ["VA_TTS_ENGINE"] = "xtts-v2", ["VA_STT_MODEL"] = "tiny", ["BRAIN_OLLAMA"] = "1" });
        Assert.Equal("xtts", seeded.TtsEngine);
        Assert.Equal("tiny", seeded.SttModel);
        Assert.True(seeded.BrainOllama);

        store.Save(new HostSettings { SttModel = "small", BrainProvider = "openrouter" });
        var loaded = store.Load(new Dictionary<string, string> { ["VA_STT_MODEL"] = "tiny" });
        Assert.Equal("small", loaded.SttModel); // file wins over .env once it exists
        Assert.Equal("openrouter", loaded.BrainProvider);
        Assert.Contains("\"stt_model\": \"small\"", File.ReadAllText(path));
    }

    [Fact]
    public void Broken_settings_file_falls_back_to_defaults()
    {
        var path = Fixtures.TempSettingsPath();
        File.WriteAllText(path, "{ not json");
        Assert.Equal("base", new SettingsStore(path).Load().SttModel);
    }

    [Fact]
    public void Applier_reports_changed_modules_only()
    {
        var env = new Dictionary<string, string>();
        var applier = new ModuleSettingsApplier(env);
        var first = applier.Apply(new HostSettings(), "nvidia");
        Assert.Contains("voice", first);
        Assert.Contains("voice-wake", first);
        Assert.Contains("brain", first);
        Assert.Empty(applier.Apply(new HostSettings(), "nvidia"));
        Assert.Equal(["voice"], applier.Apply(new HostSettings { SttModel = "tiny" }, "nvidia"));
        Assert.Equal(["brain"], applier.Apply(new HostSettings { SttModel = "tiny", BrainOllama = true }, "nvidia"));
        Assert.False(env.ContainsKey(EnvKeys.BrainProviderOrder)); // order goes through IBrainStatus
    }

    [Fact]
    public void Wake_threshold_is_routed_to_voice_wake_in_invariant_culture()
    {
        var env = new Dictionary<string, string>();
        var applier = new ModuleSettingsApplier(env);
        applier.Apply(new HostSettings(), "nvidia");
        var changed = applier.Apply(new HostSettings { WakeThreshold = 0.55 }, "nvidia");
        Assert.Equal(["voice-wake"], changed);
        Assert.Equal("0.55", env[EnvKeys.WakeThreshold]);
    }

    [Fact]
    public void Settings_vm_defaults_and_persists_changes()
    {
        var path = Fixtures.TempSettingsPath();
        var vm = new SettingsViewModel(new SettingsStore(path), new HostSettings(), new FakeMemory(), NoKeys);
        Assert.True(vm.IsSttBase);
        Assert.True(vm.IsPiper);
        Assert.Equal("0.50", vm.WakeThresholdText);
        Assert.False(File.Exists(path)); // loading is not a change

        var changed = new List<string>();
        vm.Changed += changed.Add;
        vm.IsSttSmall = true;
        vm.IsXtts = true;
        vm.WakeThreshold = 0.65;
        Assert.Equal(["SttModel", "TtsEngine", "WakeThreshold"], changed);
        var saved = new SettingsStore(path).Load();
        Assert.Equal("small", saved.SttModel);
        Assert.Equal("xtts", saved.TtsEngine);
        Assert.Equal(0.65, saved.WakeThreshold, 3);
    }

    [Theory]
    [InlineData(true, false, true, "nvidia")]
    [InlineData(false, false, true, "openrouter")]
    [InlineData(false, false, false, "nvidia")]
    public void Effective_provider_follows_key_rule(bool nvidia, bool gemini, bool openrouter, string expected)
    {
        ProviderKeyStatus[] keys = [new("nvidia", nvidia), new("gemini", gemini), new("openrouter", openrouter)];
        Assert.Equal(expected, SettingsViewModel.EffectiveProvider(null, keys));
        var vm = new SettingsViewModel(null, new HostSettings(), new FakeMemory(), keys);
        Assert.Equal(expected, vm.BrainProvider);
        Assert.Single(vm.Providers, p => p.IsSelected);
        Assert.Equal("gemini", SettingsViewModel.EffectiveProvider("gemini", keys));
    }

    [Fact]
    public void Provider_card_shows_key_status_only()
    {
        var vm = new SettingsViewModel(null, new HostSettings(), new FakeMemory(),
            [new("nvidia", true), new("gemini", false), new("openrouter", true)]);
        Assert.Equal(["ключ есть", "ключ не задан", "ключ есть"], vm.Providers.Select(p => p.KeyText));
        vm.Providers[1].SelectCommand.Execute(null);
        Assert.Equal("gemini", vm.BrainProvider);
        Assert.Equal(["gemini", "nvidia", "openrouter"], vm.ProviderOrder);
    }

    [Fact]
    public async Task Clear_all_needs_confirmation()
    {
        var memory = new FakeMemory();
        var vm = new SettingsViewModel(null, new HostSettings(), memory, NoKeys);
        var messages = new List<string>();
        vm.SystemMessage += messages.Add;
        vm.AskClearAllCommand.Execute(null);
        Assert.True(vm.IsConfirmClearOpen);
        Assert.Equal(0, memory.ClearCalls);
        vm.CancelClearAllCommand.Execute(null);
        Assert.False(vm.IsConfirmClearOpen);
        vm.AskClearAllCommand.Execute(null);
        await vm.ConfirmClearAllCommand.ExecuteAsync(null);
        Assert.Equal(1, memory.ClearCalls);
        Assert.False(vm.IsConfirmClearOpen);
        Assert.Contains(messages, m => m.Contains("не подтвердил")); // FakeMemory returns false (was the "не подключено" stub text)
    }

    [Fact]
    public void Memory_card_texts()
    {
        var vm = new SettingsViewModel(null, new HostSettings(), new FakeMemory(), NoKeys);
        vm.SetMemoryStats(new MemoryStats(24, DateTimeOffset.Now.Date.AddHours(9).AddMinutes(40), true));
        Assert.Equal("24 фрагмента", vm.MemoryCountText);
        Assert.Equal("Последняя суммаризация: сегодня, 09:40", vm.MemorySummaryText);
        vm.SetMemoryStats(new MemoryStats(11, null, true));
        Assert.Equal("11 фрагментов", vm.MemoryCountText);
        Assert.EndsWith("ещё не было", vm.MemorySummaryText);
    }

    [Fact]
    public void Providers_status_parsing()
    {
        using var doc = JsonDocument.Parse("""
        {"order":["nvidia","ollama"],"providers":[
          {"name":"nvidia","has_key":true,"local":false},
          {"name":"ollama","has_key":false,"local":true}]}
        """);
        var list = BrainStatusService.ParseProviders(doc.RootElement);
        Assert.Equal(2, list.Count);
        Assert.True(list[0].HasKey);
        Assert.True(list[1].IsLocal);
    }

    [Fact]
    public void Tts_fallback_parsing()
    {
        using var a = JsonDocument.Parse("""{"tts":{"engine":"piper","fallback":"нет референса VA_VOICE_REF"}}""");
        using var b = JsonDocument.Parse("""{"tts":{"engine":"xtts","fallback":null}}""");
        Assert.Equal("нет референса VA_VOICE_REF", VoiceStatusService.ParseFallback(a.RootElement)!.Reason);
        Assert.Null(VoiceStatusService.ParseFallback(b.RootElement));
    }

    [Fact]
    public void Brain_loading_bar()
    {
        var l = new BrainLoadingViewModel();
        l.Start();
        l.Tick(TimeSpan.FromSeconds(3.1));
        Assert.Equal(0.62, l.Progress, 2);
        Assert.Equal("3,1 с из ~5", l.Caption);
        l.Tick(TimeSpan.FromSeconds(6));
        Assert.Equal(1.0, l.Progress);
        Assert.Equal("Ещё немного…", l.Message);
        l.Stop();
        Assert.False(l.IsActive);
    }

    [Theory]
    [InlineData(1, "1 фрагмент")]
    [InlineData(3, "3 фрагмента")]
    [InlineData(12, "12 фрагментов")]
    [InlineData(21, "21 фрагмент")]
    public void Plural_fragments(int n, string text) => Assert.Equal(text, Plural.Fragments(n));
}
