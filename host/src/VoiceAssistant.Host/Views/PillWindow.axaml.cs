using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.VisualTree;

namespace VoiceAssistant.Host.Views;

public partial class PillWindow : Window
{
    public PillWindow()
    {
        InitializeComponent();
        Root.PointerPressed += (_, e) =>
        {
            if (e.Source is Visual v && v.FindAncestorOfType<Button>(includeSelf: true) != null) return;
            if (e.GetCurrentPoint(this).Properties.IsLeftButtonPressed) BeginMoveDrag(e);
        };
    }

    /// <summary>Bottom-left, away from the Mainframe (UI-SPEC §8.3).</summary>
    public void PlaceBottomLeft()
    {
        var screen = Screens.ScreenFromWindow(this) ?? Screens.Primary;
        if (screen is null) return;
        var area = screen.WorkingArea;
        Position = new PixelPoint(area.X + (int)(16 * screen.Scaling), area.Bottom - (int)((Height + 16) * screen.Scaling));
    }
}
