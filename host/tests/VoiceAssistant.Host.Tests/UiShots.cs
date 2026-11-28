using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Headless.XUnit;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Threading;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Host.Services;
using VoiceAssistant.Host.ViewModels;
using VoiceAssistant.Host.Views;
using Xunit;

namespace VoiceAssistant.Host.Tests;

/// <summary>
/// Renders the six review screens with the real views/styles (headless Skia). Always renders (smoke test);
/// PNGs are written only when VA_UI_SHOTS_DIR is set.
/// </summary>
public class UiShots
{
    private static readonly string? OutDir = Environment.GetEnvironmentVariable("VA_UI_SHOTS_DIR");

    private static MainViewModel DemoVm()
    {
        var vm = Fixtures.MainVm(out var memory, out _, out _);
        var t = DateTimeOffset.Now.Date.AddHours(10).AddMinutes(21);
        vm.AddLine(new ChatLine("user", "Напомни вечером выключить свет в мастерской.", t));
        vm.AddLine(new ChatLine("assistant", "Запомнил. В 21:30 скажу.", t, "nvidia · llama"));
        memory.Stats = new MemoryStats(24, DateTimeOffset.Now.Date.AddHours(9).AddMinutes(40), true);
        vm.Settings.SetMemoryStats(memory.Stats);
        // Screens show the idle host with all modules asleep (measured ≈142 MB), not the test runner's own working set.
        vm.HostMemory = "Хост 142 МБ · всего 142 МБ · лимит 200 МБ";
        vm.IsOverRamLimit = false;
        return vm;
    }

    private static void Pump()
    {
        for (var i = 0; i < 5; i++) Dispatcher.UIThread.RunJobs();
        AvaloniaHeadlessPlatform.ForceRenderTimerTick();
        Dispatcher.UIThread.RunJobs();
    }

    private static void Save(TopLevel top, string name)
    {
        Pump();
        var frame = top.CaptureRenderedFrame();
        Assert.NotNull(frame);
        if (OutDir is null) return;
        Directory.CreateDirectory(OutDir);
        frame!.Save(Path.Combine(OutDir, name));
    }

    [AvaloniaFact]
    public void Status_tab()
    {
        var w = new MainWindow { DataContext = DemoVm() };
        w.Show();
        Save(w, "01-status.png");
        w.Close();
    }

    [AvaloniaFact]
    public void Settings_tab()
    {
        var vm = DemoVm();
        vm.ActiveTab = MainTab.Settings;
        var w = new MainWindow { DataContext = vm, Height = 1180 }; // full scroll column in one frame
        w.Show();
        Save(w, "02-settings.png");
        vm.Settings.AskClearAllCommand.Execute(null);
        w.Height = 640;
        Save(w, "02b-settings-confirm-clear.png");
        w.Close();
    }

    [AvaloniaFact]
    public void Pill()
    {
        var vm = DemoVm();
        var p = new PillWindow { DataContext = vm };
        p.Show();
        Save(p, "03-pill.png");
        vm.ToggleMicCommand.Execute(null);
        Save(p, "03b-pill-muted.png");
        p.Close();
    }

    [AvaloniaFact]
    public void Tray_menu()
    {
        // The native tray menu cannot be captured headless: this draws the same items/texts from the VM
        // that App.SyncTray puts into the NativeMenu, next to the real tray icons.
        var vm = DemoVm();
        vm.IsWindowVisible = false;
        Window Menu(MainViewModel m, string icon) => new()
        {
            Width = 240, Height = 132, Background = new SolidColorBrush(Color.Parse("#12100C")),
            Content = new StackPanel
            {
                Margin = new Thickness(12), Spacing = 8,
                Children =
                {
                    new Border
                    {
                        Background = new SolidColorBrush(Color.Parse("#1A1713")),
                        BorderBrush = new SolidColorBrush(Color.Parse("#3F372C")), BorderThickness = new Thickness(1),
                        Padding = new Thickness(0, 4),
                        Child = new StackPanel
                        {
                            Children =
                            {
                                Item(m.TrayToggleText), Item(m.TrayMicText),
                                new Border { Height = 1, Margin = new Thickness(0, 4), Background = new SolidColorBrush(Color.Parse("#2E2922")) },
                                Item("Выход"),
                            },
                        },
                    },
                    new StackPanel
                    {
                        Orientation = Orientation.Horizontal, Spacing = 6, HorizontalAlignment = HorizontalAlignment.Right,
                        Children =
                        {
                            new TextBlock { Text = m.TrayToolTip, FontSize = 10, Foreground = new SolidColorBrush(Color.Parse("#9A8B70")), VerticalAlignment = VerticalAlignment.Center },
                            new Image { Width = 16, Height = 16, Source = new Avalonia.Media.Imaging.Bitmap(Avalonia.Platform.AssetLoader.Open(new Uri($"avares://VoiceAssistant.Host/Assets/{icon}"))) },
                        },
                    },
                },
            },
        };
        static TextBlock Item(string text) => new()
        {
            Text = text, FontSize = 12, Margin = new Thickness(12, 5), Foreground = new SolidColorBrush(Color.Parse("#E8DCC6")),
        };

        var on = Menu(vm, "tray.png");
        on.Show();
        Save(on, "04-tray-menu.png");
        on.Close();
        vm.ToggleMicCommand.Execute(null);
        var off = Menu(vm, "tray-muted.png");
        off.Show();
        Save(off, "04b-tray-menu-muted.png");
        off.Close();
        vm.ToggleMicCommand.Execute(null);
        vm.MicUnavailable = true; // no input device → error icon (error > muted > normal)
        Assert.Equal(VoiceAssistant.Host.ViewModels.TrayIconKind.Error, vm.TrayIcon);
        var err = Menu(vm, VoiceAssistant.Host.App.TrayAsset(vm.TrayIcon).Replace(".ico", ".png"));
        err.Show();
        Save(err, "04c-tray-menu-error.png");
        err.Close();
    }

