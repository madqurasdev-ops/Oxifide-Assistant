using Avalonia;
using Avalonia.Controls;

namespace VoiceAssistant.Host.Controls;

/// <summary>Panel with an uppercase section label (theme "Card" in Styles/Controls.axaml).</summary>
public class Card : ContentControl
{
    public static readonly StyledProperty<string?> HeaderProperty =
        AvaloniaProperty.Register<Card, string?>(nameof(Header));

    public string? Header
    {
        get => GetValue(HeaderProperty);
        set => SetValue(HeaderProperty, value);
    }
}
