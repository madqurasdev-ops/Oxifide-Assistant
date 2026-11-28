using System.Collections.ObjectModel;
using System.Diagnostics;
using Avalonia.Threading;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using Avalonia.Media;
using VoiceAssistant.Host.Controls;
using VoiceAssistant.Host.Converters;
using VoiceAssistant.Host.Services;

namespace VoiceAssistant.Host.ViewModels;

public enum MainTab { Status, Settings }

/// <summary>Tray icon variants. Priority error &gt; muted &gt; normal (SPEC-ADDENDUM-errors §5).</summary>
public enum TrayIconKind { Normal, Muted, Error }

/// <summary>
/// Mainframe, tray, pill and toast all bind to this one view model. The UI only binds to the pipeline:
/// conversation logic stays in <see cref="AssistantPipeline"/>, module lifecycle in <see cref="ModuleManager"/>.
/// </summary>
public sealed partial class MainViewModel : ObservableObject, IDisposable
{
    public const long RamLimitMb = 200;
    private const int RecentCount = 5;
    private static readonly TimeSpan ToastHold = TimeSpan.FromSeconds(8);

    private readonly ModuleManager _modules;
    private readonly AssistantPipeline _pipeline;
    private readonly IBrainStatus _brain;
    private readonly IVoiceStatus? _voice;
    private readonly IMusicStatus? _music;
    private readonly ModuleSettingsApplier? _applier;
    private readonly bool _runWakeLoop;
    private readonly DispatcherTimer _refresh;
    private readonly DispatcherTimer _clock;
    private readonly DispatcherTimer _loadingTimer;
    private readonly DispatcherTimer _toastTimer;
    private readonly DispatcherTimer _applyTimer;
    private readonly Stopwatch _shift = Stopwatch.StartNew();
    private readonly Stopwatch _loadWatch = new();
    private readonly HashSet<string> _pendingChanges = [];
    private CancellationTokenSource? _wakeLoop;

    public ObservableCollection<ChatLineViewModel> Lines { get; } = [];
    public ObservableCollection<ChatLineViewModel> RecentLines { get; } = [];
    public ObservableCollection<ModuleStatusViewModel> Modules { get; } = [];
    public SettingsViewModel Settings { get; }
    public BrainLoadingViewModel Loading { get; } = new();

    [ObservableProperty] private AssistantState _state = AssistantState.Idle;
    [ObservableProperty] private string _inputText = "";
    [ObservableProperty] private bool _micEnabled;
    [ObservableProperty] private bool _speakReplies = true;
    [ObservableProperty] private string _hostMemory = "";
    [ObservableProperty] private bool _isOverRamLimit;
    [ObservableProperty] private string? _lastError;
    [ObservableProperty] private MainTab _activeTab = MainTab.Status;
    [ObservableProperty] private bool _isWindowVisible = true;
    [ObservableProperty] private string _clockText = DateTime.Now.ToString("HH:mm");
    [ObservableProperty] private string _shiftText = "смена 00:00";
    [ObservableProperty] private bool _isToastVisible;
    [ObservableProperty] private string _toastText = "Скажи «Артём»";
    [ObservableProperty] private string? _toastTitleOverride;
    [ObservableProperty] private int _activeTimers;
    /// <summary>No input device (SPEC-ADDENDUM-errors §3). Distinct from mute: the user did not switch the mic off.</summary>
    [ObservableProperty] private bool _micUnavailable;

    /// <summary>Pill / toast asked to bring up the Mainframe.</summary>
    public event Action? ShowWindowRequested;
    /// <summary>«Открыть» on the memory card: Settings tab scrolled to the memory block.</summary>
    public event Action? ScrollToMemoryRequested;
    /// <summary>Banner «Открыть настройки»: Settings tab scrolled to the provider key fields.</summary>
    public event Action? ScrollToKeysRequested;

