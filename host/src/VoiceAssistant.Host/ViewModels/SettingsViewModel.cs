using System.Collections.ObjectModel;
using System.Globalization;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using VoiceAssistant.Host.Services;

namespace VoiceAssistant.Host.ViewModels;

/// <summary>Mainframe → «Настройки» (and the provider card on «Статус», which binds to the same instance).</summary>
public sealed partial class SettingsViewModel : ObservableObject
{
    private readonly SettingsStore? _store;
    private readonly IMemoryActions _memory;
    private HostSettings _current;
    private bool _loading;

    public ObservableCollection<ProviderOptionViewModel> Providers { get; } = [];

    [ObservableProperty] private string _sttModel = "base";
    [ObservableProperty] private string _ttsEngine = "piper";
    [ObservableProperty] private double _wakeThreshold = 0.5;
    [ObservableProperty] private string _brainProvider = "nvidia";
    [ObservableProperty] private bool _brainOllama;
    [ObservableProperty] private bool _brainLocalSkills = true;
    [ObservableProperty] private string? _ollamaStatusText;
    [ObservableProperty] private string? _ttsFallbackText;
    [ObservableProperty] private bool _musicEnabled;
    [ObservableProperty] private double _musicVolume = 70;
    [ObservableProperty] private string _musicSource = "";
    [ObservableProperty] private string _memoryCountText = "Память спит";
    [ObservableProperty] private string _memorySummaryText = "Последняя суммаризация: нет данных";
    [ObservableProperty] private bool _isConfirmClearOpen;

    /// <summary>Raised after a setting changed and was saved; argument is the setting name.</summary>
    public event Action<string>? Changed;
    /// <summary>System line for the chat feed (e.g. after «Забыть последнее»).</summary>
    public event Action<string>? SystemMessage;

    public SettingsViewModel(SettingsStore? store, HostSettings initial, IMemoryActions memory,
        IReadOnlyList<ProviderKeyStatus>? keys = null)
    {
        _store = store;
        _memory = memory;
        _current = initial.Normalized();
        foreach (var id in HostSettings.BrainProviders)
            Providers.Add(new ProviderOptionViewModel(id, SelectProvider));
        _loading = true;
        SttModel = _current.SttModel;
        TtsEngine = _current.TtsEngine;
        WakeThreshold = _current.WakeThreshold;
        BrainOllama = _current.BrainOllama;
        BrainLocalSkills = _current.BrainLocalSkills;
        MusicEnabled = _current.MusicEnabled;
        MusicVolume = _current.MusicVolume;
        MusicSource = _current.MusicSource;
        UpdateKeys(keys ?? HostSettings.BrainProviders.Select(p => new ProviderKeyStatus(p, false)).ToList());
        _loading = false;
    }

    public HostSettings Current => _current;

    public bool IsSttTiny { get => SttModel == "tiny"; set { if (value) SttModel = "tiny"; } }
    public bool IsSttBase { get => SttModel == "base"; set { if (value) SttModel = "base"; } }
    public bool IsSttSmall { get => SttModel == "small"; set { if (value) SttModel = "small"; } }
    public bool IsPiper { get => TtsEngine == "piper"; set { if (value) TtsEngine = "piper"; } }
    public bool IsXtts { get => TtsEngine == "xtts"; set { if (value) TtsEngine = "xtts"; } }
    public string WakeThresholdText => WakeThreshold.ToString("0.00", CultureInfo.InvariantCulture);
    public string MusicVolumeText => $"{Math.Round(MusicVolume)}%";

    partial void OnSttModelChanged(string value)
    {
        OnPropertyChanged(nameof(IsSttTiny));
        OnPropertyChanged(nameof(IsSttBase));
        OnPropertyChanged(nameof(IsSttSmall));
        Update(nameof(SttModel), s => s.SttModel = value);
    }

    partial void OnTtsEngineChanged(string value)
    {
        OnPropertyChanged(nameof(IsPiper));
        OnPropertyChanged(nameof(IsXtts));
        Update(nameof(TtsEngine), s => s.TtsEngine = value);
    }

    partial void OnWakeThresholdChanged(double value)
    {
        OnPropertyChanged(nameof(WakeThresholdText));
        Update(nameof(WakeThreshold), s => s.WakeThreshold = value);
    }

    partial void OnBrainOllamaChanged(bool value) => Update(nameof(BrainOllama), s => s.BrainOllama = value);

    partial void OnBrainLocalSkillsChanged(bool value) => Update(nameof(BrainLocalSkills), s => s.BrainLocalSkills = value);

    partial void OnMusicEnabledChanged(bool value) => Update(nameof(MusicEnabled), s => s.MusicEnabled = value);

    partial void OnMusicVolumeChanged(double value)
    {
        OnPropertyChanged(nameof(MusicVolumeText));
        Update(nameof(MusicVolume), s => s.MusicVolume = (int)Math.Round(value));
    }

    partial void OnMusicSourceChanged(string value) => Update(nameof(MusicSource), s => s.MusicSource = value ?? "");

    private void Update(string name, Action<HostSettings> apply)
    {
        if (_loading) return;
        var next = _current.Normalized();
        apply(next);
        next = next.Normalized();
        _current = next;
        try { _store?.Save(next); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            SystemMessage?.Invoke($"Настройки не сохранены: {ex.Message}");
        }
        Changed?.Invoke(name);
    }

