using System.Text.Json;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;

namespace VoiceAssistant.Host.Services;

public sealed record MemoryStats(int Fragments, DateTimeOffset? LastSummary, bool LastSummaryKnown);

/// <summary>Memory actions of the «Память» card. The UI never names MCP tools; implementations do.</summary>
public interface IMemoryActions
{
    /// <summary>null when the memory module is asleep (we do not wake a process just to draw a counter).</summary>
    Task<MemoryStats?> GetStatsAsync(CancellationToken ct = default);
    /// <summary>Returns false when the action is not wired to a module tool yet.</summary>
    Task<bool> ForgetLastAsync(CancellationToken ct = default);
    Task<bool> ClearAllAsync(CancellationToken ct = default);
}

public sealed record ProviderKeyStatus(string Provider, bool HasKey, bool IsLocal = false);

/// <summary>Brain provider status and order. Never exposes key values.</summary>
public interface IBrainStatus
{
    Task<IReadOnlyList<ProviderKeyStatus>> GetKeyStatusAsync(CancellationToken ct = default);
    /// <summary>Applies the fallback order (selected provider first) now and for the next Brain start.</summary>
    Task SetProviderOrderAsync(IReadOnlyList<string> order, CancellationToken ct = default);
}

/// <summary>Voice engine status line (e.g. why XTTS fell back to Piper).</summary>
public interface IVoiceStatus
{
    /// <summary>Human-readable TTS fallback reason, or null (no fallback / Voice asleep).</summary>
    Task<string?> GetTtsFallbackAsync(CancellationToken ct = default);
}

/// <summary>Memory module (contract memory.json): <c>stats</c> → {memories, …}.</summary>
public sealed class McpMemoryActions(ModuleManager modules) : IMemoryActions
{
    private static readonly TimeSpan Timeout = TimeSpan.FromSeconds(10);

    public async Task<MemoryStats?> GetStatsAsync(CancellationToken ct = default)
    {
        if (!modules.IsRunning(ModuleNames.Memory)) return null;
        var r = await modules.CallAsync<JsonElement>(ModuleNames.Memory, MemoryTools.Stats, new { }, Timeout, ct);
        var memories = r.TryGetProperty("memories", out var m) && m.TryGetInt32(out var n) ? n : 0;
        // TODO(стыковщик): memory.stats has no last-summary time. Proposed output field in
        // shared/contracts/memory.json → tools.stats.output.properties: "last_summary_at": {"type": ["string","null"], "format": "date-time"}.
        DateTimeOffset? last = r.TryGetProperty("last_summary_at", out var ls) && ls.ValueKind == JsonValueKind.String
                                && DateTimeOffset.TryParse(ls.GetString(), out var at) ? at : null;
        return new MemoryStats(memories, last, LastSummaryKnown: r.TryGetProperty("last_summary_at", out _));
    }

    // TODO(стыковщик): no tool in the frozen contract (int/contracts-memory-ci a17e05b). Proposed for
    // shared/contracts/memory.json → tools:
    //   "forget_last": {"description": "Забыть последний сохранённый фрагмент сессии.", "status": "planned",
    //     "input": {"type": "object", "properties": {"session_id": {"type": "string"}}},
    //     "output": {"type": "object", "properties": {"deleted": {"type": "boolean"}, "id": {"type": ["string","null"]}}, "required": ["deleted"]}}
    // Wire: modules.CallAsync(ModuleNames.Memory, "forget_last", new { session_id = "default" }, …) → deleted.
    public Task<bool> ForgetLastAsync(CancellationToken ct = default) => Task.FromResult(false);

    // TODO(стыковщик): proposed "clear":
    //   {"description": "Удалить все фрагменты и суммаризации.", "status": "planned",
    //    "input": {"type": "object", "properties": {"confirm": {"const": true}}, "required": ["confirm"]},
    //    "output": {"type": "object", "properties": {"deleted_memories": {"type": "integer"}, "deleted_summaries": {"type": "integer"}}}}
    public Task<bool> ClearAllAsync(CancellationToken ct = default) => Task.FromResult(false);
}