    public MainViewModel(ModuleManager modules, AssistantPipeline pipeline, SettingsViewModel settings,
        IBrainStatus brain, ModuleSettingsApplier? applier = null, IVoiceStatus? voice = null, bool runWakeLoop = true,
        IMusicStatus? music = null)
    {
        _voice = voice;
        _music = music;
        _modules = modules;
        _pipeline = pipeline;
        _brain = brain;
        _applier = applier;
        _runWakeLoop = runWakeLoop;
        Settings = settings;
        foreach (var s in modules.GetStatuses())
            Modules.Add(new ModuleStatusViewModel(s, StartModuleAsync, StopModuleAsync));

        pipeline.StateChanged += s => Dispatcher.UIThread.Post(() => State = s);
        pipeline.LineAdded += l => Dispatcher.UIThread.Post(() => AddLine(l));
        pipeline.ErrorOccurred += e => Dispatcher.UIThread.Post(() =>
        {
            LastError = e;
            AddLine(new ChatLine("system", e, DateTimeOffset.Now));
        });
        pipeline.TimerFired += t => Dispatcher.UIThread.Post(() => OnTimerFired(t));
        // No microphone / voice packages / models (permanent): the wake loop stops, the mic goes off = text mode.
        // The reason is already in the chat via ErrorOccurred; the owner can switch the mic on again later.
        pipeline.VoiceInputUnavailable += _ => Dispatcher.UIThread.Post(() => MicEnabled = false);
        modules.StatusChanged += s => Dispatcher.UIThread.Post(() => OnModuleStatus(s));
        modules.Log += (m, line) => Debug.WriteLine($"[{m}] {line}");
        // notifications/voice/tts_fallback (contract int/contracts-voice-tts 06e6541): {from,to,reason,message}, reason =
        // models.status.tts.fallback.code. Show it at once, then confirm from models.status (the source of truth).
        pipeline.VoiceEvent += (ev, payload) =>
        {
            if (ev != "voice/tts_fallback") return;
            var info = VoiceStatusService.ParseFallbackEvent(payload);
            Dispatcher.UIThread.Post(() =>
            {
                if (info is not null) Settings.SetTtsFallback(info);
                _ = RefreshVoiceStatusAsync();
            });
        };
        pipeline.MicUnavailableChanged += v => Dispatcher.UIThread.Post(() => MicUnavailable = v);
        settings.Changed += OnSettingChanged;
        settings.KeysChanged += () => _ = RestartBrainForKeysAsync();
        settings.PropertyChanged += (_, e) =>
        {
            if (e.PropertyName is nameof(SettingsViewModel.NoProvider) or nameof(SettingsViewModel.NoProviderText)
                or nameof(SettingsViewModel.BrainLocalSkills))
            {
                ApplyModuleNotes();
                RaiseStateTexts();
                OnPropertyChanged(nameof(TrayToolTip));
            }
            else if (e.PropertyName == nameof(SettingsViewModel.VoiceStatusLine)) OnPropertyChanged(nameof(TrayToolTip));
        };
        pipeline.Options.PrewarmMusic = settings.MusicEnabled;
        pipeline.Options.DuckMusic = settings.MusicEnabled;
        settings.SystemMessage += m => AddLine(new ChatLine("system", m, DateTimeOffset.Now));

        _refresh = new DispatcherTimer(TimeSpan.FromSeconds(4), DispatcherPriority.Background, (_, _) => Refresh());
        _clock = new DispatcherTimer(TimeSpan.FromSeconds(15), DispatcherPriority.Background, (_, _) => TickClock());
        _loadingTimer = new DispatcherTimer(TimeSpan.FromMilliseconds(100), DispatcherPriority.Background,
            (_, _) => Loading.Tick(_loadWatch.Elapsed));
        _loadingTimer.Stop();
        _toastTimer = new DispatcherTimer(ToastHold, DispatcherPriority.Background, (_, _) => OnToastTimeout());
        _toastTimer.Stop();
        _applyTimer = new DispatcherTimer(TimeSpan.FromMilliseconds(700), DispatcherPriority.Background, (_, _) => _ = ApplyPendingAsync());
        _applyTimer.Stop();
        _refresh.Start();
        _clock.Start();
        Refresh();
        TickClock();

        // Always-on wake word: the mic is on at launch whenever PipelineOptions.WakeWordEnabled (default true).
        SpeakReplies = pipeline.Options.SpeakReplies;
        MicEnabled = pipeline.Options.WakeWordEnabled;
        _ = RefreshKeysAsync();
        ApplyModuleNotes();
    }

