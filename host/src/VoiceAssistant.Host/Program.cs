using Avalonia;

namespace VoiceAssistant.Host;

internal static class Program
{
    [STAThread]
    public static void Main(string[] args)
    {
        // Whatever ends the UI loop (tray "Exit", session logoff, unhandled exception), stop the modules before the
        // process exits. On Windows a Job Object additionally kills them if the host itself is killed.
        AppDomain.CurrentDomain.ProcessExit += (_, _) => App.Instance?.Shutdown();
        try
        {
            BuildAvaloniaApp().StartWithClassicDesktopLifetime(args, Avalonia.Controls.ShutdownMode.OnExplicitShutdown);
        }
        finally
        {
            App.Instance?.Shutdown();
        }
    }

    /// <summary>
    /// Idle footprint (UI-SPEC §8.1: host limit 200 MB): the UI is flat (opacity-only animations), so GPU compositing
    /// buys nothing, while GL init loads Mesa/LLVM (~55 MB RSS on Linux) or ANGLE/D3D on Windows.
    /// Software rendering is the default; <c>VA_RENDERING=gpu</c> restores Avalonia's automatic choice.
    /// </summary>
    public static AppBuilder BuildAvaloniaApp()
    {
        var builder = AppBuilder.Configure<App>().UsePlatformDetect().WithInterFont().LogToTrace();
        if (!string.Equals(Environment.GetEnvironmentVariable("VA_RENDERING"), "gpu", StringComparison.OrdinalIgnoreCase))
        {
            builder = builder
                .With(new X11PlatformOptions { RenderingMode = [X11RenderingMode.Software] })
                .With(new Win32PlatformOptions { RenderingMode = [Win32RenderingMode.Software] });
        }
        return builder;
    }
}
