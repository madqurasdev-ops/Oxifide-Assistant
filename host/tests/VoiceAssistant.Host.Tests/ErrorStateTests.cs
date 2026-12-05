using System.Text.Json;
using Avalonia.Headless.XUnit;
using Avalonia.Threading;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Host.Controls;
using VoiceAssistant.Host.Services;
using VoiceAssistant.Host.ViewModels;
using Xunit;

namespace VoiceAssistant.Host.Tests;

/// <summary>SPEC-ADDENDUM-errors: the three inline error states (no key, no microphone, no CUDA) and masked key fields.</summary>
public class ErrorStateTests
{
    private static readonly ProviderKeyStatus[] NoKeys = [new("nvidia", false), new("gemini", false), new("openrouter", false)];

    private static ModuleStatusViewModel Row(MainViewModel vm, string name) => vm.Modules.Single(m => m.Name == name);

    // ---- 1. no key ----------------------------------------------------------------------------

    [AvaloniaFact]
    public void No_key_shows_banner_and_dim_brain_row_but_calm_lamp_and_tray()
    {
        var vm = Fixtures.MainVm(out _, out _, out _, NoKeys);
        Assert.True(vm.IsNoKeyBanner);
        Assert.Equal("Нет ключа облачного провайдера.", vm.NoKeyBannerText);
        var brain = Row(vm, ModuleNames.Brain);
        Assert.Equal("нет ключа", brain.ShownStateText);
        Assert.False(brain.NoteIsError); // dim, not an alarm
        Assert.Equal(LampState.Idle, vm.LampState);
        Assert.Equal("Скажи «Артём»", vm.StateText);
        Assert.Equal("Артём · нет ключа Мозгов", vm.TrayToolTip);
        Assert.Equal("Микрофон: включён", vm.TrayMicText); // the tray menu itself is unchanged
    }

    [AvaloniaFact]
    public void Banner_action_opens_settings_at_the_key_fields()
    {
        var vm = Fixtures.MainVm(out _, out _, out _, NoKeys);
        var scrolled = 0;
        vm.ScrollToKeysRequested += () => scrolled++;
        vm.OpenKeysCommand.Execute(null);
        Assert.Equal(MainTab.Settings, vm.ActiveTab);
        Assert.Equal(1, scrolled);
    }

    [AvaloniaFact]
    public void Ollama_switched_on_but_unreported_does_not_claim_no_key()
    {
        var vm = Fixtures.MainVm(out _, out _, out _, NoKeys);
        vm.Settings.BrainOllama = true;
        Assert.False(vm.IsNoKeyBanner);
        vm.Settings.UpdateKeys([.. NoKeys, new ProviderKeyStatus("ollama", false, IsLocal: true)]);
        Assert.True(vm.IsNoKeyBanner);
        Assert.Equal("Ollama не отвечает.", vm.NoKeyBannerText);
        Assert.Equal("локальная модель не отвечает", Row(vm, ModuleNames.Brain).ShownStateText);
    }

    [AvaloniaFact]
    public void Saved_key_goes_to_env_file_clears_banner_and_is_never_shown()
    {
        const string secret = "nvapi-SECRET-1234567890";
        var dir = Directory.CreateTempSubdirectory("va-env-");
        var envPath = Path.Combine(dir.FullName, ".env");
        File.WriteAllText(envPath, "# mine\nGEMINI_API_KEY=old\nOTHER=1\n");
        var moduleEnv = new Dictionary<string, string>();
        var memory = new FakeMemory();
        var settings = new SettingsViewModel(new SettingsStore(Fixtures.TempSettingsPath()), new HostSettings(), memory,
            NoKeys, new EnvFileKeyStore(envPath, moduleEnv));
        var messages = new List<string>();
        settings.SystemMessage += messages.Add;
        var restarts = 0;
        settings.KeysChanged += () => restarts++;
        Assert.True(settings.NoProvider);

        var nvidia = settings.Providers.Single(p => p.Id == "nvidia");
        Assert.Equal("вставь ключ", nvidia.KeyWatermark);
        nvidia.KeyInput = secret;
        nvidia.SaveKeyCommand.Execute(null);

        Assert.Contains($"NVIDIA_API_KEY={secret}", File.ReadAllText(envPath));
        Assert.Contains("# mine", File.ReadAllText(envPath)); // other lines survive
        Assert.Equal(secret, moduleEnv["NVIDIA_API_KEY"]);
        Assert.Equal("", nvidia.KeyInput);                      // field cleared…
        Assert.True(nvidia.HasKey);
        Assert.DoesNotContain(secret, nvidia.KeyWatermark);     // …and the key is not read back anywhere
        Assert.DoesNotContain(messages, m => m.Contains(secret));
        Assert.False(settings.NoProvider);
        Assert.Equal(1, restarts);

        nvidia.RemoveKeyCommand.Execute(null);
        Assert.DoesNotContain("NVIDIA_API_KEY", File.ReadAllText(envPath));
        Assert.False(moduleEnv.ContainsKey("NVIDIA_API_KEY"));
        Assert.True(settings.NoProvider);
    }