    // ---- derived text -------------------------------------------------------------------------

    public bool IsStatusTab => ActiveTab == MainTab.Status;
    public bool IsSettingsTab => ActiveTab == MainTab.Settings;
    public bool IsSpeaking => State == AssistantState.Speaking;

    public LampState LampState =>
        !MicEnabled ? LampState.Muted
        : Loading.IsActive ? LampState.Loading
        : State switch
        {
            AssistantState.Listening => LampState.Listen,
            AssistantState.Thinking => LampState.Think,
            AssistantState.Speaking => LampState.Speak,
            AssistantState.Error => LampState.Error,
            _ => LampState.Idle,
        };

    /// <summary>Header status line (texts fixed by UI-SPEC §8.1).</summary>
    public string StateText =>
        Loading.IsActive ? "Загрузка Мозгов"
        : State switch
        {
            AssistantState.Listening => "Слушает",
            AssistantState.Thinking => "Думает",
            AssistantState.Speaking => "Говорит",
            AssistantState.Error => "Ошибка · " + ShortReason(LastError),
            _ when !MicEnabled => "Микрофон выключен · «Артём» не слышит",
            _ when MicUnavailable => "Нет микрофона · «Артём» не слышит",
            _ => "Скажи «Артём»", // the mic status is added only when something is wrong (mute, no device)
        };

    /// <summary>Short state word for pill/toast.</summary>
    public string ShortStateText =>
        Loading.IsActive ? "Загрузка Мозгов"
        : State switch
        {
            AssistantState.Listening => "Слушает",
            AssistantState.Thinking => "Думает",
            AssistantState.Speaking => "Говорит",
            AssistantState.Error => "Ошибка",
            _ when !MicEnabled => "Не слышит",
            _ when MicUnavailable => "Нет микрофона",
            _ => "Скажи «Артём»",
        };

    public string MicText => !MicEnabled ? "Микрофон выключен" : MicUnavailable ? "Нет микрофона" : "Микрофон работает";
    public string MicToolTip => !MicEnabled ? "Микрофон выключен"
        : MicUnavailable ? "Микрофон не найден" : "Микрофон работает, скажи „Артём“";
    /// <summary>Error dot on the mic icon and the lamp (mic on, but there is no device).</summary>
    public bool ShowMicErrorDot => MicEnabled && MicUnavailable;
    public bool IsNoMicBanner => MicEnabled && MicUnavailable;
    public bool IsNoKeyBanner => Settings.NoProvider;
    public string NoKeyBannerText => Settings.NoProviderText;
    public string TrayToggleText => IsWindowVisible ? "Скрыть окно" : "Показать окно";
    public string TrayMicText => MicEnabled ? "Микрофон: включён" : "Микрофон: выключен";
    /// <summary>
    /// error (no input device — also while muted; Brain without any key and without LLM-free skills; a crashed module)
    /// beats muted beats normal. «Нет CUDA» is a degradation, not an error: it never selects the error icon.
    /// </summary>
    public bool IsTrayError => MicUnavailable || (Settings.NoProvider && !Settings.BrainLocalSkills)
                               || Modules.Any(m => m.State == ModuleState.Crashed);
    public TrayIconKind TrayIcon => IsTrayError ? TrayIconKind.Error : MicEnabled ? TrayIconKind.Normal : TrayIconKind.Muted;

    public string TrayToolTip =>
        (MicUnavailable ? "Артём · нет микрофона"
            : Modules.Any(m => m.State == ModuleState.Crashed) ? "Артём · модуль не отвечает"
            : IsTrayError && Settings.NoProvider ? "Артём · нет ключа Мозгов"
            : !MicEnabled ? "Артём · микрофон выключен"
            : Settings.NoProvider ? "Артём · нет ключа Мозгов"
            : "Артём")
        + (Settings.VoiceStatusLine is not null ? " · голос: Piper" : "")
        + (ActiveTimers > 0 ? $" · таймеров: {ActiveTimers}" : "");
    public string ToastTitle => ToastTitleOverride ?? ShortStateText;

