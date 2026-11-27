using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Host.ViewModels;
using VoiceAssistant.Host.Views;

namespace VoiceAssistant.Host;

public partial class App : Application
{
    private ModuleManager? _modules;
    private MainViewModel? _vm;
    private MainWindow? _window;

    public override void Initialize() => AvaloniaXamlLoader.Load(this);

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var registry = ModuleRegistry.Load(ModuleRegistry.FindConfigPath());
            // .env lives in the repo root (one level above host/modules.json).
            var env = DotEnv.Load(Path.Combine(registry.BaseDirectory, "..", ".env"));
            _modules = new ModuleManager(registry, env);
            var pipeline = new AssistantPipeline(_modules);
            _vm = new MainViewModel(_modules, pipeline);
            _window = new MainWindow { DataContext = _vm };
            _window.Show();
            desktop.ShutdownRequested += async (_, _) => await ShutdownAsync();
            _ = _modules.StartAutostartAsync();
        }
        base.OnFrameworkInitializationCompleted();
    }

    private async Task ShutdownAsync()
    {
        _vm?.Dispose();
        if (_modules != null) await _modules.DisposeAsync();
    }

    private void ToggleWindow()
    {
        if (_window == null) return;
        if (_window.IsVisible) _window.Hide();
        else
        {
            _window.Show();
            _window.Activate();
        }
    }

    private void OnTrayClicked(object? sender, EventArgs e) => ToggleWindow();
    private void OnTrayToggle(object? sender, EventArgs e) => ToggleWindow();
    private void OnTrayListen(object? sender, EventArgs e) => _vm?.PushToTalkCommand.Execute(null);

    private async void OnTrayExit(object? sender, EventArgs e)
    {
        await ShutdownAsync();
        (ApplicationLifetime as IClassicDesktopStyleApplicationLifetime)?.Shutdown();
    }
}
