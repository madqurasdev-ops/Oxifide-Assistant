using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace VoiceAssistant.Core.Mcp;

/// <summary>
/// Minimal MCP client over stdio (newline-delimited JSON-RPC 2.0): initialize, tools/list, tools/call,
/// notifications, cancellation, ping. Owns the server process.
/// </summary>
public sealed class McpClient : IAsyncDisposable
{
    public const string ProtocolVersion = "2025-06-18";

    private readonly Process _process;
    private readonly ConcurrentDictionary<long, TaskCompletionSource<JsonElement>> _pending = new();
    private readonly SemaphoreSlim _writeLock = new(1, 1);
    private readonly CancellationTokenSource _cts = new();
    private long _nextId;
    private Task? _readLoop;
    private Task? _stderrLoop;

    public string Name { get; }
    /// <summary>Captured at start: stays readable after the process exited/was disposed.</summary>
    public int ProcessId { get; }
    public bool IsRunning => !_process.HasExited;
    public McpServerInfo? ServerInfo { get; private set; }

    public event Action<McpNotification>? NotificationReceived;
    public event Action<string>? StderrLine;
    /// <summary>Raised once when the server process exits (exit code).</summary>
    public event Action<int>? Exited;

    private McpClient(string name, Process process)
    {
        Name = name;
        _process = process;
        ProcessId = process.Id;
    }

    public static async Task<McpClient> StartAsync(string name, ProcessStartInfo psi, TimeSpan initTimeout,
        CancellationToken ct = default)
    {
        psi.RedirectStandardInput = true;
        psi.RedirectStandardOutput = true;
        psi.RedirectStandardError = true;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.StandardInputEncoding = new UTF8Encoding(false);
        psi.StandardOutputEncoding = new UTF8Encoding(false);
        psi.StandardErrorEncoding = new UTF8Encoding(false);
        psi.Environment["PYTHONUNBUFFERED"] = "1";
        psi.Environment["PYTHONIOENCODING"] = "utf-8";

        var process = new Process { StartInfo = psi, EnableRaisingEvents = true };
        if (!process.Start()) throw new McpException($"Failed to start module '{name}' ({psi.FileName})");
        // Windows: tie the module (and the python.exe a venv launcher spawns) to the host's lifetime.
        Platform.ChildProcessJob.TryAdd(process);

        var client = new McpClient(name, process);
        process.Exited += (_, _) => client.OnExited();
        client._readLoop = Task.Run(client.ReadLoopAsync);
        client._stderrLoop = Task.Run(client.StderrLoopAsync);
        try
        {
            await client.InitializeAsync(initTimeout, ct).ConfigureAwait(false);
        }
        catch
        {
            await client.DisposeAsync().ConfigureAwait(false);
            throw;
        }
        return client;
    }

    private async Task InitializeAsync(TimeSpan timeout, CancellationToken ct)
    {
        var result = await RequestAsync("initialize", new
        {
            protocolVersion = ProtocolVersion,
            capabilities = new { },
            clientInfo = new { name = "voice-assistant-host", version = "0.1.0" },
        }, timeout, ct).ConfigureAwait(false);

        var info = result.GetProperty("serverInfo");
        ServerInfo = new McpServerInfo(
            info.GetProperty("name").GetString() ?? Name,
            info.TryGetProperty("version", out var v) ? v.GetString() : null,
            result.GetProperty("protocolVersion").GetString() ?? ProtocolVersion);
        await NotifyAsync("notifications/initialized", null).ConfigureAwait(false);
    }

    /// <summary>MCP ping (liveness of the server's event loop, not just of the process).</summary>
    public Task PingAsync(TimeSpan timeout, CancellationToken ct = default) =>
        RequestAsync("ping", null, timeout, ct);