    partial void OnActiveTimersChanged(int value) => OnPropertyChanged(nameof(TrayToolTip));
    partial void OnToastTitleOverrideChanged(string? value) => OnPropertyChanged(nameof(ToastTitle));

    private static string ShortReason(string? e)
    {
        if (string.IsNullOrWhiteSpace(e)) return "без подробностей";
        var line = e.Split('\n')[0].Trim();
        return line.Length > 60 ? line[..57] + "…" : line;
    }

    partial void OnStateChanged(AssistantState oldValue, AssistantState newValue)
    {
        RaiseStateTexts();
        ApplyModuleNotes();
        OnPropertyChanged(nameof(IsSpeaking));
        UpdateToast(oldValue, newValue);
        if (oldValue != AssistantState.Idle && newValue == AssistantState.Idle) _ = Settings.RefreshMemoryAsync();
        if (oldValue == AssistantState.Speaking) _ = RefreshVoiceStatusAsync(); // a fallback shows up after the first speak
    }

    partial void OnLastErrorChanged(string? value) => RaiseStateTexts();

    partial void OnActiveTabChanged(MainTab value)
    {
        OnPropertyChanged(nameof(IsStatusTab));
        OnPropertyChanged(nameof(IsSettingsTab));
        if (value == MainTab.Settings)
        {
            _ = Settings.RefreshMemoryAsync();
            _ = RefreshVoiceStatusAsync();
            _ = RefreshMusicStatusAsync();
            _ = RefreshKeysAsync();
        }
    }

    partial void OnIsWindowVisibleChanged(bool value)
    {
        OnPropertyChanged(nameof(TrayToggleText));
        if (value)
        {
            HideToast();
            _clock.Start();
            TickClock();
        }
        else _clock.Stop(); // nothing on screen shows the clock
    }

    partial void OnMicUnavailableChanged(bool value)
    {
        RaiseStateTexts();
        foreach (var n in new[] { nameof(MicText), nameof(MicToolTip), nameof(ShowMicErrorDot), nameof(IsNoMicBanner), nameof(TrayToolTip) })
            OnPropertyChanged(n);
        ApplyModuleNotes();
    }

    partial void OnMicEnabledChanged(bool value)
    {
        // Muting keeps the no-device flag: the tray still shows the error icon (error > muted); on unmute the loop
        // retries and the pipeline clears the flag once the input opens.
        OnPropertyChanged(nameof(ShowMicErrorDot));
        OnPropertyChanged(nameof(IsNoMicBanner));
        RaiseStateTexts();
        OnPropertyChanged(nameof(MicText));
        OnPropertyChanged(nameof(MicToolTip));
        OnPropertyChanged(nameof(TrayMicText));
        OnPropertyChanged(nameof(TrayToolTip));
        Settings.SetWakeWordEnabled(value);
        if (value) StartWakeLoop();
        else StopWakeLoop();
    }

    partial void OnSpeakRepliesChanged(bool value)
    {
        _pipeline.Options.SpeakReplies = value;
        Settings.SetSpeakReplies(value);
        if (value) _pipeline.ResetVoiceOutput(); // re-enabling = "try TTS again" after fixing the setup
    }

    private void RaiseStateTexts()
    {
        OnPropertyChanged(nameof(StateText));
        OnPropertyChanged(nameof(ShortStateText));
        OnPropertyChanged(nameof(ToastTitle));
        OnPropertyChanged(nameof(LampState));
        OnPropertyChanged(nameof(IsNoKeyBanner));
        OnPropertyChanged(nameof(NoKeyBannerText));
        OnPropertyChanged(nameof(TrayIcon));
        OnPropertyChanged(nameof(TrayToolTip));
    }

