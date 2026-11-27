using System.Collections.Concurrent;
using System.Diagnostics;
using VoiceAssistant.Core.Mcp;

namespace VoiceAssistant.Core.Modules;

public enum ModuleState { Stopped, Starting, Running, Stopping, Crashed }

public sealed record ModuleStatus(string Name, string DisplayName, ModuleState State, int? ProcessId,
    long? WorkingSetBytes, DateTimeOffset? LastUsed, string? LastError, int ActiveCalls);

/// <summary>
/// Starts module processes on demand, keeps one MCP client per module, kills idle modules and restarts crashed ones.
/// All module-to-module traffic goes through the host via <see cref="CallAsync{T}"/>.
/// </summary>
public sealed class ModuleManager : IAsyncDisposable
{
    private sealed class Slot(ModuleDefinition def)
    {
        public readonly ModuleDefinition Def = def;
        public readonly SemaphoreSlim Gate = new(1, 1);
        public McpClient? Client;
        public ModuleState State = ModuleState.Stopped;
        public long LastUsedTicks = Environment.TickCount64;
        public DateTimeOffset? LastUsed;
        public int ActiveCalls;
        public string? LastError;
        public bool StopRequested;
        public readonly Queue<long> Crashes = new();
    }

    private readonly ModuleRegistry _registry;
    private readonly IReadOnlyDictionary<string, string> _extraEnv;
    private readonly ConcurrentDictionary<string, Slot> _slots = new();
    private readonly Timer _idleTimer;
    private bool _disposed;

    public event Action<ModuleStatus>? StatusChanged;
    /// <summary>(module, notification) — e.g. voice.wake_detected events.</summary>
    public event Action<string, McpNotification>? Notification;
    public event Action<string, string>? Log;

    public ModuleManager(ModuleRegistry registry, IReadOnlyDictionary<string, string>? extraEnv = null)
    {
        _registry = registry;
        _extraEnv = extraEnv ?? new Dictionary<string, string>();
        foreach (var def in registry.Modules) _slots[def.Name] = new Slot(def);
        var period = TimeSpan.FromSeconds(Math.Max(1, registry.IdleCheckIntervalSeconds));
        _idleTimer = new Timer(_ => _ = ReapIdleAsync(), null, period, period);
    }

    public IEnumerable<string> ModuleNames => _slots.Keys;

    public IReadOnlyList<ModuleStatus> GetStatuses() => _registry.Modules.Select(m => Snapshot(_slots[m.Name])).ToList();

    public void SetKeepAlive(string module, bool keepAlive) => GetSlot(module).Def.KeepAlive = keepAlive;

    public async Task StartAutostartAsync(CancellationToken ct = default)
    {
        foreach (var def in _registry.Modules.Where(m => m.Autostart))
        {
            try { await GetClientAsync(def.Name, ct).ConfigureAwait(false); }
            catch (Exception ex) { Log?.Invoke(def.Name, $"autostart failed: {ex.Message}"); }
        }
    }

    /// <summary>Call a tool, starting the module if needed. The module is never idle-killed during a call.</summary>
    public async Task<McpToolResult> CallAsync(string module, string tool, object? args, TimeSpan? timeout,
        CancellationToken ct = default)
    {
        var slot = GetSlot(module);
        Interlocked.Increment(ref slot.ActiveCalls);
        try
        {
            var client = await GetClientAsync(module, ct).ConfigureAwait(false);
            Touch(slot);
            return await client.CallToolAsync(tool, args, timeout, ct).ConfigureAwait(false);
        }
        finally
        {
            Interlocked.Decrement(ref slot.ActiveCalls);
            Touch(slot);
            Publish(slot);
        }
    }

    public async Task<T> CallAsync<T>(string module, string tool, object? args, TimeSpan? timeout,
        CancellationToken ct = default) =>
        (await CallAsync(module, tool, args, timeout, ct).ConfigureAwait(false)).As<T>();