    /// <summary>Provider by the spec rule: explicit choice, else NVIDIA with key, else first with key, else NVIDIA.</summary>
    public static string EffectiveProvider(string? chosen, IReadOnlyList<ProviderKeyStatus> keys)
    {
        if (chosen != null) return chosen;
        if (keys.Any(k => k.Provider == "nvidia" && k.HasKey)) return "nvidia";
        return keys.FirstOrDefault(k => k.HasKey)?.Provider ?? "nvidia";
    }

    public void UpdateKeys(IReadOnlyList<ProviderKeyStatus> keys)
    {
        foreach (var p in Providers)
            p.HasKey = keys.Any(k => k.Provider == p.Id && k.HasKey);
        var local = keys.Where(k => k.IsLocal).ToList();
        OllamaStatusText = local.Count == 0 ? null
            : string.Join(" · ", local.Select(k => $"{k.Provider}: {(k.HasKey ? "доступен" : "выключен")}"));
        var effective = EffectiveProvider(_current.BrainProvider, keys);
        var wasLoading = _loading;
        _loading = true; // re-evaluating the default is not a user change
        BrainProvider = effective;
        _loading = wasLoading;
        foreach (var p in Providers) p.IsSelected = p.Id == BrainProvider;
    }

    partial void OnBrainProviderChanged(string value)
    {
        foreach (var p in Providers) p.IsSelected = p.Id == value;
        Update(nameof(BrainProvider), s => s.BrainProvider = value);
    }

    public IReadOnlyList<string> ProviderOrder =>
        new[] { BrainProvider }.Concat(HostSettings.BrainProviders.Where(p => p != BrainProvider)).ToList();

    private void SelectProvider(string id) => BrainProvider = id;

    public void SetMemoryStats(MemoryStats? stats)
    {
        if (stats is null)
        {
            MemoryCountText = "Память спит";
            MemorySummaryText = "Последняя суммаризация: нет данных";
            return;
        }
        MemoryCountText = Plural.Fragments(stats.Fragments);
        MemorySummaryText = "Последняя суммаризация: " + SummaryWhen(stats);
    }

    public string MemoryStatusLine => MemoryCountText == "Память спит"
        ? "Память спит · счётчик появится после первого разговора"
        : $"{MemoryCountText} · суммаризация {MemorySummaryText["Последняя суммаризация: ".Length..]}";

    partial void OnMemoryCountTextChanged(string value) => OnPropertyChanged(nameof(MemoryStatusLine));
    partial void OnMemorySummaryTextChanged(string value) => OnPropertyChanged(nameof(MemoryStatusLine));

    private static string SummaryWhen(MemoryStats s)
    {
        if (!s.LastSummaryKnown) return "нет данных";
        if (s.LastSummary is not { } at) return "ещё не было";
        var local = at.ToLocalTime();
        var day = local.Date == DateTime.Today ? "сегодня" : local.Date == DateTime.Today.AddDays(-1) ? "вчера" : local.ToString("dd.MM");
        return $"{day}, {local:HH:mm}";
    }

    public async Task RefreshMemoryAsync()
    {
        try { SetMemoryStats(await _memory.GetStatsAsync()); }
        catch (Exception) { SetMemoryStats(null); }
    }

    [RelayCommand]
    private async Task ForgetLastAsync()
    {
        var ok = await _memory.ForgetLastAsync();
        SystemMessage?.Invoke(ok ? "Память: последний фрагмент забыт." : "Память: «забыть последнее» ещё не подключено к модулю памяти.");
        if (ok) await RefreshMemoryAsync();
    }

    [RelayCommand]
    private void AskClearAll() => IsConfirmClearOpen = true;

    [RelayCommand]
    private void CancelClearAll() => IsConfirmClearOpen = false;

    [RelayCommand]
    private async Task ConfirmClearAllAsync()
    {
        IsConfirmClearOpen = false;
        var ok = await _memory.ClearAllAsync();
        SystemMessage?.Invoke(ok ? "Память очищена." : "Память: «очистить всё» ещё не подключено к модулю памяти.");
        if (ok) await RefreshMemoryAsync();
    }
}

public sealed partial class ProviderOptionViewModel : ObservableObject
{
    private readonly Action<string> _select;

    public ProviderOptionViewModel(string id, Action<string> select)
    {
        Id = id;
        _select = select;
        Title = id switch { "nvidia" => "NVIDIA", "gemini" => "Gemini", "openrouter" => "OpenRouter", _ => id };
    }

    public string Id { get; }
    public string Title { get; }

    [ObservableProperty] private bool _isSelected;
    [ObservableProperty] private bool _hasKey;

    public string KeyText => HasKey ? "ключ есть" : "ключ не задан";

    partial void OnHasKeyChanged(bool value) => OnPropertyChanged(nameof(KeyText));

    [RelayCommand]
    private void Select() => _select(Id);
}

public static class Plural
{
    public static string Ru(int n, string one, string few, string many)
    {
        var m100 = Math.Abs(n) % 100;
        var m10 = m100 % 10;
        var word = m100 is >= 11 and <= 14 ? many : m10 == 1 ? one : m10 is >= 2 and <= 4 ? few : many;
        return $"{n} {word}";
    }

    public static string Fragments(int n) => Ru(n, "фрагмент", "фрагмента", "фрагментов");
}
