using Avalonia.Headless.XUnit;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Host.Controls;
using VoiceAssistant.Host.ViewModels;
using Xunit;

namespace VoiceAssistant.Host.Tests;

public class MainViewModelTests
{
    [AvaloniaFact]
    public void Starts_listening_with_masculine_texts_and_no_ptt()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        Assert.True(vm.MicEnabled); // PipelineOptions.WakeWordEnabled defaults to true → mic on at launch
        Assert.Equal("Скажи «Артём» · микрофон работает", vm.StateText);
        Assert.Equal(LampState.Idle, vm.LampState);
        Assert.DoesNotContain(typeof(MainViewModel).GetProperties(), p => p.Name.Contains("PushToTalk"));
        Assert.DoesNotContain("Готова", vm.StateText);
    }

    [AvaloniaFact]
    public void Mic_toggle_updates_tray_and_lamp()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        Assert.Equal("Микрофон: включён", vm.TrayMicText);
        Assert.Equal("Артём", vm.TrayToolTip);
        vm.ToggleMicCommand.Execute(null);
        Assert.False(vm.MicEnabled);
        Assert.Equal("Микрофон: выключен", vm.TrayMicText);
        Assert.Equal("Артём · микрофон выключен", vm.TrayToolTip);
        Assert.Equal("Микрофон выключен · «Артём» не слышит", vm.StateText);
        Assert.Equal(LampState.Muted, vm.LampState);
    }

    [AvaloniaFact]
    public void Tray_toggle_text_follows_window_visibility()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        Assert.Equal("Скрыть окно", vm.TrayToggleText);
        vm.IsWindowVisible = false;
        Assert.Equal("Показать окно", vm.TrayToggleText);
    }

    [AvaloniaFact]
    public void Toast_only_when_window_hidden_and_until_reply_ends()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        vm.State = AssistantState.Listening;
        Assert.False(vm.IsToastVisible); // Mainframe on screen → no toast
        vm.State = AssistantState.Idle;

        vm.IsWindowVisible = false;
        vm.State = AssistantState.Listening;
        Assert.True(vm.IsToastVisible);
        Assert.Equal("Слушает", vm.ToastTitle);
        vm.State = AssistantState.Thinking;
        vm.State = AssistantState.Speaking;
        Assert.True(vm.IsToastVisible);
        vm.State = AssistantState.Idle;
        Assert.False(vm.IsToastVisible);

        vm.State = AssistantState.Listening;
        vm.IsWindowVisible = true; // opening the window removes the toast
        Assert.False(vm.IsToastVisible);
    }

    [AvaloniaFact]
    public void Brain_loading_replaces_status_text()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        vm.BeginBrainLoading();
        Assert.Equal("Загрузка Мозгов", vm.StateText);
        Assert.Equal(LampState.Loading, vm.LampState);
        vm.EndBrainLoading();
        Assert.False(vm.Loading.IsActive);
    }

    [AvaloniaFact]
    public void Pill_buttons_switch_tab_and_request_window()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        var shown = 0;
        vm.ShowWindowRequested += () => shown++;
        vm.OpenTabCommand.Execute(MainTab.Settings);
        Assert.True(vm.IsSettingsTab);
        Assert.Equal(1, shown);
    }

    [AvaloniaFact]
    public void Recent_lines_keep_last_five()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        for (var i = 0; i < 8; i++) vm.AddLine(new ChatLine(i % 2 == 0 ? "user" : "assistant", $"m{i}", DateTimeOffset.Now));
        Assert.Equal(5, vm.RecentLines.Count);
        Assert.Equal("m3", vm.RecentLines[0].Text);
        Assert.Equal("АРТЁМ", vm.RecentLines[0].Who);
    }

    [AvaloniaFact]
    public void Module_rows_use_spec_words()
    {
        var vm = Fixtures.MainVm(out _, out _, out _);
        Assert.Equal(["Голос", "Личность", "Мозги", "Память"], vm.Modules.Select(m => m.DisplayName));
        Assert.Equal("спят", vm.Modules.Single(m => m.Name == "brain").StateText);
        Assert.Equal("спит", vm.Modules.Single(m => m.Name == "voice").StateText);
        Assert.Contains("лимит 200 МБ", vm.HostMemory);
    }
}
