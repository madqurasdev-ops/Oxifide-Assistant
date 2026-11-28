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
    /// <summary>memory.forget_last: false when there was nothing to forget. Throws when Memory is unavailable.</summary>
    Task<bool> ForgetLastAsync(CancellationToken ct = default);
    /// <summary>memory.clear(confirm=true) — call only after the UI confirmation dialog. Throws when Memory is unavailable.</summary>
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
    /// <summary>TTS fallback (models.status → tts.fallback), or null (no fallback / Voice asleep).</summary>
    Task<TtsFallbackInfo?> GetTtsFallbackAsync(CancellationToken ct = default);
}

/// <summary><c>tts.fallback</c>: <paramref name="Reason"/> is the short Russian cause for the status line, <paramref name="Message"/> the full text for the tooltip.</summary>
public sealed record TtsFallbackInfo(string Code, string Reason, string? Message);

/// <summary>Where the user's provider API keys live. Never reads a key back: the UI only shows "ключ есть".</summary>
public interface IKeyStore
{
    /// <summary>Saves the key (null/empty removes it). Takes effect for the next Brain start.</summary>
    void Set(string provider, string? value);
}

/// <summary>Keys go to the repo-root <c>.env</c> (gitignored; the same file the host loads at start) and into the env dictionary passed to module processes.</summary>
public sealed class EnvFileKeyStore(string envPath, IDictionary<string, string> moduleEnv) : IKeyStore
{
    public void Set(string provider, string? value)
    {
        var name = EnvKeys.ProviderKeys[provider];
        VoiceAssistant.Core.Pipeline.DotEnv.Upsert(envPath, name, value);
        if (string.IsNullOrEmpty(value)) moduleEnv.Remove(name);
        else moduleEnv[name] = value;
    }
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
        // stats.last_summary_at (memory.json, optional): ISO 8601 or null; absent (older module) = "нет данных".
        DateTimeOffset? last = r.TryGetProperty("last_summary_at", out var ls) && ls.ValueKind == JsonValueKind.String
                                && DateTimeOffset.TryParse(ls.GetString(), out var at) ? at : null;
        return new MemoryStats(memories, last, LastSummaryKnown: r.TryGetProperty("last_summary_at", out _));
    }

    /// <summary>memory.forget_last without session_id: the newest fragment overall (also facts from «запомни…»).</summary>
    public async Task<bool> ForgetLastAsync(CancellationToken ct = default)
    {
        var r = await modules.CallAsync<JsonElement>(ModuleNames.Memory, MemoryTools.ForgetLast, new { }, Timeout, ct);
        return r.TryGetProperty("deleted", out var d) && d.ValueKind == JsonValueKind.True;
    }

    /// <summary>memory.clear — destructive; the contract requires confirm=true, the UI asks first (ConfirmDialog).</summary>
    public async Task<bool> ClearAllAsync(CancellationToken ct = default)
    {
        var r = await modules.CallAsync<JsonElement>(ModuleNames.Memory, MemoryTools.Clear, new { confirm = true }, Timeout, ct);
        return r.TryGetProperty("deleted_memories", out var d) && d.ValueKind == JsonValueKind.Number;
    }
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

/// <summary>voice <c>models.status</c> → <c>tts.fallback</c>; only asked when Voice is running.</summary>
public sealed class VoiceStatusService(ModuleManager modules) : IVoiceStatus
{
    public async Task<TtsFallbackInfo?> GetTtsFallbackAsync(CancellationToken ct = default)
    {
        if (!modules.IsRunning(ModuleNames.Voice)) return null;
        var r = await modules.CallAsync<JsonElement>(ModuleNames.Voice, VoiceTools.ModelsStatus, new { }, TimeSpan.FromSeconds(10), ct);
        return ParseFallback(r);
    }

    /// <summary>SPEC-ADDENDUM-errors §2: short Russian reason by <c>fallback.code</c>.</summary>
    public static readonly IReadOnlyDictionary<string, string> ShortReasons = new Dictionary<string, string>
    {
        ["no_cuda"] = "нет CUDA",
        ["no_reference"] = "нет референса",
        ["coqui_tts_missing"] = "нет пакета coqui-tts",
        ["xtts_model_missing"] = "нет файлов модели XTTS",
        ["xtts_load_failed"] = "не удалось загрузить XTTS",
        ["xtts_failed"] = "сбой синтеза XTTS",
    };

    /// <summary>Contract shape {code, message, ts} (or null); older shapes — a plain string or {reason} — are still accepted.</summary>
    public static TtsFallbackInfo? ParseFallback(JsonElement r)
    {
        if (!r.TryGetProperty("tts", out var tts) || !tts.TryGetProperty("fallback", out var fb)) return null;
        switch (fb.ValueKind)
        {
            case JsonValueKind.String when !string.IsNullOrWhiteSpace(fb.GetString()):
                return new TtsFallbackInfo("", fb.GetString()!, null);
            case JsonValueKind.Object:
                var code = Str(fb, "code") ?? Str(fb, "reason") ?? "";
                var message = Str(fb, "message");
                if (code.Length == 0 && message is null) return null;
                var reason = ShortReasons.TryGetValue(code, out var known) ? known : message ?? code;
                return new TtsFallbackInfo(code, reason, message);
            default:
                return null;
        }
    }

    /// <summary>notifications/voice/tts_fallback payload {from, to, reason, message} (reason = fallback.code).</summary>
    public static TtsFallbackInfo? ParseFallbackEvent(JsonElement p)
    {
        if (p.ValueKind != JsonValueKind.Object) return null;
        var code = Str(p, "reason");
        if (code is null) return null;
        var message = Str(p, "message");
        return new TtsFallbackInfo(code, ShortReasons.TryGetValue(code, out var known) ? known : message ?? code, message);
    }

    private static string? Str(JsonElement o, string name) =>
        o.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String && !string.IsNullOrWhiteSpace(v.GetString())
            ? v.GetString() : null;
}

public static class ModuleManagerExtensions
{
    public static bool IsRunning(this ModuleManager modules, string name) =>
        modules.GetStatuses().Any(s => s.Name == name && s.State == ModuleState.Running);
}
