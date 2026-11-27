using System.Collections.ObjectModel;
using System.Diagnostics;
using Avalonia.Threading;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;

namespace VoiceAssistant.Host.ViewModels;

public sealed partial class MainViewModel : ObservableObject, IDisposable
{
    private readonly ModuleManager _modules;
    private readonly AssistantPipeline _pipeline;
    private readonly DispatcherTimer _refresh;
    private CancellationTokenSource? _wakeLoop;

    public ObservableCollection<ChatLineViewModel> Lines { get; } = [];
    public ObservableCollection<ModuleStatusViewModel> Modules { get; } = [];

    [ObservableProperty] private AssistantState _state = AssistantState.Idle;
    [ObservableProperty] private string _inputText = "";
    [ObservableProperty] private bool _isMainframeOpen;
    [ObservableProperty] private bool _wakeWordEnabled;
    [ObservableProperty] private bool _speakReplies = true;
    [ObservableProperty] private string _hostMemory = "";
    [ObservableProperty] private string? _lastError;

    public string StateText => State switch
    {
        AssistantState.Idle => WakeWordEnabled ? "Жду слово активации" : "Готова",
        AssistantState.Listening => "Слушаю…",
        AssistantState.Thinking => "Думаю…",
        AssistantState.Speaking => "Говорю…",
        _ => "Ошибка",
    };

    public MainViewModel(ModuleManager modules, AssistantPipeline pipeline)
    {
        _modules = modules;
        _pipeline = pipeline;
        foreach (var s in modules.GetStatuses())
            Modules.Add(new ModuleStatusViewModel(s, StartModuleAsync, StopModuleAsync));

        pipeline.StateChanged += s => Dispatcher.UIThread.Post(() => State = s);
        pipeline.LineAdded += l => Dispatcher.UIThread.Post(() => Lines.Add(new ChatLineViewModel(l)));
        pipeline.ErrorOccurred += e => Dispatcher.UIThread.Post(() =>
        {
            LastError = e;
            Lines.Add(new ChatLineViewModel(new ChatLine("system", e, DateTimeOffset.Now)));
        });
        modules.StatusChanged += s => Dispatcher.UIThread.Post(() => FindModule(s.Name)?.Update(s));
        modules.Log += (m, line) => Debug.WriteLine($"[{m}] {line}");

        _refresh = new DispatcherTimer(TimeSpan.FromSeconds(2), DispatcherPriority.Background, (_, _) => Refresh());
        _refresh.Start();
        Refresh();
    }

    partial void OnStateChanged(AssistantState value) => OnPropertyChanged(nameof(StateText));

    partial void OnSpeakRepliesChanged(bool value) => _pipeline.Options.SpeakReplies = value;

    partial void OnWakeWordEnabledChanged(bool value)
    {
        OnPropertyChanged(nameof(StateText));
        _wakeLoop?.Cancel();
        _wakeLoop = null;
        if (!value) return;
        _wakeLoop = new CancellationTokenSource();
        _ = _pipeline.RunWakeLoopAsync(_wakeLoop.Token);
    }

    private ModuleStatusViewModel? FindModule(string name) => Modules.FirstOrDefault(m => m.Name == name);

    private void Refresh()
    {
        foreach (var s in _modules.GetStatuses()) FindModule(s.Name)?.Update(s);
        using var self = Process.GetCurrentProcess();
        var total = self.WorkingSet64 + _modules.GetStatuses().Sum(s => s.WorkingSetBytes ?? 0);
        HostMemory = $"Хост {self.WorkingSet64 / 1048576} МБ · всего {total / 1048576} МБ";
    }

    [RelayCommand]
    private async Task SendAsync()
    {
        var text = InputText;
        if (string.IsNullOrWhiteSpace(text)) return;
        InputText = "";
        await _pipeline.HandleUserTextAsync(text, speak: SpeakReplies);
    }

    [RelayCommand]
    private Task PushToTalkAsync() => _pipeline.ListenOnceAsync();

    [RelayCommand]
    private async Task StopSpeakingAsync()
    {
        try { await _pipeline.StopSpeakingAsync(); }
        catch (Exception ex) { LastError = ex.Message; }
    }

    [RelayCommand]
    private void ToggleMainframe() => IsMainframeOpen = !IsMainframeOpen;

    private async Task StartModuleAsync(string name)
    {
        try { await _modules.GetClientAsync(name); }
        catch (Exception ex) { LastError = ex.Message; }
    }

    private Task StopModuleAsync(string name) => _modules.StopAsync(name);

    public void Dispose()
    {
        _refresh.Stop();
        _wakeLoop?.Cancel();
    }
}

public sealed class ChatLineViewModel(ChatLine line)
{
    public string Text { get; } = line.Text;
    public string? Meta { get; } = line.Meta;
    public bool IsUser { get; } = line.Role == "user";
    public bool IsAssistant { get; } = line.Role == "assistant";
    public bool IsSystem { get; } = line.Role == "system";
    public string Time { get; } = line.At.ToString("HH:mm");
}

public sealed partial class ModuleStatusViewModel : ObservableObject
{
    private readonly Func<string, Task> _start;
    private readonly Func<string, Task> _stop;

    public string Name { get; }
    public string DisplayName { get; }

    [ObservableProperty] private string _stateText = "";
    [ObservableProperty] private bool _isRunning;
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

    public void Update(ModuleStatus s)
    {
        IsRunning = s.State == ModuleState.Running;
        StateText = s.State switch
        {
            ModuleState.Running => s.ActiveCalls > 0 ? "работает" : "запущен",
            ModuleState.Starting => "запуск…",
            ModuleState.Stopping => "остановка…",
            ModuleState.Crashed => "упал",
            _ => "спит",
        };
        var mem = s.WorkingSetBytes is { } b ? $"{b / 1048576} МБ" : "—";
        Details = s.ProcessId is { } pid ? $"pid {pid} · {mem}" : "не запущен";
        Error = s.LastError;
    }

    [RelayCommand]
    private Task ToggleAsync() => IsRunning ? _stop(Name) : _start(Name);
}
