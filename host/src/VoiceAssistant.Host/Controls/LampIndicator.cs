using Avalonia;
using Avalonia.Animation;
using Avalonia.Animation.Easings;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Styling;

namespace VoiceAssistant.Host.Controls;

public enum LampState { Idle, Listen, Think, Speak, Loading, Error, Muted }

/// <summary>
/// Round "face" of the assistant: rim, glass, dot. Pulses only while it is actually on screen:
/// the animation is cancelled when the hosting window is hidden or the control leaves the tree.
/// </summary>
public sealed class LampIndicator : Control
{
    public static readonly StyledProperty<LampState> StateProperty =
        AvaloniaProperty.Register<LampIndicator, LampState>(nameof(State));

    public static readonly StyledProperty<double> GlowProperty =
        AvaloniaProperty.Register<LampIndicator, double>(nameof(Glow), 1.0);

    private TopLevel? _top;
    private CancellationTokenSource? _pulse;
    private LampState? _pulsing;

    static LampIndicator()
    {
        AffectsRender<LampIndicator>(StateProperty, GlowProperty);
    }

    public LampState State
    {
        get => GetValue(StateProperty);
        set => SetValue(StateProperty, value);
    }

    /// <summary>Brightness factor animated by the pulse (≈0.85…1.25).</summary>
    public double Glow
    {
        get => GetValue(GlowProperty);
        set => SetValue(GlowProperty, value);
    }

    /// <summary>True while a pulse animation is running (used by tests / idle checks).</summary>
    public bool IsPulsing => _pulse != null;

    public static Color ColorOf(LampState s) => s switch
    {
        LampState.Listen => Color.Parse("#7A9E62"),
        LampState.Think => Color.Parse("#C4923A"),
        LampState.Speak => Color.Parse("#D4A85A"),
        LampState.Error or LampState.Muted => Color.Parse("#B85A42"),
        _ => Color.Parse("#8A7A55"),
    };

    /// <summary>
    /// Pulse = opacity of the whole lamp only (no scale, no glow redraw): the lamp is not re-rendered per frame, the
    /// compositor just blends it. Idle, Muted, Error and Loading are static: nothing animates while nothing happens.
    /// </summary>
    private static (double From, double To, int PeriodMs)? PulseOf(LampState s) => s switch
    {
        LampState.Listen => (1.0, 0.6, 1400),
        LampState.Think => (1.0, 0.65, 2200),
        LampState.Speak => (1.0, 0.6, 900),
        _ => null,
    };

    protected override Size MeasureOverride(Size availableSize) => new(48, 48);

    protected override void OnAttachedToVisualTree(VisualTreeAttachmentEventArgs e)
    {
        base.OnAttachedToVisualTree(e);
        _top = TopLevel.GetTopLevel(this);
        if (_top != null) _top.PropertyChanged += OnTopLevelPropertyChanged;
        UpdatePulse();
    }

    protected override void OnDetachedFromVisualTree(VisualTreeAttachmentEventArgs e)
    {
        if (_top != null) _top.PropertyChanged -= OnTopLevelPropertyChanged;
        _top = null;
        StopPulse();
        base.OnDetachedFromVisualTree(e);
    }

    protected override void OnPropertyChanged(AvaloniaPropertyChangedEventArgs change)
    {
        base.OnPropertyChanged(change);
        if (change.Property == StateProperty || change.Property == IsVisibleProperty) UpdatePulse();
    }

    private void OnTopLevelPropertyChanged(object? sender, AvaloniaPropertyChangedEventArgs e)
    {
        if (e.Property == IsVisibleProperty) UpdatePulse();
    }

    private void UpdatePulse()
    {
        var onScreen = _top is { IsVisible: true } && IsVisible;
        var pulse = onScreen ? PulseOf(State) : null;
        if (pulse is null)
        {
            StopPulse();
            Opacity = 1.0;
            return;
        }
        if (_pulse != null && _pulsing == State) return;
        StopPulse();
        _pulsing = State;
        _pulse = new CancellationTokenSource();
        var (from, to, period) = pulse.Value;
        var animation = new Animation
        {
            Duration = TimeSpan.FromMilliseconds(period / 2.0),
            IterationCount = IterationCount.Infinite,
            PlaybackDirection = PlaybackDirection.Alternate,
            Easing = new SineEaseInOut(),
            Children =
            {
                new KeyFrame { Cue = new Cue(0), Setters = { new Setter(OpacityProperty, from) } },
                new KeyFrame { Cue = new Cue(1), Setters = { new Setter(OpacityProperty, to) } },
            },
        };
        _ = animation.RunAsync(this, _pulse.Token);
    }

    private void StopPulse()
    {
        _pulse?.Cancel();
        _pulse = null;
        _pulsing = null;
    }

    public override void Render(DrawingContext context)
    {
        var size = Math.Min(Bounds.Width, Bounds.Height);
        if (size <= 0) return;
        var c = new Point(Bounds.Width / 2, Bounds.Height / 2);
        var r = size / 2;
        var color = ColorOf(State);
        var glow = Math.Clamp(Glow, 0.5, 1.3);

        // Rim.
        context.DrawEllipse(new SolidColorBrush(Color.Parse("#0E0C0A")),
            new Pen(new SolidColorBrush(color, 0.55), 1.2), c, r - 0.6, r - 0.6);
        // Glass with one calm highlight.
        var glass = new RadialGradientBrush
        {
            GradientOrigin = new RelativePoint(0.35, 0.3, RelativeUnit.Relative),
            Center = new RelativePoint(0.5, 0.5, RelativeUnit.Relative),
            RadiusX = new RelativeScalar(0.5, RelativeUnit.Relative),
            RadiusY = new RelativeScalar(0.5, RelativeUnit.Relative),
            GradientStops =
            {
                new GradientStop(Color.Parse("#2E2922"), 0),
                new GradientStop(Color.Parse("#14120E"), 1),
            },
        };
        context.DrawEllipse(glass, new Pen(new SolidColorBrush(Color.Parse("#3F372C")), 1), c, r * 0.78, r * 0.78);
        // Inner glow (kept inside the glass, no outer halo).
        var halo = new RadialGradientBrush
        {
            GradientStops =
            {
                new GradientStop(Color.FromArgb((byte)(110 * Math.Min(glow, 1.2) / 1.2), color.R, color.G, color.B), 0),
                new GradientStop(Color.FromArgb(0, color.R, color.G, color.B), 1),
            },
        };
        context.DrawEllipse(halo, null, c, r * 0.5, r * 0.5);
        // Dot.
        var dot = Lighten(color, glow);
        context.DrawEllipse(new SolidColorBrush(dot), null, c, r * 0.16, r * 0.16);
        context.DrawEllipse(new SolidColorBrush(Color.FromArgb(200, 255, 244, 220)), null, c, r * 0.07, r * 0.07);
    }

    private static Color Lighten(Color c, double k)
    {
        static byte Ch(double v) => (byte)Math.Clamp(v, 0, 255);
        return Color.FromRgb(Ch(c.R * k), Ch(c.G * k), Ch(c.B * k));
    }
}
