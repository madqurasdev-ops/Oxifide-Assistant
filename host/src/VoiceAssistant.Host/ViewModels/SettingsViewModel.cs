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
    private readonly IKeyStore? _keyStore;
    private List<ProviderKeyStatus> _keys = [];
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
    /// <summary>Muted note next to XTTS-v2, e.g. «недоступен: нет CUDA» (SPEC-ADDENDUM-errors §2). Not an error: synthesis goes through Piper.</summary>
    [ObservableProperty] private string? _ttsFallbackText;
    /// <summary>Voice status line, e.g. «Piper (XTTS недоступен: нет CUDA)»; null while there is no fallback.</summary>
    [ObservableProperty] private string? _voiceStatusLine;
    [ObservableProperty] private string? _ttsFallbackTip;
    /// <summary>XTTS-v2 cannot be chosen while <c>tts.fallback.code</c> is <c>no_cuda</c> (Piper keeps working).</summary>
    [ObservableProperty] private bool _xttsEnabled = true;
    /// <summary>No usable Brain provider: banner «Нет ключа облачного провайдера.» + «нет ключа» on the module row.</summary>
    [ObservableProperty] private bool _noProvider;
    [ObservableProperty] private string _noProviderText = "Нет ключа облачного провайдера.";
    [ObservableProperty] private bool _musicEnabled;
    [ObservableProperty] private double _musicVolume = 70;
    [ObservableProperty] private string _musicBackend = "auto";
    [ObservableProperty] private string _musicDotyfiAppIds = "";
    /// <summary>«Играет: артист — трек · backend» when the music module is up; null hides the line.</summary>
    [ObservableProperty] private string? _musicStatusText;
    [ObservableProperty] private string _memoryCountText = "Память спит";
    [ObservableProperty] private string _memorySummaryText = "Последняя суммаризация: нет данных";
    [ObservableProperty] private bool _isConfirmClearOpen;

    /// <summary>Raised after a setting changed and was saved; argument is the setting name.</summary>
    public event Action<string>? Changed;
    /// <summary>System line for the chat feed (e.g. after «Забыть последнее»).</summary>
    public event Action<string>? SystemMessage;
    /// <summary>A provider key was saved or removed: the host restarts Brain so it picks the key up.</summary>
    public event Action? KeysChanged;

    public SettingsViewModel(SettingsStore? store, HostSettings initial, IMemoryActions memory,
        IReadOnlyList<ProviderKeyStatus>? keys = null, IKeyStore? keyStore = null)
    {
        _store = store;
        _keyStore = keyStore;
        _memory = memory;
        _current = initial.Normalized();
        foreach (var id in HostSettings.BrainProviders)
            Providers.Add(new ProviderOptionViewModel(id, SelectProvider, SaveKey, RemoveKey));
        _loading = true;
        SttModel = _current.SttModel;
        TtsEngine = _current.TtsEngine;
        WakeThreshold = _current.WakeThreshold;
        BrainOllama = _current.BrainOllama;
        BrainLocalSkills = _current.BrainLocalSkills;
        MusicEnabled = _current.MusicEnabled;
        MusicVolume = _current.MusicVolume;
        MusicBackend = _current.MusicBackend;
        MusicDotyfiAppIds = _current.MusicDotyfiAppIds;
        UpdateKeys(keys ?? HostSettings.BrainProviders.Select(p => new ProviderKeyStatus(p, false)).ToList());
        _loading = false;
    }

    public HostSettings Current => _current;

    /// <summary>Persist the always-on wake-word flag (the tray mic toggle).</summary>
    public void SetWakeWordEnabled(bool value) =>
        Update(nameof(HostSettings.WakeWordEnabled), s => s.WakeWordEnabled = value);

    public void SetSpeakReplies(bool value) =>
        Update(nameof(HostSettings.SpeakReplies), s => s.SpeakReplies = value);


    public bool IsSttTiny { get => SttModel == "tiny"; set { if (value) SttModel = "tiny"; } }
    public bool IsSttBase { get => SttModel == "base"; set { if (value) SttModel = "base"; } }
    public bool IsSttSmall { get => SttModel == "small"; set { if (value) SttModel = "small"; } }
    public bool IsPiper { get => TtsEngine == "piper"; set { if (value) TtsEngine = "piper"; } }
    public bool IsXtts { get => TtsEngine == "xtts"; set { if (value && XttsEnabled) TtsEngine = "xtts"; } }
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

    partial void OnBrainOllamaChanged(bool value)
    {
        Update(nameof(BrainOllama), s => s.BrainOllama = value);
        EvaluateProviders();
    }

    partial void OnBrainLocalSkillsChanged(bool value) => Update(nameof(BrainLocalSkills), s => s.BrainLocalSkills = value);

    partial void OnMusicEnabledChanged(bool value) => Update(nameof(MusicEnabled), s => s.MusicEnabled = value);

    partial void OnMusicVolumeChanged(double value)
    {
        OnPropertyChanged(nameof(MusicVolumeText));
        Update(nameof(MusicVolume), s => s.MusicVolume = (int)Math.Round(value));
    }

    public IReadOnlyList<string> MusicBackends => HostSettings.MusicBackends;
    public bool IsDotyfiIdsVisible => MusicBackend is "auto" or "dotyfi";

    partial void OnMusicBackendChanged(string value)
    {
        OnPropertyChanged(nameof(IsDotyfiIdsVisible));
        Update(nameof(MusicBackend), s => s.MusicBackend = HostSettings.NormalizeMusicBackend(value) ?? "auto");
    }

    partial void OnMusicDotyfiAppIdsChanged(string value) =>
        Update(nameof(MusicDotyfiAppIds), s => s.MusicDotyfiAppIds = (value ?? "").Trim());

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
        _keys = keys.ToList();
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
        EvaluateProviders();
    }

    /// <summary>
    /// «Нет ключа» only when nothing can answer: no cloud key and no reachable Ollama. With Ollama switched on but not
    /// yet reported by Brain (asleep) we stay quiet; once Brain reports it as down the banner reads «Ollama не отвечает.»
    /// </summary>
    private void EvaluateProviders()
    {
        var anyKey = _keys.Any(k => k.HasKey);
        var localReported = _keys.Any(k => k.IsLocal);
        NoProviderText = BrainOllama && localReported ? "Ollama не отвечает." : "Нет ключа облачного провайдера.";
        NoProvider = !anyKey && (!BrainOllama || localReported);
    }

    private void SaveKey(string id, string value)
    {
        value = value.Trim();
        if (value.Length == 0) return;
        var title = Providers.First(p => p.Id == id).Title;
        if (_keyStore is null)
        {
            // TODO(стыковщик): no key store wired (tests / headless). The host wires EnvFileKeyStore → repo-root .env.
            SystemMessage?.Invoke("Ключи: хранилище не подключено.");
            return;
        }
        try { _keyStore.Set(id, value); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            SystemMessage?.Invoke($"Ключ {title} не сохранён: {ex.Message}");
            return;
        }
        AfterKeyChange(id, true);
        SystemMessage?.Invoke($"Ключ {title} сохранён. Мозги перезапустятся с ним.");
    }

    private void RemoveKey(string id)
    {
        var title = Providers.First(p => p.Id == id).Title;
        try { _keyStore?.Set(id, null); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            SystemMessage?.Invoke($"Ключ {title} не удалён: {ex.Message}");
            return;
        }
        AfterKeyChange(id, false);
        SystemMessage?.Invoke($"Ключ {title} удалён.");
    }

    private void AfterKeyChange(string id, bool has)
    {
        var next = _keys.Where(k => k.Provider != id).ToList();
        next.Add(new ProviderKeyStatus(id, has));
        UpdateKeys(next);
        KeysChanged?.Invoke();
    }

    /// <summary>models.status → tts.fallback (null clears the notes).</summary>
    public void SetTtsFallback(TtsFallbackInfo? fb)
    {
        TtsFallbackText = fb is null ? null : "недоступен: " + fb.Reason;
        VoiceStatusLine = fb is null ? null : $"Piper (XTTS недоступен: {fb.Reason})";
        TtsFallbackTip = fb?.Message;
        XttsEnabled = fb?.Code != "no_cuda";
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
        try
        {
            var ok = await _memory.ForgetLastAsync();
            SystemMessage?.Invoke(ok ? "Память: последний фрагмент забыт." : "Память: забывать нечего.");
            if (ok) await RefreshMemoryAsync();
        }
        catch (Exception ex)
        {
            SystemMessage?.Invoke($"Память недоступна: {ex.Message}");
        }
    }

    [RelayCommand]
    private void AskClearAll() => IsConfirmClearOpen = true;

    [RelayCommand]
    private void CancelClearAll() => IsConfirmClearOpen = false;

    [RelayCommand]
    private async Task ConfirmClearAllAsync()
    {
        IsConfirmClearOpen = false;
        try
        {
            var ok = await _memory.ClearAllAsync();
            SystemMessage?.Invoke(ok ? "Память очищена." : "Память: модуль не подтвердил очистку.");
            if (ok) await RefreshMemoryAsync();
        }
        catch (Exception ex)
        {
            SystemMessage?.Invoke($"Память недоступна: {ex.Message}");
        }
    }
}