/// <summary>
/// Key status from brain <c>providers.status</c> when Brain is already running, otherwise from the env the host
/// passes to Brain (.env + process env), so drawing the provider card never spawns the Brain process.
/// </summary>
public sealed class BrainStatusService(ModuleManager modules, IDictionary<string, string> moduleEnv) : IBrainStatus
{
    private static readonly TimeSpan Timeout = TimeSpan.FromSeconds(10);

    public async Task<IReadOnlyList<ProviderKeyStatus>> GetKeyStatusAsync(CancellationToken ct = default)
    {
        if (modules.IsRunning(ModuleNames.Brain))
        {
            try
            {
                var r = await modules.CallAsync<JsonElement>(ModuleNames.Brain, BrainTools.ProvidersStatus, new { }, Timeout, ct);
                var parsed = ParseProviders(r);
                if (parsed.Count > 0) return parsed;
            }
            catch (Exception ex) when (ex is not OperationCanceledException) { /* fall back to env */ }
        }
        return FromEnv(moduleEnv);
    }

    public static IReadOnlyList<ProviderKeyStatus> FromEnv(IDictionary<string, string> env) =>
        HostSettings.BrainProviders.Select(p =>
        {
            var key = EnvKeys.ProviderKeys[p];
            var has = (env.TryGetValue(key, out var v) && !string.IsNullOrWhiteSpace(v))
                      || !string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable(key));
            return new ProviderKeyStatus(p, has);
        }).ToList();

    /// <summary>providers.status → {providers: [{name, has_key, local}]}.</summary>
    public static IReadOnlyList<ProviderKeyStatus> ParseProviders(JsonElement r)
    {
        var list = new List<ProviderKeyStatus>();
        if (!r.TryGetProperty("providers", out var ps) || ps.ValueKind != JsonValueKind.Array) return list;
        foreach (var item in ps.EnumerateArray())
        {
            if (!item.TryGetProperty("name", out var n) || n.GetString() is not { } name) continue;
            var has = item.TryGetProperty("has_key", out var hk) && hk.ValueKind == JsonValueKind.True;
            var local = item.TryGetProperty("local", out var lo) && lo.ValueKind == JsonValueKind.True;
            list.Add(new ProviderKeyStatus(name, has, local));
        }
        return list;
    }

    public async Task SetProviderOrderAsync(IReadOnlyList<string> order, CancellationToken ct = default)
    {
        moduleEnv[EnvKeys.BrainProviderOrder] = string.Join(",", order);
        if (modules.IsRunning(ModuleNames.Brain))
            await modules.CallAsync(ModuleNames.Brain, BrainTools.ProvidersSetOrder, new { order }, Timeout, ct);
    }
}

/// <summary>voice <c>models.status</c> → <c>tts.fallback</c> (string reason or {reason}); only asked when Voice is running.</summary>
public sealed class VoiceStatusService(ModuleManager modules) : IVoiceStatus
{
    public async Task<string?> GetTtsFallbackAsync(CancellationToken ct = default)
    {
        if (!modules.IsRunning(ModuleNames.Voice)) return null;
        var r = await modules.CallAsync<JsonElement>(ModuleNames.Voice, VoiceTools.ModelsStatus, new { }, TimeSpan.FromSeconds(10), ct);
        return ParseFallback(r);
    }

    public static string? ParseFallback(JsonElement r)
    {
        if (!r.TryGetProperty("tts", out var tts) || !tts.TryGetProperty("fallback", out var fb)) return null;
        return fb.ValueKind switch
        {
            JsonValueKind.String when !string.IsNullOrWhiteSpace(fb.GetString()) => fb.GetString(),
            JsonValueKind.Object when fb.TryGetProperty("reason", out var reason) => reason.GetString(),
            _ => null,
        };
    }
}

public static class ModuleManagerExtensions
{
    public static bool IsRunning(this ModuleManager modules, string name) =>
        modules.GetStatuses().Any(s => s.Name == name && s.State == ModuleState.Running);
}
