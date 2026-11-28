using System.Text.Json;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;

namespace VoiceAssistant.Host.Services;

/// <summary>«Музыка» card status line: what the player does now. Never starts the music module just to draw it.</summary>
public interface IMusicStatus
{
    /// <summary>null when the music module is asleep.</summary>
    Task<string?> GetStatusLineAsync(CancellationToken ct = default);
}

/// <summary>music <c>now_playing</c> → {ok, backend, status, track{title, artist}, error}.</summary>
public sealed class MusicStatusService(ModuleManager modules) : IMusicStatus
{
    public async Task<string?> GetStatusLineAsync(CancellationToken ct = default)
    {
        if (!modules.IsRegistered(ModuleNames.Music) || !modules.IsRunning(ModuleNames.Music)) return null;
        var r = await modules.CallAsync<JsonElement>(ModuleNames.Music, MusicTools.NowPlaying, new { }, TimeSpan.FromSeconds(5), ct);
        return Format(r);
    }

    public static string Format(JsonElement r)
    {
        var backend = r.TryGetProperty("backend", out var b) ? b.GetString() : null;
        var tail = string.IsNullOrEmpty(backend) ? "" : $" · {backend}";
        if (r.TryGetProperty("ok", out var ok) && ok.ValueKind == JsonValueKind.False)
        {
            var msg = r.TryGetProperty("error", out var e) && e.TryGetProperty("message", out var m) ? m.GetString() : null;
            return $"Плеер недоступен{tail}" + (string.IsNullOrWhiteSpace(msg) ? "" : $": {msg}");
        }
        var status = r.TryGetProperty("status", out var s) ? s.GetString() : null;
        var head = status switch { "playing" => "Играет", "paused" => "Пауза", "stopped" => "Остановлено", _ => "Плеер" };
        string? track = null;
        if (r.TryGetProperty("track", out var t) && t.ValueKind == JsonValueKind.Object)
        {
            var title = t.TryGetProperty("title", out var ti) ? ti.GetString() : null;
            var artist = t.TryGetProperty("artist", out var ar) ? ar.GetString() : null;
            track = string.Join(" — ", new[] { artist, title }.Where(x => !string.IsNullOrWhiteSpace(x)));
        }
        return string.IsNullOrWhiteSpace(track) ? $"{head}{tail}" : $"{head}: {track}{tail}";
    }
}
