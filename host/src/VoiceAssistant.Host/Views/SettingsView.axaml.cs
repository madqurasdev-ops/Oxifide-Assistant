using Avalonia.Controls;
using Avalonia.Threading;

namespace VoiceAssistant.Host.Views;

public partial class SettingsView : UserControl
{
    public SettingsView() => InitializeComponent();

    /// <summary>Banner «Открыть настройки»: lands on the provider key fields.</summary>
    public void ScrollToKeys() =>
        Dispatcher.UIThread.Post(() => KeysCard.BringIntoView(), DispatcherPriority.Loaded);

    /// <summary>«Открыть» on the status memory card lands on the memory block.</summary>
    public void ScrollToMemory() =>
        Dispatcher.UIThread.Post(() => MemoryCard.BringIntoView(), DispatcherPriority.Loaded);
}
