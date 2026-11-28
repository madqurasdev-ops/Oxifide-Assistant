using System.Collections.Concurrent;
using System.ComponentModel;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using Avalonia.Platform;
using VoiceAssistant.Core.Diagnostics;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Host.Services;
using VoiceAssistant.Host.ViewModels;
using VoiceAssistant.Host.Views;

namespace VoiceAssistant.Host;

public partial class App : Application
{
    private ModuleManager? _modules;
    private MainViewModel? _vm;
    private MainWindow? _window;
    private PillWindow? _pill;
    private WakeToastWindow? _toast;
    private TrayIcon? _tray;
    private NativeMenuItem? _trayToggle;
    private NativeMenuItem? _trayMic;
    private WindowIcon? _iconOn;
    private WindowIcon? _iconMuted;
    private WindowIcon? _iconError;
    private HostLog? _log;
    private FileSystemWatcher? _envWatcher;
    private CancellationTokenSource? _envDebounce;
    private string? _envPath;
    private ConcurrentDictionary<string, string>? _env;
    private ModuleSettingsApplier? _applier;
    private int _shutdown;

    /// <summary>Program.Main calls <see cref="Shutdown"/> after the UI loop ends (any exit path), so no module outlives the host.</summary>
    public static App? Instance { get; private set; }

    public override void Initialize() => AvaloniaXamlLoader.Load(this);