    /// <summary>Inline module-row notes: Brain «нет ключа» (dim, not an alarm), Voice «нет микрофона» (error colour).</summary>
    private void ApplyModuleNotes()
    {
        FindModule(ModuleNames.Brain)?.SetNote(
            !Settings.NoProvider ? null : Settings.NoProviderText.StartsWith("Ollama") ? "локальная модель не отвечает" : "нет ключа",
            isError: false);
        FindModule(ModuleNames.Voice)?.SetNote(MicEnabled && MicUnavailable ? "нет микрофона" : null, isError: true);
        // Module rows follow the assistant's phase (UI-SPEC §8.1): Voice while listening/speaking, Brain while thinking.
        FindModule(ModuleNames.Voice)?.SetPhase(State is AssistantState.Listening or AssistantState.Speaking);
        FindModule(ModuleNames.Brain)?.SetPhase(State == AssistantState.Thinking);
        OnPropertyChanged(nameof(TrayIcon));
        OnPropertyChanged(nameof(TrayToolTip));
    }

    // ---- wake loop ----------------------------------------------------------------------------

    private void StartWakeLoop()
    {
        if (!_runWakeLoop) return;
        if (_pipeline.UsesWakeProcess)
        {
            _ = _pipeline.SetWakeEnabledAsync(true);
            return;
        }
        if (_wakeLoop != null) return;
        _wakeLoop = new CancellationTokenSource();
        _ = _pipeline.RunWakeLoopAsync(_wakeLoop.Token);
    }

    private void StopWakeLoop()
    {
        if (_pipeline.UsesWakeProcess)
        {
            _ = _pipeline.SetWakeEnabledAsync(false);
            return;
        }
        _wakeLoop?.Cancel();
        _wakeLoop = null;
    }

    public bool IsWakeLoopRunning => _wakeLoop != null || _pipeline.WakeActive;

    // ---- feed, modules, RAM, clock ------------------------------------------------------------

    public void AddLine(ChatLine line)
    {
        var vm = new ChatLineViewModel(line);
        Lines.Add(vm);
        RecentLines.Add(vm);
        while (RecentLines.Count > RecentCount) RecentLines.RemoveAt(0);
        if (line.Role == "user" && IsToastVisible) ToastText = line.Text;
    }

    private ModuleStatusViewModel? FindModule(string name) => Modules.FirstOrDefault(m => m.Name == name);

    private void OnModuleStatus(ModuleStatus s)
    {
        FindModule(s.Name)?.Update(s);
        ApplyModuleNotes();
        if (s.Name != ModuleNames.Brain) return;
        switch (s.State)
        {
            case ModuleState.Starting when !Loading.IsActive:
                BeginBrainLoading();
                break;
            case ModuleState.Running when Loading.IsActive:
                Loading.Complete();
                DispatcherTimer.RunOnce(EndBrainLoading, TimeSpan.FromMilliseconds(150));
                _ = RefreshKeysAsync();
                break;
            case ModuleState.Crashed or ModuleState.Stopped when Loading.IsActive:
                EndBrainLoading();
                break;
        }
    }

    public void BeginBrainLoading()
    {
        _loadWatch.Restart();
        Loading.Start();
        _loadingTimer.Start();
        RaiseStateTexts();
        if (!IsWindowVisible) ShowToast();
    }

    public void EndBrainLoading()
    {
        _loadingTimer.Stop();
        _loadWatch.Reset();
        Loading.Stop();
        RaiseStateTexts();
        if (IsToastVisible && State is AssistantState.Idle or AssistantState.Error) _toastTimer.Start();
    }

    private void Refresh()
    {
        ActiveTimers = _pipeline.Timers.Active.Count;
        var statuses = _modules.GetStatuses();
        foreach (var s in statuses) FindModule(s.Name)?.Update(s);
        ApplyModuleNotes();
        using var self = Process.GetCurrentProcess();
        var hostMb = self.WorkingSet64 / 1048576;
        var totalMb = (self.WorkingSet64 + statuses.Sum(s => s.WorkingSetBytes ?? 0)) / 1048576;
        IsOverRamLimit = totalMb > RamLimitMb;
        HostMemory = $"Хост {hostMb} МБ · всего {totalMb} МБ · лимит {RamLimitMb} МБ";
    }

    private void TickClock()
    {
        ClockText = DateTime.Now.ToString("HH:mm");
        var e = _shift.Elapsed;
        // H:MM (as on the reference), so the header repaints once a minute instead of every second.
        ShiftText = $"смена {(int)e.TotalHours}:{e.Minutes:00}";
    }