    public async Task<McpClient> GetClientAsync(string module, CancellationToken ct = default)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        var slot = GetSlot(module);
        if (slot.Client is { IsRunning: true } running) return running;
        await slot.Gate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            if (slot.Client is { IsRunning: true } again) return again;
            return await StartLockedAsync(slot, ct).ConfigureAwait(false);
        }
        finally
        {
            slot.Gate.Release();
        }
    }

    private async Task<McpClient> StartLockedAsync(Slot slot, CancellationToken ct)
    {
        var def = slot.Def;
        slot.State = ModuleState.Starting;
        slot.StopRequested = false;
        Publish(slot);
        try
        {
            var client = await McpClient.StartAsync(def.Name, BuildStartInfo(def),
                TimeSpan.FromSeconds(def.StartupTimeoutSeconds), ct).ConfigureAwait(false);
            client.NotificationReceived += n => Notification?.Invoke(def.Name, n);
            client.StderrLine += line => Log?.Invoke(def.Name, line);
            client.Exited += code => OnExited(slot, client, code);
            slot.Client = client;
            slot.State = ModuleState.Running;
            slot.LastError = null;
            Touch(slot);
            Log?.Invoke(def.Name, $"started pid={client.ProcessId} ({client.ServerInfo?.Name}, MCP {client.ServerInfo?.ProtocolVersion})");
            return client;
        }
        catch (Exception ex)
        {
            slot.State = ModuleState.Crashed;
            slot.LastError = ex.Message;
            throw new McpException($"Module '{def.Name}' failed to start: {ex.Message}", ex);
        }
        finally
        {
            Publish(slot);
        }
    }

    private ProcessStartInfo BuildStartInfo(ModuleDefinition def)
    {
        var workDir = Path.GetFullPath(Path.Combine(_registry.BaseDirectory, def.WorkingDirectory));
        var command = OperatingSystem.IsWindows() && def.CommandWindows is { } w ? w : def.Command;
        // Relative command paths (e.g. .venv/bin/python) are resolved against the module directory.
        if (command.Contains('/') || command.Contains('\\'))
            command = Path.GetFullPath(Path.Combine(workDir, command));
        var psi = new ProcessStartInfo(command) { WorkingDirectory = workDir };
        foreach (var a in def.Args) psi.ArgumentList.Add(a);
        foreach (var (k, v) in _extraEnv) psi.Environment[k] = v;
        foreach (var (k, v) in def.Env) psi.Environment[k] = v;
        return psi;
    }

    private void OnExited(Slot slot, McpClient client, int code)
    {
        if (!ReferenceEquals(slot.Client, client)) return;
        if (slot.StopRequested || _disposed)
        {
            slot.State = ModuleState.Stopped;
            Publish(slot);
            return;
        }
        slot.State = ModuleState.Crashed;
        slot.LastError = $"exited with code {code}";
        Log?.Invoke(slot.Def.Name, $"crashed: exit code {code}");
        Publish(slot);

        if (!slot.Def.RestartOnCrash || !(slot.Def.Autostart || slot.Def.KeepAlive)) return; // lazy restart on next call
        var now = Environment.TickCount64;
        lock (slot.Crashes)
        {
            slot.Crashes.Enqueue(now);
            while (slot.Crashes.Count > 0 && now - slot.Crashes.Peek() > 60_000) slot.Crashes.Dequeue();
            if (slot.Crashes.Count > 3)
            {
                Log?.Invoke(slot.Def.Name, "crash loop: auto-restart disabled until next manual start");
                return;
            }
        }
        var delay = TimeSpan.FromSeconds(Math.Pow(2, slot.Crashes.Count - 1));
        _ = Task.Delay(delay).ContinueWith(_ => GetClientAsync(slot.Def.Name), TaskScheduler.Default);
    }

    public async Task StopAsync(string module, string reason = "manual")
    {
        var slot = GetSlot(module);
        await slot.Gate.WaitAsync().ConfigureAwait(false);
        try
        {
            if (slot.Client is not { } client) return;
            slot.StopRequested = true;
            slot.State = ModuleState.Stopping;
            Publish(slot);
            Log?.Invoke(module, $"stopping ({reason})");
            await client.DisposeAsync().ConfigureAwait(false);
            slot.Client = null;
            slot.State = ModuleState.Stopped;
            Publish(slot);
        }
        finally
        {
            slot.Gate.Release();
        }
    }

    private async Task ReapIdleAsync()
    {
        var now = Environment.TickCount64;
        foreach (var slot in _slots.Values)
        {
            var def = slot.Def;
            if (slot.Client is not { IsRunning: true } || def.KeepAlive || def.IdleTimeoutSeconds <= 0) continue;
            if (Volatile.Read(ref slot.ActiveCalls) > 0) continue;
            if (now - Interlocked.Read(ref slot.LastUsedTicks) < def.IdleTimeoutSeconds * 1000L) continue;
            try { await StopAsync(def.Name, $"idle > {def.IdleTimeoutSeconds}s").ConfigureAwait(false); }
            catch (Exception ex) { Log?.Invoke(def.Name, $"idle stop failed: {ex.Message}"); }
        }
    }

    private Slot GetSlot(string module) =>
        _slots.TryGetValue(module, out var s) ? s : throw new UnknownModuleException($"Unknown module '{module}'");

    private static void Touch(Slot slot)
    {
        Interlocked.Exchange(ref slot.LastUsedTicks, Environment.TickCount64);
        slot.LastUsed = DateTimeOffset.Now;
    }

    private static ModuleStatus Snapshot(Slot s) => new(
        s.Def.Name, s.Def.DisplayName ?? s.Def.Name, s.State,
        s.Client is { IsRunning: true } c ? c.ProcessId : null,
        s.Client?.WorkingSetBytes, s.LastUsed, s.LastError, Volatile.Read(ref s.ActiveCalls));

    private void Publish(Slot slot) => StatusChanged?.Invoke(Snapshot(slot));

    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        _disposed = true;
        await _idleTimer.DisposeAsync().ConfigureAwait(false);
        await Task.WhenAll(_slots.Values.Where(s => s.Client != null).Select(s => StopAsync(s.Def.Name, "shutdown")))
            .ConfigureAwait(false);
    }
}