    [AvaloniaFact]
    public void Toast()
    {
        var vm = DemoVm();
        vm.IsWindowVisible = false;
        vm.State = AssistantState.Listening;
        Assert.True(vm.IsToastVisible);
        var t = new WakeToastWindow { DataContext = vm };
        t.Show();
        Save(t, "05-toast.png");
        t.Close();
    }

    [AvaloniaFact]
    public void Brain_loading()
    {
        var vm = DemoVm();
        var w = new MainWindow { DataContext = vm, Height = 280 };
        vm.BeginBrainLoading();
        vm.Loading.Tick(TimeSpan.FromSeconds(3.1));
        w.Show();
        Save(w, "06-loading.png");
        w.Close();
    }

    // ---- inline errors (SPEC-ADDENDUM-errors) --------------------------------------------------

    [AvaloniaFact]
    public void Error_no_key()
    {
        var vm = Fixtures.MainVm(out var memory, out _, out _, [new("nvidia", false), new("gemini", false), new("openrouter", false)]);
        vm.HostMemory = "Хост 142 МБ · всего 142 МБ · лимит 200 МБ";
        vm.IsOverRamLimit = false;
        var t = DateTimeOffset.Now.Date.AddHours(11).AddMinutes(24);
        vm.AddLine(new ChatLine("user", "Что сегодня по делам?", t));
        vm.AddLine(new ChatLine("assistant",
            "Мозги у меня пока не подключены. Время, дату, таймер и счёт — могу. Для остального нужен ключ, куда его вписать — написал на экране.",
            t, "Мозги не настроены"));
        var w = new MainWindow { DataContext = vm };
        w.Show();
        Assert.True(vm.IsNoKeyBanner);
        Save(w, "07-error-nokey.png");
        w.Close();
    }

    [AvaloniaFact]
    public void Error_no_mic()
    {
        var vm = DemoVm();
        vm.MicUnavailable = true;
        var w = new MainWindow { DataContext = vm };
        w.Show();
        Save(w, "08-error-nomic.png");
        w.Close();
    }

    [AvaloniaFact]
    public void Settings_no_cuda()
    {
        var vm = DemoVm();
        vm.Settings.SetTtsFallback(new TtsFallbackInfo("no_cuda", "нет CUDA", "CUDA is not available to torch"));
        vm.ActiveTab = MainTab.Settings;
        var w = new MainWindow { DataContext = vm };
        w.Show();
        Save(w, "09-settings-nocuda.png");
        w.Close();
    }

    [AvaloniaFact]
    public void Settings_keys_masked()
    {
        var vm = DemoVm(); // NVIDIA and OpenRouter keys are saved (dots), Gemini is empty (plain placeholder)
        var w = new MainWindow { DataContext = vm };
        w.Show();
        vm.OpenKeysCommand.Execute(null); // the banner action: Settings tab scrolled to the key fields
        Pump();
        Save(w, "10-keys-masked.png");
        w.Close();
    }

    // ---- lamp states on the Mainframe window ---------------------------------------------------

    [AvaloniaTheory]
    [InlineData("11-lamp-idle.png", AssistantState.Idle, true)]
    [InlineData("12-lamp-listening.png", AssistantState.Listening, true)]
    [InlineData("13-lamp-thinking.png", AssistantState.Thinking, true)]
    [InlineData("14-lamp-speaking.png", AssistantState.Speaking, true)]
    [InlineData("15-lamp-muted.png", AssistantState.Idle, false)]
    public void Lamp_state(string file, AssistantState state, bool mic)
    {
        var vm = DemoVm();
        vm.MicEnabled = mic;
        vm.State = state;
        var w = new MainWindow { DataContext = vm };
        w.Show();
        Save(w, file);
        w.Close();
    }
}
