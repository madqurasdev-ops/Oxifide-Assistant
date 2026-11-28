using System.Collections.ObjectModel;
using System.Diagnostics;
using Avalonia.Threading;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Host.Controls;
using VoiceAssistant.Host.Services;

namespace VoiceAssistant.Host.ViewModels;

public enum MainTab { Status, Settings }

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

    /// <summary>Pill / toast asked to bring up the Mainframe.</summary>
    public event Action? ShowWindowRequested;
    /// <summary>«Открыть» on the memory card: Settings tab scrolled to the memory block.</summary>
    public event Action? ScrollToMemoryRequested;

    public MainViewModel(ModuleManager modules, AssistantPipeline pipeline, SettingsViewModel settings,
        IBrainStatus brain, ModuleSettingsApplier? applier = null, IVoiceStatus? voice = null, bool runWakeLoop = true)
    {
        _voice = voice;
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
        modules.StatusChanged += s => Dispatcher.UIThread.Post(() => OnModuleStatus(s));
        modules.Log += (m, line) => Debug.WriteLine($"[{m}] {line}");
        settings.Changed += OnSettingChanged;
        settings.SystemMessage += m => AddLine(new ChatLine("system", m, DateTimeOffset.Now));

        _refresh = new DispatcherTimer(TimeSpan.FromSeconds(2), DispatcherPriority.Background, (_, _) => Refresh());
        _clock = new DispatcherTimer(TimeSpan.FromSeconds(1), DispatcherPriority.Background, (_, _) => TickClock());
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
        MicEnabled = pipeline.Options.WakeWordEnabled;
        _ = RefreshKeysAsync();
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
            _ => MicEnabled ? "Скажи «Артём» · микрофон работает" : "Микрофон выключен · «Артём» не слышит",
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
            _ => MicEnabled ? "Скажи «Артём»" : "Не слышит",
        };

    public string MicText => MicEnabled ? "Микрофон работает" : "Микрофон выключен";
    public string MicToolTip => MicEnabled ? "Микрофон работает, скажи „Артём“" : "Микрофон выключен";
    public string TrayToggleText => IsWindowVisible ? "Скрыть окно" : "Показать окно";
    public string TrayMicText => MicEnabled ? "Микрофон: включён" : "Микрофон: выключен";
    public string TrayToolTip => (MicEnabled ? "Артём" : "Артём · микрофон выключен")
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
        OnPropertyChanged(nameof(IsSpeaking));
        UpdateToast(oldValue, newValue);
        if (oldValue != AssistantState.Idle && newValue == AssistantState.Idle) _ = Settings.RefreshMemoryAsync();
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

    partial void OnMicEnabledChanged(bool value)
    {
        RaiseStateTexts();
        OnPropertyChanged(nameof(MicText));
        OnPropertyChanged(nameof(MicToolTip));
        OnPropertyChanged(nameof(TrayMicText));
        OnPropertyChanged(nameof(TrayToolTip));
        if (value) StartWakeLoop();
        else StopWakeLoop();
    }

    partial void OnSpeakRepliesChanged(bool value) => _pipeline.Options.SpeakReplies = value;

    private void RaiseStateTexts()
    {
        OnPropertyChanged(nameof(StateText));
        OnPropertyChanged(nameof(ShortStateText));
        OnPropertyChanged(nameof(ToastTitle));
        OnPropertyChanged(nameof(LampState));
    }

    // ---- wake loop ----------------------------------------------------------------------------

    private void StartWakeLoop()
    {
        if (!_runWakeLoop || _wakeLoop != null) return;
        _wakeLoop = new CancellationTokenSource();
        _ = _pipeline.RunWakeLoopAsync(_wakeLoop.Token);
    }

    private void StopWakeLoop()
    {
        _wakeLoop?.Cancel();
        _wakeLoop = null;
    }

    public bool IsWakeLoopRunning => _wakeLoop != null;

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
        ShiftText = e.TotalHours >= 1 ? $"смена {(int)e.TotalHours}:{e.Minutes:00}" : $"смена {e.Minutes:00}:{e.Seconds:00}";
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
            var reason = await _voice.GetTtsFallbackAsync();
            Settings.TtsFallbackText = reason is null ? null : $"Сейчас работает запасной движок: {reason}";
        }
        catch (Exception ex) { Debug.WriteLine($"voice status: {ex.Message}"); }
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
            if (changed.Contains(ModuleNames.Voice) && _modules.IsRunning(ModuleNames.Voice))
            {
                var loop = IsWakeLoopRunning;
                StopWakeLoop();
                await _modules.StopAsync(ModuleNames.Voice, "settings");
                if (loop && MicEnabled) StartWakeLoop();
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
        try { await _pipeline.StopSpeakingAsync(); }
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
    }

    [RelayCommand]
    private Task ToggleAsync() => IsRunning ? _stop(Name) : _start(Name);
}