    [Fact]
    public void Dotenv_upsert_keeps_comments_and_replaces_in_place()
    {
        var path = Path.Combine(Directory.CreateTempSubdirectory("va-env-").FullName, ".env");
        DotEnv.Upsert(path, "A", "1");
        DotEnv.Upsert(path, "B", "2");
        DotEnv.Upsert(path, "A", "3");
        Assert.Equal(["A=3", "B=2"], File.ReadAllLines(path));
        DotEnv.Upsert(path, "A", null);
        Assert.Equal(["B=2"], File.ReadAllLines(path));
    }

    // ---- 2. no microphone ---------------------------------------------------------------------

    [AvaloniaFact]
    public void No_mic_is_its_own_state_not_mute()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        vm.MicUnavailable = true;
        Assert.True(vm.MicEnabled);                               // the user did not switch it off
        Assert.Equal("Нет микрофона · «Артём» не слышит", vm.StateText);
        Assert.True(vm.IsNoMicBanner);
        Assert.True(vm.ShowMicErrorDot);
        Assert.Equal(LampState.Idle, vm.LampState);               // not the Muted lamp
        Assert.Equal("нет микрофона", Row(vm, ModuleNames.Voice).ShownStateText);
        Assert.True(Row(vm, ModuleNames.Voice).NoteIsError);
        Assert.Equal("Нет микрофона", vm.MicText);
        Assert.Equal("Нет микрофона", vm.ShortStateText);         // pill
        Assert.Equal("Артём · нет микрофона", vm.TrayToolTip);
        Assert.Equal("Микрофон: включён", vm.TrayMicText);        // never "включён → выключен" behind the user's back