public sealed partial class ProviderOptionViewModel : ObservableObject
{
    private readonly Action<string> _select;

    private readonly Action<string, string> _saveKey;
    private readonly Action<string> _removeKey;

    public ProviderOptionViewModel(string id, Action<string> select, Action<string, string>? saveKey = null,
        Action<string>? removeKey = null)
    {
        Id = id;
        _select = select;
        _saveKey = saveKey ?? ((_, _) => { });
        _removeKey = removeKey ?? (_ => { });
        Title = id switch { "nvidia" => "NVIDIA", "gemini" => "Gemini", "openrouter" => "OpenRouter", _ => id };
    }

    public string Id { get; }
    public string Title { get; }

    [ObservableProperty] private bool _isSelected;
    [ObservableProperty] private bool _hasKey;

    /// <summary>Text typed into the masked field. Cleared right after saving; the saved key is never read back into the UI.</summary>
    [ObservableProperty] private string _keyInput = "";

    public string KeyText => HasKey ? "ключ есть" : "ключ не задан";
    public string KeyWatermark => HasKey ? "••••••••••••" : "вставь ключ";

    partial void OnHasKeyChanged(bool value)
    {
        OnPropertyChanged(nameof(KeyText));
        OnPropertyChanged(nameof(KeyWatermark));
    }

    [RelayCommand]
    private void SaveKey()
    {
        var v = KeyInput;
        KeyInput = "";
        _saveKey(Id, v);
    }

    [RelayCommand]
    private void RemoveKey() => _removeKey(Id);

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
