using Avalonia.Data.Converters;
using Avalonia.Media;
using VoiceAssistant.Core.Modules;

namespace VoiceAssistant.Host.Converters;

public static class ModuleConverters
{
    public static IBrush DotBrush(ModuleState s) => s switch
    {
        ModuleState.Running => Listen,
        ModuleState.Starting => Accent,
        ModuleState.Crashed => Error,
        ModuleState.Stopping => Muted,
        _ => Dim,
    };

    public static IBrush TextBrush(ModuleState s) => s switch
    {
        ModuleState.Running => Listen,
        ModuleState.Crashed => Error,
        _ => Muted,
    };

    public static IBrush DimBrush => Dim;
    public static IBrush ErrorBrush => Error;

    private static readonly IBrush Dim = new SolidColorBrush(Color.Parse("#6B5E49"));
    private static readonly IBrush Listen = new SolidColorBrush(Color.Parse("#7A9E62"));
    private static readonly IBrush Accent = new SolidColorBrush(Color.Parse("#C4923A"));
    private static readonly IBrush Error = new SolidColorBrush(Color.Parse("#B85A42"));
    private static readonly IBrush Muted = new SolidColorBrush(Color.Parse("#9A8B70"));

    /// <summary>Dot of a module row (UI-SPEC §7.2).</summary>
    public static readonly IValueConverter Dot = new FuncValueConverter<ModuleState, IBrush>(s => s switch
    {
        ModuleState.Running => Listen,
        ModuleState.Starting => Accent,
        ModuleState.Crashed => Error,
        ModuleState.Stopping => Muted,
        _ => Dim,
    });

    /// <summary>Status text colour: active modules in phosphor green, the rest dim.</summary>
    public static readonly IValueConverter Text = new FuncValueConverter<ModuleState, IBrush>(s => s switch
    {
        ModuleState.Running => Listen,
        ModuleState.Crashed => Error,
        _ => Muted,
    });
}

public static class ValueConverters
{
    /// <summary>0..1 progress → width fraction of a fixed-width bar (parameter = full width).</summary>
    public static readonly IValueConverter BarWidth = new FuncValueConverter<double, object?, double>((p, w) =>
        Math.Clamp(p, 0, 1) * (w is string s && double.TryParse(s, System.Globalization.CultureInfo.InvariantCulture, out var d) ? d : 200));

    public static readonly IValueConverter IsZero = new FuncValueConverter<int, bool>(n => n == 0);
}
