using System.Collections.Concurrent;
using System.Diagnostics;
using VoiceAssistant.Core.Mcp;

namespace VoiceAssistant.Core.Modules;

public enum ModuleState { Stopped, Starting, Running, Stopping, Crashed }

public sealed record ModuleStatus(string Name, string DisplayName, ModuleState State, int? ProcessId,
    long? WorkingSetBytes, DateTimeOffset? LastUsed, string? LastError, int ActiveCalls);

/// <summary>Module executable (venv python) is missing: the module was never installed.</summary>
public sealed class ModuleNotInstalledException(string message) : McpException(message);

/// <summary>
/// Supervisor (ARCHITECTURE §5.2): starts module processes lazily on the first call, keeps one MCP client per module,
/// stops idle modules (idleTimeoutSeconds; never while a call is running or KeepAlive is set), pings running modules
/// (3 failed pings → kill), restarts crashed modules that must stay up (Autostart/KeepAlive) with backoff 1, 2, 4 … 30 s
/// and at most MaxRestarts per RestartWindowSeconds; others restart lazily on the next call.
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
        public int HealthFailures;
        public int RestartScheduled;
        public readonly Queue<long> Restarts = new();
    }

    private readonly ModuleRegistry _registry;
    private volatile IReadOnlyDictionary<string, string> _extraEnv;
    private readonly ConcurrentDictionary<string, Slot> _slots = new();
    private readonly Timer _idleTimer;
    private readonly Timer? _healthTimer;
    private int _healthRunning;
    private volatile bool _disposed;

    public event Action<ModuleStatus>? StatusChanged;
    /// <summary>(module, notification) — e.g. voice/wake events.</summary>
    public event Action<string, McpNotification>? Notification;
    /// <summary>(module, line): supervisor messages and the module's stderr.</summary>
    public event Action<string, string>? Log;

    public ModuleManager(ModuleRegistry registry, IReadOnlyDictionary<string, string>? extraEnv = null)
    {
        _registry = registry;
        _extraEnv = extraEnv ?? new Dictionary<string, string>();
        foreach (var def in registry.Modules) _slots[def.Name] = new Slot(def);
        var period = TimeSpan.FromSeconds(Math.Max(1, registry.IdleCheckIntervalSeconds));
        _idleTimer = new Timer(_ => _ = ReapIdleAsync(), null, period, period);
        if (registry.HealthCheckIntervalSeconds > 0)
        {
            var hp = TimeSpan.FromSeconds(registry.HealthCheckIntervalSeconds);
            _healthTimer = new Timer(_ => _ = CheckHealthAsync(), null, hp, hp);
        }
    }

    public IEnumerable<string> ModuleNames => _slots.Keys;

    public IReadOnlyList<ModuleStatus> GetStatuses() => _registry.Modules.Select(m => Snapshot(_slots[m.Name])).ToList();

    public bool IsRegistered(string module) => _slots.ContainsKey(module);

    /// <summary>KeepAlive = never idle-stop and restart after a crash (Voice while the wake-word loop runs).</summary>
    public void SetKeepAlive(string module, bool keepAlive) => GetSlot(module).Def.KeepAlive = keepAlive;

    /// <summary>Executable of the module exists (venv created by the installer)?</summary>
    public bool IsInstalled(string module)
    {
        var def = GetSlot(module).Def;
        var (command, _) = ResolveCommand(def);
        return !IsPath(command) || File.Exists(command);
    }

    /// <summary>Which module reads an environment variable (for restarting after .env changes); null = every module.</summary>
    public static string? ModuleForEnvKey(string key) => key switch
    {
        _ when key.EndsWith("_API_KEY", StringComparison.Ordinal) || key.StartsWith("BRAIN_", StringComparison.Ordinal)
               || key.StartsWith("OLLAMA_", StringComparison.Ordinal) => "brain",
        _ when key.StartsWith("VA_WAKE_", StringComparison.Ordinal) => "voice-wake",
        _ when key.StartsWith("VA_TTS_", StringComparison.Ordinal) || key.StartsWith("VA_VOICE_", StringComparison.Ordinal)
               || key.StartsWith("VOICE_", StringComparison.Ordinal) || key.StartsWith("VA_STT_", StringComparison.Ordinal)
               || key.StartsWith("VA_VOSK_", StringComparison.Ordinal) || key.StartsWith("VA_XTTS_", StringComparison.Ordinal)
               || key == "VA_MODELS_DIR" => "voice",
        _ when key.StartsWith("PERSONALITY_", StringComparison.Ordinal) => "personality",
        _ when key.StartsWith("MEMORY_", StringComparison.Ordinal) => "memory",
        _ when key.StartsWith("VA_MUSIC_", StringComparison.Ordinal) => "music",
        _ => null,
    };

    /// <summary>
    /// New .env values (e.g. the owner pasted an API key): modules that read a changed variable are stopped and start
    /// again with the new environment on their next call (KeepAlive ones — Voice in the wake loop — right away).
    /// Returns the restarted modules. Values are never logged, only key names.
    /// </summary>
    public async Task<IReadOnlyList<string>> UpdateEnvironmentAsync(IReadOnlyDictionary<string, string> env)
    {
        var old = _extraEnv;
        var changed = old.Keys.Union(env.Keys)
            .Where(k => !old.TryGetValue(k, out var a) | !env.TryGetValue(k, out var b) || a != b).ToList();
        _extraEnv = env;
        return await RestartForChangedKeysAsync(changed).ConfigureAwait(false);
    }

    /// <summary>
    /// The host changed variables in the (shared, mutable) env dictionary itself: restart the running modules that read
    /// them (<see cref="ModuleForEnvKey"/>). Returns the restarted modules. Only key names are logged.
    /// </summary>
    public async Task<IReadOnlyList<string>> RestartForChangedKeysAsync(IReadOnlyCollection<string> changed)
    {
        if (changed.Count == 0) return [];
        var targets = changed.Select(ModuleForEnvKey).Any(m => m is null)
            ? _slots.Keys.ToHashSet()
            : changed.Select(k => ModuleForEnvKey(k)!).Where(_slots.ContainsKey).ToHashSet();
        Log?.Invoke("host", $".env changed ({string.Join(", ", changed)}) → restart: {string.Join(", ", targets)}");
        var restarted = new List<string>();
        foreach (var m in targets)
        {
            var slot = _slots[m];
            if (slot.Client is not { IsRunning: true }) continue;
            await StopAsync(m, ".env changed").ConfigureAwait(false);
            restarted.Add(m);
            if (MustStayUp(slot.Def))
            {
                try { await GetClientAsync(m).ConfigureAwait(false); }
                catch (Exception ex) { Log?.Invoke(m, $"restart after .env change failed: {ex.Message}"); }
            }
        }
        return restarted;
    }

    public async Task StartAutostartAsync(CancellationToken ct = default)
    {
        foreach (var def in _registry.Modules.Where(m => m.Autostart))
        {
            try { await GetClientAsync(def.Name, ct).ConfigureAwait(false); }
            catch (Exception ex) { Log?.Invoke(def.Name, $"autostart failed: {ex.Message}"); }
        }
    }

    /// <summary>Call a tool, starting the module if needed. The module is never idle-stopped during a call.</summary>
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
            ObjectDisposedException.ThrowIf(_disposed, this);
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
        if (slot.Client is { } dead) // crashed earlier: release its pipes/handles
        {
            slot.StopRequested = true;
            await dead.DisposeAsync().ConfigureAwait(false);
            slot.Client = null;
        }
        slot.State = ModuleState.Starting;
        slot.StopRequested = false;
        slot.HealthFailures = 0;
        Publish(slot);
        try
        {
            var psi = BuildStartInfo(def);
            if (IsPath(psi.FileName) && !File.Exists(psi.FileName))
                throw new ModuleNotInstalledException(
                    $"Модуль «{def.DisplayName ?? def.Name}» не установлен: нет {psi.FileName}. " +
                    "Запустите установку: scripts\\setup.ps1 (Windows) или scripts/setup_dev.sh (Linux/macOS).");
            var client = await McpClient.StartAsync(def.Name, psi,
                TimeSpan.FromSeconds(def.StartupTimeoutSeconds), ct).ConfigureAwait(false);
            client.NotificationReceived += n => Notification?.Invoke(def.Name, n);
            client.StderrLine += line => Log?.Invoke(def.Name, line);
            client.Exited += code => OnExited(slot, client, code);
            slot.Client = client;
            slot.State = ModuleState.Running;
            slot.LastError = null;
            Touch(slot);
            Log?.Invoke(def.Name, $"started pid={client.ProcessId} ({client.ServerInfo?.Name}, MCP {client.ServerInfo?.ProtocolVersion})");
            if (!client.IsRunning) OnExited(slot, client, -1); // died right after initialize
            return client;
        }
        catch (ModuleNotInstalledException ex)
        {
            slot.State = ModuleState.Crashed;
            slot.LastError = ex.Message;
            Log?.Invoke(def.Name, ex.Message);
            throw;
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            slot.State = ModuleState.Stopped;
            throw;
        }
        catch (Exception ex)
        {
            slot.State = ModuleState.Crashed;
            slot.LastError = ex.Message;
            Log?.Invoke(def.Name, $"start failed: {ex.Message}");
            throw new McpException($"Модуль «{def.DisplayName ?? def.Name}» не запустился: {ex.Message}", ex);
        }
        finally
        {
            Publish(slot);
        }
    }

    private static bool IsPath(string command) => command.Contains('/') || command.Contains('\\');

    private (string Command, string WorkDir) ResolveCommand(ModuleDefinition def)
    {
        var workDir = Path.GetFullPath(Path.Combine(_registry.BaseDirectory, def.WorkingDirectory));
        var command = OperatingSystem.IsWindows() && def.CommandWindows is { } w ? w : def.Command;
        // Relative command paths (e.g. .venv/bin/python) are resolved against the module directory.
        if (IsPath(command)) command = Path.GetFullPath(Path.Combine(workDir, command));
        return (command, workDir);
    }

    private ProcessStartInfo BuildStartInfo(ModuleDefinition def)
    {
        var (command, workDir) = ResolveCommand(def);
        var psi = new ProcessStartInfo(command) { WorkingDirectory = workDir };
        foreach (var a in def.Args) psi.ArgumentList.Add(a);
        foreach (var (k, v) in _extraEnv) psi.Environment[k] = v;
        foreach (var (k, v) in def.Env) psi.Environment[k] = v;
        return psi;
    }

    private bool MustStayUp(ModuleDefinition def) => def.RestartOnCrash && (def.Autostart || def.KeepAlive);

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
        slot.LastError = $"процесс завершился с кодом {code}";
        Log?.Invoke(slot.Def.Name, $"crashed: exit code {code}");
        Publish(slot);
        if (MustStayUp(slot.Def)) ScheduleRestart(slot); // others restart lazily on the next call
    }

    /// <summary>Backoff 1, 2, 4 … RestartBackoffMaxSeconds; give up after MaxRestarts within RestartWindowSeconds.</summary>
    private void ScheduleRestart(Slot slot)
    {
        if (_disposed || Interlocked.Exchange(ref slot.RestartScheduled, 1) == 1) return;
        int attempt;
        var now = Environment.TickCount64;
        lock (slot.Restarts)
        {
            while (slot.Restarts.Count > 0 && now - slot.Restarts.Peek() > _registry.RestartWindowSeconds * 1000L)
                slot.Restarts.Dequeue();
            if (slot.Restarts.Count >= _registry.MaxRestarts)
            {
                Interlocked.Exchange(ref slot.RestartScheduled, 0);
                slot.LastError = $"падает слишком часто ({slot.Restarts.Count} перезапуска за {_registry.RestartWindowSeconds / 60} мин), " +
                                 "автоперезапуск выключен до следующего ручного запуска";
                Log?.Invoke(slot.Def.Name, "crash loop: " + slot.LastError);
                Publish(slot);
                return;
            }
            slot.Restarts.Enqueue(now);
            attempt = slot.Restarts.Count;
        }
        var delay = TimeSpan.FromSeconds(Math.Min(_registry.RestartBackoffMaxSeconds, Math.Pow(2, attempt - 1)));
        Log?.Invoke(slot.Def.Name, $"restart #{attempt} in {delay.TotalSeconds:0}s");
        _ = Task.Run(async () =>
        {
            await Task.Delay(delay).ConfigureAwait(false);
            Interlocked.Exchange(ref slot.RestartScheduled, 0);
            if (_disposed || slot.Client is { IsRunning: true } || !MustStayUp(slot.Def)) return;
            try { await GetClientAsync(slot.Def.Name).ConfigureAwait(false); }
            catch (ModuleNotInstalledException) { /* restarting will not help */ }
            catch (Exception ex) when (ex is McpException or ObjectDisposedException)
            {
                if (!_disposed) ScheduleRestart(slot);
            }
        });
    }

    /// <summary>§5.2 health-check: MCP ping; HealthFailuresBeforeRestart misses in a row → kill (+ restart if needed).</summary>
    public async Task CheckHealthAsync()
    {
        if (_disposed || Interlocked.Exchange(ref _healthRunning, 1) == 1) return;
        try
        {
            await Task.WhenAll(_slots.Values.Select(CheckSlotHealthAsync)).ConfigureAwait(false);
        }
        finally
        {
            Interlocked.Exchange(ref _healthRunning, 0);
        }
    }

    private async Task CheckSlotHealthAsync(Slot slot)
    {
        if (slot.Client is not { IsRunning: true } client || slot.State != ModuleState.Running) return;
        try
        {
            await client.PingAsync(TimeSpan.FromSeconds(Math.Max(1, _registry.HealthCheckTimeoutSeconds))).ConfigureAwait(false);
            slot.HealthFailures = 0;
            return;
        }
        catch (Exception ex) when (ex is TimeoutException or McpException or OperationCanceledException)
        {
            if (!ReferenceEquals(slot.Client, client) || !client.IsRunning) return; // stopped/exited meanwhile
            slot.HealthFailures++;
            Log?.Invoke(slot.Def.Name, $"health-check failed ({slot.HealthFailures}/{_registry.HealthFailuresBeforeRestart}): {ex.Message}");
        }
        if (slot.HealthFailures < _registry.HealthFailuresBeforeRestart) return;

        await slot.Gate.WaitAsync().ConfigureAwait(false);
        try
        {
            if (!ReferenceEquals(slot.Client, client)) return;
            slot.StopRequested = true; // our kill, not a crash report from OnExited
            slot.State = ModuleState.Stopping;
            Publish(slot);
            await client.DisposeAsync().ConfigureAwait(false);
            slot.Client = null;
            slot.State = ModuleState.Crashed;
            slot.LastError = $"не отвечает ({_registry.HealthFailuresBeforeRestart} health-check подряд), процесс остановлен";
            slot.HealthFailures = 0;
            Log?.Invoke(slot.Def.Name, slot.LastError);
            Publish(slot);
        }
        finally
        {
            slot.Gate.Release();
        }
        if (MustStayUp(slot.Def)) ScheduleRestart(slot);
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
        if (_disposed) return;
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

    /// <summary>PIDs of module processes that are currently running (diagnostics, tests).</summary>
    public IReadOnlyList<int> RunningProcessIds() =>
        _slots.Values.Select(s => s.Client).OfType<McpClient>().Where(c => c.IsRunning).Select(c => c.ProcessId).ToList();

    /// <summary>Graceful shutdown (§5.2): close stdin of every module, wait briefly, then kill the process tree.</summary>
    public async ValueTask DisposeAsync()
    {
        if (_disposed) return;
        _disposed = true;
        await _idleTimer.DisposeAsync().ConfigureAwait(false);
        if (_healthTimer != null) await _healthTimer.DisposeAsync().ConfigureAwait(false);
        await Task.WhenAll(_slots.Values.Where(s => s.Client != null).Select(s => StopAsync(s.Def.Name, "shutdown")))
            .ConfigureAwait(false);
    }

    /// <summary>Synchronous shutdown for process-exit paths; anything still alive after <paramref name="timeout"/> is killed.</summary>
    public void Shutdown(TimeSpan timeout)
    {
        try
        {
            if (DisposeAsync().AsTask().Wait(timeout)) return;
        }
        catch (Exception ex)
        {
            Log?.Invoke("host", $"shutdown error: {ex.Message}");
        }
        foreach (var c in _slots.Values.Select(s => s.Client).OfType<McpClient>()) c.Kill();
    }
}
