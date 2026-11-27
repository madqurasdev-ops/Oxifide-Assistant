namespace VoiceAssistant.Core.Skills;

public sealed record LocalTimer(string Id, TimeSpan Duration, DateTimeOffset DueAt, string? Label, string FireText);

/// <summary>
/// Timers set by the Brain's local "timer" skill. They live in the host because modules are
/// idle-killed: the Brain only parses the request and returns a timer.start action.
/// </summary>
public sealed class LocalTimers : IDisposable
{
    public static readonly TimeSpan MaxDuration = TimeSpan.FromHours(24);

    private readonly object _lock = new();
    private readonly Dictionary<string, (LocalTimer Timer, CancellationTokenSource Cts)> _active = new();
    private readonly TimeProvider _time;

    /// <summary>Raised on a thread-pool thread when a timer fires.</summary>
    public event Action<LocalTimer>? Fired;

    public LocalTimers(TimeProvider? time = null) => _time = time ?? TimeProvider.System;

    public IReadOnlyList<LocalTimer> Active
    {
        get { lock (_lock) return _active.Values.Select(v => v.Timer).OrderBy(t => t.DueAt).ToList(); }
    }

    public LocalTimer Start(TimeSpan duration, string fireText, string? label = null, string? id = null)
    {
        if (duration <= TimeSpan.Zero || duration > MaxDuration)
            throw new ArgumentOutOfRangeException(nameof(duration));
        var timer = new LocalTimer(id ?? Guid.NewGuid().ToString("N")[..12], duration,
            _time.GetUtcNow() + duration, label, fireText);
        var cts = new CancellationTokenSource();
        lock (_lock)
        {
            if (_active.Remove(timer.Id, out var old)) old.Cts.Cancel();
            _active[timer.Id] = (timer, cts);
        }
        _ = RunAsync(timer, cts);
        return timer;
    }

    private async Task RunAsync(LocalTimer timer, CancellationTokenSource cts)
    {
        try
        {
            await Task.Delay(timer.Duration, _time, cts.Token).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            return;
        }
        lock (_lock)
        {
            if (!_active.TryGetValue(timer.Id, out var cur) || cur.Cts != cts) return;
            _active.Remove(timer.Id);
        }
        cts.Dispose();
        Fired?.Invoke(timer);
    }

    /// <summary>Cancel all timers; returns how many were running.</summary>
    public int CancelAll()
    {
        List<CancellationTokenSource> list;
        lock (_lock)
        {
            list = _active.Values.Select(v => v.Cts).ToList();
            _active.Clear();
        }
        foreach (var c in list) c.Cancel();
        return list.Count;
    }

    public void Dispose() => CancelAll();
}
