using Avalonia.Data.Converters;
using Avalonia.Media;
using VoiceAssistant.Core.Pipeline;

namespace VoiceAssistant.Host.Converters;

public static class StateConverters
{
    public static readonly IValueConverter Brush = new FuncValueConverter<AssistantState, IBrush>(s => s switch
    {
        AssistantState.Listening => new SolidColorBrush(Color.Parse("#4FD1C5")),
        AssistantState.Thinking => new SolidColorBrush(Color.Parse("#B794F4")),
        AssistantState.Speaking => new SolidColorBrush(Color.Parse("#63B3ED")),
        AssistantState.Error => new SolidColorBrush(Color.Parse("#FC8181")),
        _ => new SolidColorBrush(Color.Parse("#4A5568")),
    });

    public static readonly IValueConverter IsActive =
        new FuncValueConverter<AssistantState, bool>(s => s is AssistantState.Listening or AssistantState.Thinking or AssistantState.Speaking);
}

public static class BoolText
{
    public static readonly IValueConverter StopStart = new FuncValueConverter<bool, string>(running => running ? "Стоп" : "Пуск");
}