        vm.MicUnavailable = false;
        Assert.Equal("Скажи «Артём»", vm.StateText);
        Assert.False(vm.IsNoMicBanner);
        Assert.Null(Row(vm, ModuleNames.Voice).NoteText);
    }

    [AvaloniaFact]
    public void Muting_wins_the_header_but_not_the_tray_while_the_device_is_missing()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        vm.MicUnavailable = true;
        vm.MicEnabled = false;
        Assert.Equal("Микрофон выключен · «Артём» не слышит", vm.StateText);
        Assert.Equal(LampState.Muted, vm.LampState);
        Assert.False(vm.IsNoMicBanner);                  // no banner/dots for a muted mic…
        Assert.Equal(TrayIconKind.Error, vm.TrayIcon);   // …but the tray says what is really wrong (error > muted)
        Assert.Equal("Артём · нет микрофона", vm.TrayToolTip);
    }

    // ---- 3. no CUDA ---------------------------------------------------------------------------

    [AvaloniaFact]
    public void No_cuda_is_a_muted_note_not_an_error()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        using var doc = JsonDocument.Parse("""
            {"tts":{"engine_requested":"xtts","engine_active":"piper",
             "fallback":{"code":"no_cuda","message":"CUDA is not available to torch 2.4","ts":1764300000}}}
            """);
        vm.Settings.SetTtsFallback(VoiceStatusService.ParseFallback(doc.RootElement));

        Assert.Equal("Piper (XTTS недоступен: нет CUDA)", vm.Settings.VoiceStatusLine);
        Assert.Equal("недоступен: нет CUDA", vm.Settings.TtsFallbackText);
        Assert.Equal("CUDA is not available to torch 2.4", vm.Settings.TtsFallbackTip);
        Assert.False(vm.IsNoKeyBanner || vm.IsNoMicBanner);   // no banner
        Assert.Equal(LampState.Idle, vm.LampState);           // no error colour anywhere
        Assert.Null(Row(vm, ModuleNames.Voice).NoteText);

        vm.Settings.SetTtsFallback(null);
        Assert.Null(vm.Settings.VoiceStatusLine);
        Assert.Null(vm.Settings.TtsFallbackText);
    }

    [Theory]
    [InlineData("no_cuda", "нет CUDA")]
    [InlineData("no_reference", "нет референса")]
    [InlineData("coqui_tts_missing", "нет пакета coqui-tts")]
    [InlineData("xtts_model_missing", "нет файлов модели XTTS")]
    [InlineData("xtts_load_failed", "не удалось загрузить XTTS")]
    [InlineData("xtts_failed", "сбой синтеза XTTS")]
    public void Fallback_codes_have_short_russian_reasons(string code, string reason)
    {
        using var status = JsonDocument.Parse("{\"tts\":{\"fallback\":{\"code\":\"" + code + "\",\"message\":\"m\",\"ts\":1}}}");
        Assert.Equal(reason, VoiceStatusService.ParseFallback(status.RootElement)!.Reason);
        // notifications/voice/tts_fallback (contract 06e6541): reason == fallback.code
        using var ev = JsonDocument.Parse("{\"event\":\"voice/tts_fallback\",\"from\":\"xtts\",\"to\":\"piper\",\"reason\":\"" + code + "\",\"message\":\"m\"}");
        var info = VoiceStatusService.ParseFallbackEvent(ev.RootElement)!;
        Assert.Equal(code, info.Code);
        Assert.Equal(reason, info.Reason);
    }

    // ---- lamp: idle is static, pulses only change opacity -------------------------------------

    [AvaloniaFact]
    public void Lamp_pulses_only_while_something_happens()
    {
        var lamp = new LampIndicator { Width = 44, Height = 44 };
        var w = new Avalonia.Controls.Window { Content = lamp };
        w.Show();
        foreach (var (state, pulses) in new[]
                 {
                     (LampState.Idle, false), (LampState.Muted, false), (LampState.Error, false),
                     (LampState.Listen, true), (LampState.Think, true), (LampState.Speak, true),
                 })
        {
            lamp.State = state;
            Assert.Equal(pulses, lamp.IsPulsing);
        }
        lamp.State = LampState.Idle;
        Assert.Equal(1.0, lamp.Opacity);
        w.Close();
    }

    // ---- design review r2 ---------------------------------------------------------------------

    [AvaloniaTheory]
    [InlineData(AssistantState.Listening, "voice", true)]
    [InlineData(AssistantState.Speaking, "voice", true)]
    [InlineData(AssistantState.Thinking, "brain", true)]
    [InlineData(AssistantState.Thinking, "voice", false)]
    [InlineData(AssistantState.Listening, "brain", false)]
    [InlineData(AssistantState.Idle, "voice", false)]
    [InlineData(AssistantState.Idle, "brain", false)]
    public void Module_rows_follow_the_assistant_phase(AssistantState state, string module, bool working)
    {
        var vm = Fixtures.MainVm(out _, out _, out _); // processes are not started: every row is asleep
        vm.State = state;
        var row = Row(vm, module);
        Assert.Equal(working ? "работает" : (module == "brain" ? "спят" : "спит"), row.ShownStateText);
        vm.State = AssistantState.Idle;
        Assert.DoesNotContain(vm.Modules, m => m.ShownStateText == "работает");
    }

    [AvaloniaFact]
    public void Phase_does_not_hide_a_note_or_a_crash()
    {
        var vm = Fixtures.MainVm(out _, out _, out _, NoKeys);
        vm.State = AssistantState.Thinking;
        Assert.Equal("нет ключа", Row(vm, "brain").ShownStateText); // the note wins
    }

    [AvaloniaFact]
    public void Key_field_placeholder_is_plain_until_a_key_is_set()
    {
        var vm = Fixtures.MainVm(out _, out _, out _, NoKeys);
        var gemini = vm.Settings.Providers.Single(p => p.Id == "gemini");
        Assert.Equal("вставь ключ", gemini.KeyWatermark);   // empty field, no key: words, not dots
        Assert.Equal("", gemini.KeyInput);
        vm.Settings.UpdateKeys([new("nvidia", true), new("gemini", false), new("openrouter", false)]);
        Assert.Equal("••••••••••••", vm.Settings.Providers.Single(p => p.Id == "nvidia").KeyWatermark); // dots only when set
        Assert.Equal("вставь ключ", gemini.KeyWatermark);
    }

    [AvaloniaFact]
    public void Xtts_is_disabled_only_for_no_cuda()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        var s = vm.Settings;
        Assert.True(s.XttsEnabled);
        s.SetTtsFallback(new TtsFallbackInfo("no_cuda", "нет CUDA", null));
        Assert.False(s.XttsEnabled);
        s.IsXtts = true;                       // a click on the disabled option does not select it
        Assert.Equal("piper", s.TtsEngine);
        s.SetTtsFallback(new TtsFallbackInfo("no_reference", "нет референса", null));
        Assert.True(s.XttsEnabled);            // other causes keep XTTS selectable (it fixes itself with a reference)
        s.IsXtts = true;
        Assert.Equal("xtts", s.TtsEngine);
        s.SetTtsFallback(null);
        Assert.True(s.XttsEnabled);
    }

    [AvaloniaFact]
    public void Disabled_xtts_radio_is_really_disabled_in_the_window()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        vm.Settings.SetTtsFallback(new TtsFallbackInfo("no_cuda", "нет CUDA", null));
        vm.ActiveTab = MainTab.Settings;
        var w = new VoiceAssistant.Host.Views.MainWindow { DataContext = vm };
        w.Show();
        var radios = Avalonia.VisualTree.VisualExtensions.GetVisualDescendants(w)
            .OfType<Avalonia.Controls.RadioButton>().Where(r => r.GroupName == "tts").ToList();
        Assert.Equal(2, radios.Count);
        Assert.True(radios[0].IsEnabled);   // Piper
        Assert.False(radios[1].IsEnabled);  // XTTS-v2
        w.Close();
    }

    // ---- tray icon (SPEC-ADDENDUM-errors §5) ---------------------------------------------------

    [AvaloniaFact]
    public void Tray_icon_priority_is_error_then_muted_then_normal()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        Assert.Equal(TrayIconKind.Normal, vm.TrayIcon);

        vm.MicEnabled = false;
        Assert.Equal(TrayIconKind.Muted, vm.TrayIcon);

        vm.MicUnavailable = true;                        // no input device, even while muted
        Assert.Equal(TrayIconKind.Error, vm.TrayIcon);
        vm.MicEnabled = true;
        Assert.Equal(TrayIconKind.Error, vm.TrayIcon);   // error has no strike-through: it is not the muted icon
        vm.MicUnavailable = false;
        Assert.Equal(TrayIconKind.Normal, vm.TrayIcon);
    }

    [AvaloniaFact]
    public void Tray_error_for_no_key_only_when_llm_free_skills_are_off()
    {
        var vm = Fixtures.MainVm(out _, out _, out _, NoKeys);
        Assert.True(vm.Settings.NoProvider);
        Assert.True(vm.Settings.BrainLocalSkills);
        Assert.Equal(TrayIconKind.Normal, vm.TrayIcon);          // skills still answer: normal icon, tooltip says why
        Assert.Equal("Артём · нет ключа Мозгов", vm.TrayToolTip);
        vm.Settings.BrainLocalSkills = false;
        Assert.Equal(TrayIconKind.Error, vm.TrayIcon);
        Assert.Equal("Артём · нет ключа Мозгов", vm.TrayToolTip);
    }

    [AvaloniaFact]
    public void Tray_error_for_a_crashed_module_and_never_for_no_cuda()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        vm.Settings.SetTtsFallback(new TtsFallbackInfo("no_cuda", "нет CUDA", "m"));
        Assert.Equal(TrayIconKind.Normal, vm.TrayIcon);           // degradation, not an alarm
        Assert.Equal("Артём · голос: Piper", vm.TrayToolTip);

        vm.Modules.Single(m => m.Name == ModuleNames.Brain)
            .Update(new ModuleStatus(ModuleNames.Brain, "Мозги", ModuleState.Crashed, null, null, null, "boom", 0));
        Assert.Equal(TrayIconKind.Error, vm.TrayIcon);
        Assert.StartsWith("Артём · модуль не отвечает", vm.TrayToolTip);
    }

    [AvaloniaTheory]
    [InlineData(TrayIconKind.Normal, "tray.ico")]
    [InlineData(TrayIconKind.Muted, "tray-muted.ico")]
    [InlineData(TrayIconKind.Error, "tray-error.ico")]
    public void Tray_assets_exist_for_every_variant(TrayIconKind kind, string file)
    {
        Assert.Equal(file, App.TrayAsset(kind));
        Assert.True(Avalonia.Platform.AssetLoader.Exists(new Uri("avares://VoiceAssistant.Host/Assets/" + file)));
    }

    /// <summary>
    /// The supervisor publishes ModuleState.Crashed (start failed: no executable). That must reach the tray error
    /// icon via StatusChanged → OnModuleStatus, not only via a test calling Update() on the row.
    /// </summary>
    [AvaloniaFact]
    public async Task Supervisor_crash_reaches_the_tray_error_icon()
    {
        var vm = Fixtures.MainVm(out _, out _, out var modules);
        Assert.Equal(TrayIconKind.Normal, vm.TrayIcon);
        try { await modules.GetClientAsync(ModuleNames.Brain); }
        catch (Exception) { /* command in the fixture does not exist */ }
        for (var i = 0; i < 10; i++) Dispatcher.UIThread.RunJobs();
        Assert.Equal(ModuleState.Crashed, Row(vm, ModuleNames.Brain).State);
        Assert.Equal(TrayIconKind.Error, vm.TrayIcon);
        Assert.StartsWith("Артём · модуль не отвечает", vm.TrayToolTip);
    }
}
