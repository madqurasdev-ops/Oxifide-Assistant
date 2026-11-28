using System.Collections.Concurrent;
using System.ComponentModel;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using Avalonia.Platform;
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

    public override void Initialize() => AvaloniaXamlLoader.Load(this);

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var registry = ModuleRegistry.Load(ModuleRegistry.FindConfigPath());
            // .env lives in the repo root (one level above host/modules.json). Thread-safe: settings change it at runtime.
            var env = new ConcurrentDictionary<string, string>(DotEnv.Load(Path.Combine(registry.BaseDirectory, "..", ".env")));
            var store = new SettingsStore(SettingsStore.DefaultPath());
            var settings = store.Load(env);
            var keys = BrainStatusService.FromEnv(env);
            var provider = SettingsViewModel.EffectiveProvider(settings.BrainProvider, keys);
            var applier = new ModuleSettingsApplier(env);
            applier.Apply(settings, provider); // before any module starts
            env[EnvKeys.BrainProviderOrder] = settings.ToModuleEnv(provider)[EnvKeys.BrainProviderOrder];

            _modules = new ModuleManager(registry, env);
            var pipeline = new AssistantPipeline(_modules);
            var keyStore = new EnvFileKeyStore(Path.Combine(registry.BaseDirectory, "..", ".env"), env);
            var settingsVm = new SettingsViewModel(store, settings, new McpMemoryActions(_modules), keys, keyStore);
            _vm = new MainViewModel(_modules, pipeline, settingsVm, new BrainStatusService(_modules, env), applier,
                new VoiceStatusService(_modules));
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
            desktop.ShutdownRequested += async (_, _) => await ShutdownAsync();
            _ = _modules.StartAutostartAsync();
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

    private async Task ShutdownAsync()
    {
        _vm?.Dispose();
        if (_tray != null) _tray.IsVisible = false;
        if (_modules != null) await _modules.DisposeAsync();
    }

    private async void OnTrayExit(object? sender, EventArgs e)
    {
        await ShutdownAsync();
        (ApplicationLifetime as IClassicDesktopStyleApplicationLifetime)?.Shutdown();
    }
}
