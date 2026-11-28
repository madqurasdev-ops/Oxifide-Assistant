using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.VisualTree;
using VoiceAssistant.Host.ViewModels;

namespace VoiceAssistant.Host.Views;

public partial class MainWindow : Window
{
    public MainWindow()
    {
        InitializeComponent();
        Header.PointerPressed += OnHeaderPressed;
        MinimizeButton.Click += (_, _) => Hide();
        CloseButton.Click += (_, _) => Hide();
        KeyDown += OnKeyDown;
    }

    protected override void OnDataContextChanged(EventArgs e)
    {
        base.OnDataContextChanged(e);
        if (DataContext is MainViewModel vm)
        {
            vm.ScrollToMemoryRequested += () => SettingsTab.ScrollToMemory();
            vm.ScrollToKeysRequested += () => SettingsTab.ScrollToKeys();
        }
    }

    /// <summary>Bottom-right of the working area (UI-SPEC §5).</summary>
    public void PlaceBottomRight()
    {
        var screen = Screens.ScreenFromWindow(this) ?? Screens.Primary;
        if (screen is null) return;
        var area = screen.WorkingArea;
        var scale = screen.Scaling;
        Position = new PixelPoint(area.Right - (int)((Width + 16) * scale), area.Bottom - (int)((Height + 16) * scale));
    }

    // Closing hides to tray; the process lives until «Выход» in the tray menu.
    protected override void OnClosing(WindowClosingEventArgs e)
    {
        if (e.CloseReason is WindowCloseReason.WindowClosing or WindowCloseReason.Undefined && !e.IsProgrammatic)
        {
            e.Cancel = true;
            Hide();
        }
        base.OnClosing(e);
    }

    private void OnHeaderPressed(object? sender, PointerPressedEventArgs e)
    {
        if (e.Source is Visual v && v.FindAncestorOfType<Button>(includeSelf: true) != null) return;
        if (e.GetCurrentPoint(this).Properties.IsLeftButtonPressed) BeginMoveDrag(e);
    }

    private void OnKeyDown(object? sender, KeyEventArgs e)
    {
        if (DataContext is not MainViewModel vm || e.Source is TextBox) return;
        switch (e.Key)
        {
            case Key.Left: vm.ActiveTab = MainTab.Status; e.Handled = true; break;
            case Key.Right: vm.ActiveTab = MainTab.Settings; e.Handled = true; break;
            case Key.Escape when vm.Settings.IsConfirmClearOpen: vm.Settings.IsConfirmClearOpen = false; e.Handled = true; break;
        }
    }
}