    private async Task RefreshKeysAsync()
    {
        try { Settings.UpdateKeys(await _brain.GetKeyStatusAsync()); }
        catch (Exception ex) { Debug.WriteLine($"key status: {ex.Message}"); }
    }

    private async Task RefreshVoiceStatusAsync()
    {
        if (_voice is null) return;
        try
        {
            Settings.SetTtsFallback(await _voice.GetTtsFallbackAsync());
        }
        catch (Exception ex) { Debug.WriteLine($"voice status: {ex.Message}"); }
    }

    private async Task RefreshMusicStatusAsync()
    {
        if (_music is null) return;
        try { Settings.MusicStatusText = await _music.GetStatusLineAsync(); }
        catch (Exception ex) { Debug.WriteLine($"music status: {ex.Message}"); }
    }

    // ---- settings → modules -------------------------------------------------------------------

    private void OnSettingChanged(string name)
    {
        _pendingChanges.Add(name);
        _applyTimer.Stop();
        _applyTimer.Start(); // debounce slider drags: modules restart once
    }

    private async Task ApplyPendingAsync()
    {
        _applyTimer.Stop();
        var names = _pendingChanges.ToList();
        _pendingChanges.Clear();
        try
        {
            if (names.Contains(nameof(SettingsViewModel.BrainProvider)))
                await _brain.SetProviderOrderAsync(Settings.ProviderOrder);
            var changed = _applier?.Apply(Settings.Current, Settings.BrainProvider) ?? new HashSet<string>();
            // Modules read env at start: restart the ones whose settings changed (if they are up at all).
            if (changed.Contains(ModuleNames.Brain) && _modules.IsRunning(ModuleNames.Brain))
                await _modules.StopAsync(ModuleNames.Brain, "settings");
            _pipeline.Options.PrewarmMusic = _pipeline.Options.DuckMusic = Settings.MusicEnabled;
            if (changed.Contains(ModuleNames.Music) && _modules.IsRegistered(ModuleNames.Music) && _modules.IsRunning(ModuleNames.Music))
            {
                // va_music reads VA_MUSIC_BACKEND / VA_MUSIC_DOTYFI_APP_IDS at start: restart now so the status line is fresh.
                await _modules.StopAsync(ModuleNames.Music, "settings");
                await _modules.GetClientAsync(ModuleNames.Music);
                await RefreshMusicStatusAsync();
            }
            if (changed.Contains(ModuleNames.Voice) && _modules.IsRunning(ModuleNames.Voice))
            {
                var loop = IsWakeLoopRunning;
                StopWakeLoop();
                await _modules.StopAsync(ModuleNames.Voice, "settings");
                if (loop && MicEnabled) StartWakeLoop();
            }
            // Wake-word process reads VA_WAKE_THRESHOLD at start (not the heavy voice process).
            if (changed.Contains(WakeModule.Name) && _modules.IsRegistered(WakeModule.Name)
                && _modules.IsRunning(WakeModule.Name))
            {
                var armed = _pipeline.WakeActive;
                await _modules.StopAsync(WakeModule.Name, "settings");
                if (armed) await _pipeline.SetWakeEnabledAsync(true);
            }
        }
        catch (Exception ex)
        {
            AddLine(new ChatLine("system", $"Настройки: {ex.Message}", DateTimeOffset.Now));
        }
    }

    // ---- toast (UI-SPEC §8.5) -----------------------------------------------------------------

    /// <summary>Host-side timer from the Brain's local skill fired: toast when hidden (line is added by the pipeline).</summary>
    public void OnTimerFired(VoiceAssistant.Core.Skills.LocalTimer t)
    {
        ActiveTimers = _pipeline.Timers.Active.Count;
        if (IsWindowVisible) return;
        ToastTitleOverride = "Таймер" + (string.IsNullOrWhiteSpace(t.Label) ? "" : $" · {t.Label}");
        ToastText = t.FireText;
        ShowToast();
    }

