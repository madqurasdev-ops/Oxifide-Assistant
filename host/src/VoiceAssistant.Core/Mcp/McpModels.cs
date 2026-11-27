using System.Text.Json;
using System.Text.Json.Serialization;

namespace VoiceAssistant.Core.Mcp;

public sealed record McpServerInfo(string Name, string? Version, string ProtocolVersion);

public sealed record McpTool(string Name, string? Description, JsonElement InputSchema);

/// <summary>Server-to-client notification (e.g. notifications/message carrying module events).</summary>
public sealed record McpNotification(string Method, JsonElement? Params)
{
    /// <summary>For notifications/message with data = JSON {"event": ...}: the event name and payload.</summary>
    public bool TryGetModuleEvent(out string eventName, out JsonElement payload)
    {
        eventName = "";
        payload = default;
        if (Method != "notifications/message" || Params is not { } p || !p.TryGetProperty("data", out var data))
            return false;
        try
        {
            var obj = data.ValueKind == JsonValueKind.String ? JsonDocument.Parse(data.GetString()!).RootElement : data;
            if (obj.ValueKind != JsonValueKind.Object || !obj.TryGetProperty("event", out var ev)) return false;
            eventName = ev.GetString() ?? "";
            payload = obj.Clone();
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }
}

public sealed class McpToolResult
{
    private static readonly System.Text.RegularExpressions.Regex SdkPrefix =
        new(@"^Error executing tool \S+: ", System.Text.RegularExpressions.RegexOptions.Compiled);

    /// <summary>Strip the SDK's "Error executing tool X: " prefix for user-facing messages.</summary>
    public static string CleanError(string text) => SdkPrefix.Replace(text, "");

    public required bool IsError { get; init; }
    public JsonElement? Structured { get; init; }
    public string Text { get; init; } = "";

    /// <summary>Deserialize the tool's JSON result; throws <see cref="McpToolException"/> if the tool failed.</summary>
    public T As<T>(JsonSerializerOptions? options = null)
    {
        if (IsError) throw new McpToolException(CleanError(Text));
        options ??= McpJson.Options;
        if (Structured is { } s) return s.Deserialize<T>(options)!;
        return JsonSerializer.Deserialize<T>(Text, options)!;
    }
}

public class McpException(string message, Exception? inner = null) : Exception(message, inner);

public sealed class McpToolException(string message) : McpException(message);

public sealed class McpRpcException(int code, string message) : McpException($"JSON-RPC error {code}: {message}")
{
    public int Code { get; } = code;
}

public static class McpJson
{
    public static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
        PropertyNameCaseInsensitive = true,
    };
}