    public async Task<IReadOnlyList<McpTool>> ListToolsAsync(CancellationToken ct = default)
    {
        var result = await RequestAsync("tools/list", new { }, TimeSpan.FromSeconds(15), ct).ConfigureAwait(false);
        return result.GetProperty("tools").EnumerateArray()
            .Select(t => new McpTool(
                t.GetProperty("name").GetString()!,
                t.TryGetProperty("description", out var d) ? d.GetString() : null,
                t.TryGetProperty("inputSchema", out var s) ? s.Clone() : default))
            .ToList();
    }

    /// <param name="timeout">null = no timeout (e.g. voice listen waiting for the wake word).</param>
    public async Task<McpToolResult> CallToolAsync(string tool, object? arguments, TimeSpan? timeout,
        CancellationToken ct = default)
    {
        var result = await RequestAsync("tools/call", new
        {
            name = tool,
            // Arguments use the contract's snake_case names (records like ChatMessage are converted).
            arguments = JsonSerializer.SerializeToElement(arguments ?? new { }, McpJson.Options),
        }, timeout, ct)
            .ConfigureAwait(false);
        var isError = result.TryGetProperty("isError", out var e) && e.ValueKind == JsonValueKind.True;
        JsonElement? structured = result.TryGetProperty("structuredContent", out var sc) && sc.ValueKind == JsonValueKind.Object
            ? sc.Clone()
            : null;
        var text = new StringBuilder();
        if (result.TryGetProperty("content", out var content) && content.ValueKind == JsonValueKind.Array)
            foreach (var block in content.EnumerateArray())
                if (block.TryGetProperty("type", out var type) && type.GetString() == "text")
                    text.Append(block.GetProperty("text").GetString());
        return new McpToolResult { IsError = isError, Structured = structured, Text = text.ToString() };
    }