    private void UpdateToast(AssistantState old, AssistantState now)
    {
        if (IsWindowVisible) return;
        if (now != AssistantState.Idle) ToastTitleOverride = null;
        if (now is AssistantState.Listening or AssistantState.Thinking or AssistantState.Speaking)
        {
            if (!IsToastVisible && now == AssistantState.Listening) ToastText = "Скажи «Артём»";
            ShowToast();
            if (now == AssistantState.Speaking) _toastTimer.Stop(); // hold until the reply ends
        }
        else if (IsToastVisible && old == AssistantState.Speaking && !Loading.IsActive)
        {
            HideToast(); // end of the reply
        }
    }

    private void ShowToast()
    {
        if (IsWindowVisible) return;
        IsToastVisible = true;
        _toastTimer.Stop();
        if (!Loading.IsActive && State != AssistantState.Speaking) _toastTimer.Start();
    }

    private void OnToastTimeout()
    {
        _toastTimer.Stop();
        if (Loading.IsActive || State == AssistantState.Speaking) return;
        HideToast();
    }

    [RelayCommand]
    private void HideToast()
    {
        _toastTimer.Stop();
        IsToastVisible = false;
        ToastTitleOverride = null;
    }

    // ---- commands -----------------------------------------------------------------------------

    [RelayCommand]
    private async Task SendAsync()
    {
        var text = InputText;
        if (string.IsNullOrWhiteSpace(text)) return;
        InputText = "";
        await _pipeline.HandleUserTextAsync(text, speak: SpeakReplies);
    }

    [RelayCommand]
    private async Task StopSpeakingAsync()
    {
        try { await _pipeline.CancelTurnAsync(); } // cancel brain.complete + speak.stop; listening stays on
        catch (Exception ex) { LastError = ex.Message; }
    }

    [RelayCommand]
    private void ToggleMic() => MicEnabled = !MicEnabled;

    [RelayCommand]
    private void ShowStatus() => ActiveTab = MainTab.Status;

    [RelayCommand]
    private void ShowSettings() => ActiveTab = MainTab.Settings;

    /// <summary>Pill buttons: switch tab and bring up the Mainframe (no pill-only functions).</summary>
    [RelayCommand]
    private void OpenTab(MainTab tab)
    {
        ActiveTab = tab;
        ShowWindowRequested?.Invoke();
    }

    [RelayCommand]
    private void OpenFromToast()
    {
        HideToast();
        ShowWindowRequested?.Invoke();
    }

    /// <summary>Banner action: Settings tab, scrolled to the provider key fields.</summary>
    [RelayCommand]
    private void OpenKeys()
    {
        ActiveTab = MainTab.Settings;
        ScrollToKeysRequested?.Invoke();
    }

    /// <summary>Banner action of «Микрофон не найден.»: Settings tab (voice block).</summary>
    [RelayCommand]
    private void OpenSettings() => ActiveTab = MainTab.Settings;

    private async Task RestartBrainForKeysAsync()
    {
        try
        {
            // Modules read their env at start: a running Brain is stopped and comes back (lazily) with the new key.
            if (_modules.IsRunning(ModuleNames.Brain)) await _modules.StopAsync(ModuleNames.Brain, "keys");
        }
        catch (Exception ex) { Debug.WriteLine($"brain restart: {ex.Message}"); }
        await RefreshKeysAsync();
    }

    [RelayCommand]
    private void OpenMemory()
    {
        ActiveTab = MainTab.Settings;
        ScrollToMemoryRequested?.Invoke();
    }

    private async Task StartModuleAsync(string name)
    {
        try { await _modules.GetClientAsync(name); }
        catch (Exception ex) { LastError = ex.Message; }
    }

    private Task StopModuleAsync(string name) => _modules.StopAsync(name);

    public void Dispose()
    {
        _refresh.Stop();
        _clock.Stop();
        _loadingTimer.Stop();
        _toastTimer.Stop();
        _applyTimer.Stop();
        StopWakeLoop();
    }
}

public sealed class ChatLineViewModel(ChatLine line)
{
    public string Text { get; } = line.Text;
    public string? Meta { get; } = line.Meta;
    public bool IsUser { get; } = line.Role == "user";
    public bool IsAssistant { get; } = line.Role == "assistant";
    public bool IsSystem { get; } = line.Role == "system";
    public string Who { get; } = line.Role switch { "user" => "ТЫ", "assistant" => "АРТЁМ", _ => "СИСТЕМА" };
    public string Time { get; } = line.At.ToLocalTime().ToString("HH:mm");
}

