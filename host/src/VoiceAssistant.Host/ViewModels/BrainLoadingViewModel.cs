using System.Globalization;
using CommunityToolkit.Mvvm.ComponentModel;

namespace VoiceAssistant.Host.ViewModels;

/// <summary>
/// Cold start of «Мозги»: linear bar towards the ~5 s target. Ready early → bar finishes and closes;
/// late → bar stays full with «ещё немного…» (no endless indeterminate animation).
/// Time is pushed in via <see cref="Tick"/>, so the logic is testable without a dispatcher.
/// </summary>
public sealed partial class BrainLoadingViewModel : ObservableObject
{
    public static readonly TimeSpan Target = TimeSpan.FromSeconds(5);

    [ObservableProperty] private bool _isActive;
    [ObservableProperty] private double _progress;
    [ObservableProperty] private string _caption = "";
    [ObservableProperty] private string _message = "Загрузка. Цель — около 5 секунд.";

    public void Start()
    {
        Progress = 0;
        IsActive = true;
        Tick(TimeSpan.Zero);
    }

    public void Tick(TimeSpan elapsed)
    {
        if (!IsActive) return;
        var s = elapsed.TotalSeconds;
        Progress = Math.Min(1.0, s / Target.TotalSeconds);
        if (elapsed >= Target)
        {
            Message = "Ещё немного…";
            Caption = string.Create(CultureInfo.GetCultureInfo("ru-RU"), $"{s:0.0} с · дольше цели");
        }
        else
        {
            Message = "Загрузка. Цель — около 5 секунд.";
            Caption = string.Create(CultureInfo.GetCultureInfo("ru-RU"), $"{s:0.0} с из ~5");
        }
    }

    /// <summary>Module is up: fill the bar; the owner hides the panel ~150 ms later.</summary>
    public void Complete() => Progress = 1.0;

    public void Stop() => IsActive = false;
}