    public async Task<JsonElement> RequestAsync(string method, object? parameters, TimeSpan? timeout,
        CancellationToken ct = default)
    {
        var id = Interlocked.Increment(ref _nextId);
        var tcs = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        _pending[id] = tcs;
        using var linked = CancellationTokenSource.CreateLinkedTokenSource(ct, _cts.Token);
        if (timeout is { } t) linked.CancelAfter(t);
        try
        {
            await WriteAsync(parameters is null
                ? new { jsonrpc = "2.0", id, method }
                : (object)new { jsonrpc = "2.0", id, method, @params = parameters }).ConfigureAwait(false);
            using (linked.Token.Register(() => tcs.TrySetCanceled(linked.Token)))
                return await tcs.Task.ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (!_cts.IsCancellationRequested && IsRunning)
        {
            _ = NotifyAsync("notifications/cancelled", new { requestId = id, reason = "cancelled by host" });
            if (!ct.IsCancellationRequested) throw new TimeoutException($"{Name}: '{method}' timed out");
            throw;
        }
        finally
        {
            _pending.TryRemove(id, out _);
        }
    }

    public Task NotifyAsync(string method, object? parameters) =>
        WriteAsync(parameters is null ? new { jsonrpc = "2.0", method } : new { jsonrpc = "2.0", method, @params = parameters });

    private async Task WriteAsync(object message)
    {
        var line = JsonSerializer.Serialize(message);
        await _writeLock.WaitAsync().ConfigureAwait(false);
        try
        {
            if (_process.HasExited) throw new McpException($"Module '{Name}' is not running");
            await _process.StandardInput.WriteLineAsync(line).ConfigureAwait(false);
            await _process.StandardInput.FlushAsync().ConfigureAwait(false);
        }
        catch (IOException ex)
        {
            throw new McpException($"Module '{Name}' pipe closed", ex);
        }
        finally
        {
            _writeLock.Release();
        }
    }

    private async Task ReadLoopAsync()
    {
        var reader = _process.StandardOutput;
        while (!_cts.IsCancellationRequested)
        {
            string? line;
            try { line = await reader.ReadLineAsync(_cts.Token).ConfigureAwait(false); }
            catch (Exception) { break; }
            if (line is null) break;
            if (string.IsNullOrWhiteSpace(line)) continue;
            try { Dispatch(JsonDocument.Parse(line).RootElement.Clone()); }
            catch (JsonException) { StderrLine?.Invoke($"[non-JSON stdout] {line}"); }
        }
        FailAll(new McpException($"Module '{Name}' closed its output"));
    }

    private void Dispatch(JsonElement msg)
    {
        var hasId = msg.TryGetProperty("id", out var idEl) && idEl.ValueKind != JsonValueKind.Null;
        if (msg.TryGetProperty("method", out var methodEl))
        {
            var method = methodEl.GetString() ?? "";
            JsonElement? prms = msg.TryGetProperty("params", out var p) ? p : null;
            if (hasId) _ = AnswerServerRequestAsync(idEl.Clone(), method);
            else NotificationReceived?.Invoke(new McpNotification(method, prms));
            return;
        }
        if (!hasId || !idEl.TryGetInt64(out var id) || !_pending.TryGetValue(id, out var tcs)) return;
        if (msg.TryGetProperty("error", out var err))
            tcs.TrySetException(new McpRpcException(
                err.TryGetProperty("code", out var c) ? c.GetInt32() : -1,
                err.TryGetProperty("message", out var m) ? m.GetString() ?? "" : ""));
        else
            tcs.TrySetResult(msg.TryGetProperty("result", out var r) ? r : default);
    }

    /// <summary>Server-initiated requests. v1 supports ping only.
    /// TODO(Стыковщик): sampling/createMessage -> Brain.chat if a module ever needs LLM access directly.</summary>
    private Task AnswerServerRequestAsync(JsonElement id, string method)
    {
        var idNode = JsonNode.Parse(id.GetRawText());
        object response = method == "ping"
            ? new { jsonrpc = "2.0", id = idNode, result = new { } }
            : new { jsonrpc = "2.0", id = idNode, error = new { code = -32601, message = $"Method not supported by host: {method}" } };
        return WriteAsync(response);
    }

    private async Task StderrLoopAsync()
    {
        var reader = _process.StandardError;
        while (!_cts.IsCancellationRequested)
        {
            string? line;
            try { line = await reader.ReadLineAsync(_cts.Token).ConfigureAwait(false); }
            catch (Exception) { break; }
            if (line is null) break;
            StderrLine?.Invoke(line);
        }
    }

    private int _exitedRaised;

    private void OnExited()
    {
        if (Interlocked.Exchange(ref _exitedRaised, 1) == 1) return;
        FailAll(new McpException($"Module '{Name}' exited"));
        int code;
        try { code = _process.ExitCode; } catch { code = -1; }
        Exited?.Invoke(code);
    }

    private void FailAll(Exception ex)
    {
        foreach (var (_, tcs) in _pending) tcs.TrySetException(ex);
    }

    /// <summary>Graceful MCP stdio shutdown: close stdin, wait, then kill the process tree.</summary>
    public async Task StopAsync(TimeSpan grace)
    {
        try
        {
            if (!_process.HasExited)
            {
                _process.StandardInput.Close();
                using var waitCts = new CancellationTokenSource(grace);
                try { await _process.WaitForExitAsync(waitCts.Token).ConfigureAwait(false); }
                catch (OperationCanceledException) { _process.Kill(entireProcessTree: true); }
            }
        }
        catch (InvalidOperationException) { /* already gone */ }
        finally
        {
            _cts.Cancel();
        }
    }

    /// <summary>Hard kill of the whole process tree (last resort on host exit).</summary>
    public void Kill()
    {
        try { if (!_process.HasExited) _process.Kill(entireProcessTree: true); }
        catch (Exception) { /* already gone */ }
    }

    public long? WorkingSetBytes
    {
        get
        {
            try { _process.Refresh(); return _process.HasExited ? null : _process.WorkingSet64; }
            catch { return null; }
        }
    }

    public async ValueTask DisposeAsync()
    {
        await StopAsync(TimeSpan.FromSeconds(2)).ConfigureAwait(false);
        _process.Dispose();
        _cts.Dispose();
    }
}