    public override void OnFrameworkInitializationCompleted()
    {
        Instance = this;
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var registry = ModuleRegistry.Load(ModuleRegistry.FindConfigPath());
            // .env lives in the repo root (one level above host/modules.json). Thread-safe: settings change it at runtime.
            _envPath = Path.GetFullPath(Path.Combine(registry.BaseDirectory, "..", ".env"));
            var env = new ConcurrentDictionary<string, string>(DotEnv.Load(_envPath));
            _env = env;
            try
            {
                _log = new HostLog(HostLog.DefaultDirectory(env));
                _log.RedactValues(env.Values);
                _log.Write("host", $"start {typeof(App).Assembly.GetName().Version} pid={Environment.ProcessId} " +
                                   $"modules={registry.BaseDirectory} env={(File.Exists(_envPath) ? _envPath : "нет .env")}");
            }
            catch (Exception ex)
            {
                System.Diagnostics.Debug.WriteLine($"host log unavailable: {ex.Message}");
            }
            var store = new SettingsStore(SettingsStore.DefaultPath());
            var settings = store.Load(env);
            var keys = BrainStatusService.FromEnv(env);
            var provider = SettingsViewModel.EffectiveProvider(settings.BrainProvider, keys);
            var applier = new ModuleSettingsApplier(env);
            _applier = applier;
            applier.Apply(settings, provider); // before any module starts
            env[EnvKeys.BrainProviderOrder] = settings.ToModuleEnv(provider)[EnvKeys.BrainProviderOrder];

            // The same (mutable) dictionary: settings write into it and modules read it at their next start.
            _modules = new ModuleManager(registry, env);
            _modules.Log += (m, line) => _log?.Write(m, line);
            if (registry.ApplyIdleOverride(Environment.GetEnvironmentVariable(ModuleRegistry.IdleOverrideEnv)))
                _log?.Write("host", $"{ModuleRegistry.IdleOverrideEnv} → idle timeout overridden for all idling modules");
            // Every module state transition (Starting/Running/Stopping/Stopped/Crashed) as `state=<State>` for e2e checks.
            var lastStates = new ConcurrentDictionary<string, ModuleState>();
            _modules.StatusChanged += s =>
            {
                if (lastStates.TryGetValue(s.Name, out var prev) && prev == s.State) return;
                lastStates[s.Name] = s.State;
                _log?.Write(s.Name, s.State is ModuleState.Crashed ? $"state={s.State} error={s.LastError}" : $"state={s.State} pid={s.ProcessId}");
            };
            var pipeline = new AssistantPipeline(_modules);
            pipeline.Options.WakeWordEnabled = settings.WakeWordEnabled;
            pipeline.Options.SpeakReplies = settings.SpeakReplies;
            pipeline.ErrorOccurred += e => _log?.Write("pipeline", e);
            pipeline.StateChanged += st => _log?.Write("pipeline", $"state={st}"); // Idle/Listening/Thinking/Speaking/Error
            pipeline.Diagnostic += e => _log?.Write("pipeline", e);
            var keyStore = new EnvFileKeyStore(Path.Combine(registry.BaseDirectory, "..", ".env"), env);
            var settingsVm = new SettingsViewModel(store, settings, new McpMemoryActions(_modules), keys, keyStore);
            _vm = new MainViewModel(_modules, pipeline, settingsVm, new BrainStatusService(_modules, env), applier,
                new VoiceStatusService(_modules), music: new MusicStatusService(_modules));
            _vm.ShowWindowRequested += ShowWindow;
            _vm.PropertyChanged += OnVmPropertyChanged;

            _window = new MainWindow { DataContext = _vm };
            _window.PropertyChanged += (_, e) =>
            {
                if (e.Property == Visual.IsVisibleProperty) _vm.IsWindowVisible = _window.IsVisible;
            };
            _window.Opened += (_, _) => _window.PlaceBottomRight();
            _window.Show();

            if (settings.ShowPill)
            {
                _pill = new PillWindow { DataContext = _vm };
                _pill.Opened += (_, _) => _pill.PlaceBottomLeft();
                _pill.Show();
            }

            CreateTray();
            desktop.ShutdownRequested += (_, _) => Shutdown();
            WatchEnv();
            _ = _modules.StartAutostartAsync();
            _ = pipeline.StartAsync();
            foreach (var warning in settings.Warnings)
                _log?.Write("settings", warning);
        }
        base.OnFrameworkInitializationCompleted();
    }

    // ---- tray (UI-SPEC §7.12): show/hide, mic, —, exit; muted icon when the mic is off -------------

    private void CreateTray()
    {
        _iconOn = LoadIcon(TrayAsset(TrayIconKind.Normal));
        _iconMuted = LoadIcon(TrayAsset(TrayIconKind.Muted));
        _iconError = LoadIcon(TrayAsset(TrayIconKind.Error));
        _trayToggle = new NativeMenuItem();
        _trayToggle.Click += (_, _) => ToggleWindow();
        _trayMic = new NativeMenuItem();
        _trayMic.Click += (_, _) => _vm?.ToggleMicCommand.Execute(null);
        var exit = new NativeMenuItem("Выход");
        exit.Click += OnTrayExit;
        _tray = new TrayIcon
        {
            Menu = new NativeMenu { Items = { _trayToggle, _trayMic, new NativeMenuItemSeparator(), exit } },
        };
        _tray.Clicked += (_, _) => ToggleWindow();
        TrayIcon.SetIcons(this, new TrayIcons { _tray });
        SyncTray();
    }

    /// <summary>Asset file of a tray icon variant.</summary>
    public static string TrayAsset(TrayIconKind kind) => kind switch
    {
        TrayIconKind.Error => "tray-error.ico",
        TrayIconKind.Muted => "tray-muted.ico",
        _ => "tray.ico",
    };

    private static WindowIcon LoadIcon(string name) =>
        new(AssetLoader.Open(new Uri($"avares://VoiceAssistant.Host/Assets/{name}")));

    private void SyncTray()
    {
        if (_vm is null || _tray is null) return;
        _trayToggle!.Header = _vm.TrayToggleText;
        _trayMic!.Header = _vm.TrayMicText;
        _tray.ToolTipText = _vm.TrayToolTip;
        _tray.Icon = _vm.TrayIcon switch
        {
            TrayIconKind.Error => _iconError,
            TrayIconKind.Muted => _iconMuted,
            _ => _iconOn,
        };
    }

    private void OnVmPropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        switch (e.PropertyName)
        {
            case nameof(MainViewModel.TrayToggleText) or nameof(MainViewModel.TrayMicText)
                or nameof(MainViewModel.TrayToolTip) or nameof(MainViewModel.MicEnabled)
                or nameof(MainViewModel.TrayIcon):
                SyncTray();
                break;
            case nameof(MainViewModel.IsToastVisible):
                SyncToast();
                break;
        }
    }

    // ---- toast window: created lazily, closed (not kept hidden) when done ----------------------------

    private void SyncToast()
    {
        if (_vm is null) return;
        if (_vm.IsToastVisible)
        {
            if (_toast is null)
            {
                _toast = new WakeToastWindow { DataContext = _vm };
                _toast.Opened += (_, _) =>
                {
                    _toast?.PlaceNear(_pill);
                    _toast?.PlayEnter();
                };
                _toast.Closed += (_, _) => _toast = null;
                _toast.Show();
            }
        }
        else
        {
            _toast?.Close();
            _toast = null;
        }
    }

    private void ShowWindow()
    {
        if (_window is null) return;
        _window.Show();
        _window.Activate();
    }

    private void ToggleWindow()
    {
        if (_window == null) return;
        if (_window.IsVisible) _window.Hide();
        else ShowWindow();
    }

    // ---- .env hot reload: the owner pastes an API key while the app runs ------------------------------

    private void WatchEnv()
    {
        if (_envPath == null) return;
        try
        {
            _envWatcher = new FileSystemWatcher(Path.GetDirectoryName(_envPath)!, Path.GetFileName(_envPath))
            {
                NotifyFilter = NotifyFilters.LastWrite | NotifyFilters.FileName | NotifyFilters.Size | NotifyFilters.CreationTime,
                EnableRaisingEvents = true,
            };
            FileSystemEventHandler h = (_, _) => ScheduleEnvReload();
            _envWatcher.Changed += h;
            _envWatcher.Created += h;
            _envWatcher.Renamed += (_, _) => ScheduleEnvReload();
        }
        catch (Exception ex)
        {
            _log?.Write("host", $".env watcher unavailable: {ex.Message}");
        }
    }

    private void ScheduleEnvReload()
    {
        var cts = new CancellationTokenSource();
        Interlocked.Exchange(ref _envDebounce, cts)?.Cancel(); // editors save in several writes: debounce
        _ = Task.Run(async () =>
        {
            try
            {
                await Task.Delay(TimeSpan.FromSeconds(1), cts.Token);
                if (_modules == null || _envPath == null || _env == null) return;
                var file = DotEnv.Load(_envPath);
                _log?.RedactValues(file.Values);
                // Keys owned by the Settings tab stay as the UI set them; everything else follows the file.
                var changed = new List<string>();
                foreach (var (k, v) in file)
                {
                    if (ModuleSettingsApplier.IsSettingsKey(k)) continue;
                    if (_env.TryGetValue(k, out var old) && old == v) continue;
                    _env[k] = v;
                    changed.Add(k);
                }
                var restarted = await _modules.RestartForChangedKeysAsync(changed);
                if (restarted.Count > 0) _log?.Write("host", $".env reloaded, restarted: {string.Join(", ", restarted)}");
            }
            catch (OperationCanceledException) { }
            catch (Exception ex) { _log?.Write("host", $".env reload failed: {ex.Message}"); }
        });
    }

    /// <summary>Idempotent: stop listening/TTS, stop every module (stdin close → wait → kill tree), flush the log.</summary>
    public void Shutdown()
    {
        if (Interlocked.Exchange(ref _shutdown, 1) == 1) return;
        _log?.Write("host", "shutdown");
        _envWatcher?.Dispose();
        _vm?.Dispose();
        if (_tray != null) _tray.IsVisible = false;
        _modules?.Shutdown(TimeSpan.FromSeconds(8));
        _log?.Dispose();
    }

    private void OnTrayExit(object? sender, EventArgs e)
    {
        Shutdown();
        (ApplicationLifetime as IClassicDesktopStyleApplicationLifetime)?.Shutdown();
    }
}
