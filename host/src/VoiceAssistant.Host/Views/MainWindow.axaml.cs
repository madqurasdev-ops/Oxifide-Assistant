using System.Collections.Specialized;
using Avalonia.Controls;
using Avalonia.Threading;
using VoiceAssistant.Host.ViewModels;

namespace VoiceAssistant.Host.Views;

public partial class MainWindow : Window
{
    public MainWindow()
    {
        InitializeComponent();
        DataContextChanged += (_, _) =>
        {
            if (DataContext is MainViewModel vm)
                vm.Lines.CollectionChanged += OnLinesChanged;
        };
    }

    private void OnLinesChanged(object? sender, NotifyCollectionChangedEventArgs e) =>
        Dispatcher.UIThread.Post(() => Feed.ScrollToEnd(), DispatcherPriority.Background);

    /// <summary>Closing the window hides it to the tray; exit via the tray menu.</summary>
    protected override void OnClosing(WindowClosingEventArgs e)
    {
        if (!e.IsProgrammatic)
        {
            e.Cancel = true;
            Hide();
        }
        base.OnClosing(e);
    }
}