public sealed partial class ModuleStatusViewModel : ObservableObject
{
    private readonly Func<string, Task> _start;
    private readonly Func<string, Task> _stop;

    public string Name { get; }
    public string DisplayName { get; }

    [ObservableProperty] private string _stateText = "";
    [ObservableProperty] private ModuleState _state;
    [ObservableProperty] private bool _isRunning;
    [ObservableProperty] private string _ramText = "—";
    [ObservableProperty] private string _details = "";
    [ObservableProperty] private string? _error;

    /// <summary>Inline note replacing the status word («нет ключа», «нет микрофона»); null = normal status.</summary>
    [ObservableProperty] private string? _noteText;
    [ObservableProperty] private bool _noteIsError;

    /// <summary>The assistant is in the phase this module serves (Voice: listening/speaking, Brain: thinking).</summary>
    [ObservableProperty] private bool _inPhase;

    /// <summary>A calm module that the current phase is using is shown as «работает» even if its process state lags behind.</summary>
    private bool PhaseActive => InPhase && State is ModuleState.Stopped or ModuleState.Running && NoteText is null;

    public string ShownStateText => NoteText ?? (PhaseActive ? "работает" : StateText);
    public IBrush DotBrush => NoteText is not null ? (NoteIsError ? ModuleConverters.ErrorBrush : ModuleConverters.DimBrush)
        : PhaseActive ? ModuleConverters.DotBrush(ModuleState.Running) : ModuleConverters.DotBrush(State);
    public IBrush StateBrush => NoteText is not null ? (NoteIsError ? ModuleConverters.ErrorBrush : ModuleConverters.DimBrush)
        : PhaseActive ? ModuleConverters.TextBrush(ModuleState.Running) : ModuleConverters.TextBrush(State);

    public void SetPhase(bool inPhase)
    {
        InPhase = inPhase;
        RaiseShown();
    }

    /// <summary>A crashed module keeps its crash status; the note only replaces the calm states.</summary>
    public void SetNote(string? text, bool isError)
    {
        NoteIsError = isError;
        NoteText = text;
        RaiseShown();
    }

    private void RaiseShown()
    {
        OnPropertyChanged(nameof(ShownStateText));
        OnPropertyChanged(nameof(DotBrush));
        OnPropertyChanged(nameof(StateBrush));
    }

    public ModuleStatusViewModel(ModuleStatus s, Func<string, Task> start, Func<string, Task> stop)
    {
        Name = s.Name;
        DisplayName = s.DisplayName;
        _start = start;
        _stop = stop;
        Update(s);
    }

    /// <summary>Plural/gender of the module name: «Мозги» is plural, «Личность» feminine, «Голос» masculine.</summary>
    private (string Active, string Asleep) Words => Name switch
    {
        ModuleNames.Brain => ("активны", "спят"),
        ModuleNames.Personality or ModuleNames.Memory => ("активна", "спит"),
        _ => ("активен", "спит"),
    };

    public void Update(ModuleStatus s)
    {
        State = s.State;
        IsRunning = s.State == ModuleState.Running;
        StateText = s.State switch
        {
            ModuleState.Running => s.ActiveCalls > 0 ? "работает" : Words.Active,
            ModuleState.Starting => "запуск…",
            ModuleState.Stopping => "остановка…",
            ModuleState.Crashed => "ошибка",
            _ => Words.Asleep,
        };
        RamText = s.WorkingSetBytes is { } b && s.ProcessId != null ? $"{b / 1048576} МБ" : "—";
        Details = s.ProcessId is { } pid ? $"pid {pid} · {RamText}" : "не запущен";
        Error = s.State == ModuleState.Crashed ? s.LastError : null;
        if (s.State == ModuleState.Crashed && NoteText is not null) { NoteText = null; }
        RaiseShown();
    }

    [RelayCommand]
    private Task ToggleAsync() => IsRunning ? _stop(Name) : _start(Name);
}
