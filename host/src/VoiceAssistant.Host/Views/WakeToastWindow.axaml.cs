using Avalonia;
using Avalonia.Animation;
using Avalonia.Animation.Easings;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Styling;
using Avalonia.VisualTree;
using VoiceAssistant.Host.ViewModels;

namespace VoiceAssistant.Host.Views;

public partial class WakeToastWindow : Window
{
    public WakeToastWindow()
    {
        InitializeComponent();
        Root.PointerPressed += (_, e) =>
        {
            if (e.Source is Visual v && v.FindAncestorOfType<Button>(includeSelf: true) != null) return;
            (DataContext as MainViewModel)?.OpenFromToastCommand.Execute(null);
        };
    }

    /// <summary>Above the taskbar on the right, or above the pill when it is on screen.</summary>
    public void PlaceNear(Window? pill)
    {
        var screen = Screens.ScreenFromWindow(this) ?? Screens.Primary;
        if (screen is null) return;
        var area = screen.WorkingArea;
        var s = screen.Scaling;
        Position = pill is { IsVisible: true }
            ? new PixelPoint(pill.Position.X, pill.Position.Y - (int)((Height + 8) * s))
            : new PixelPoint(area.Right - (int)((Width + 16) * s), area.Bottom - (int)((Height + 16) * s));
    }

    /// <summary>Enter: 180 ms, opacity + 8 px up. One-shot, never runs while hidden.</summary>
    public void PlayEnter()
    {
        var animation = new Animation
        {
            Duration = TimeSpan.FromMilliseconds(180),
            Easing = new CubicEaseOut(),
            FillMode = FillMode.Forward,
            Children =
            {
                new KeyFrame { Cue = new Cue(0), Setters = { new Setter(OpacityProperty, 0.0), new Setter(TranslateTransform.YProperty, 8.0) } },
                new KeyFrame { Cue = new Cue(1), Setters = { new Setter(OpacityProperty, 1.0), new Setter(TranslateTransform.YProperty, 0.0) } },
            },
        };
        _ = animation.RunAsync(Root);
    }
}
