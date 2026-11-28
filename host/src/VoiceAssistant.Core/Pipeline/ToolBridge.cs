using System.Text.Json;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Mcp;
using VoiceAssistant.Core.Modules;

namespace VoiceAssistant.Core.Pipeline;

/// <summary>A tool call requested by the Brain (complete result field <c>tool_calls</c>, planned in brain.json).</summary>
public sealed record BrainToolCall(string? Id, string Name, JsonElement Arguments);

/// <summary>A module tool exposed to the LLM for function calling.</summary>
public sealed record BridgedTool(string Name, string Description, JsonElement Parameters, string Module, string Tool);

/// <summary>
/// Function calling seam: the host (not the Brain) executes tools, so modules still never call each other (§6).
/// Register module tools with generated constants, e.g.
/// <code>pipeline.Tools.Register(ModuleNames.Music, MusicTools.Play, "Включить музыку", schema);</code>
/// The pipeline sends <see cref="Specs"/> to brain.complete (<c>tools</c>), executes returned <c>tool_calls</c> through
/// <see cref="ModuleManager"/> (module started lazily) and feeds results back as <c>role=tool</c> messages.
/// LLM-facing names replace '.' with '_' (OpenAI/Gemini function names allow [a-zA-Z0-9_-]): music.play → music_play.
/// </summary>
public sealed class ToolBridge(ModuleManager modules)
{
    private readonly Dictionary<string, BridgedTool> _tools = new(StringComparer.Ordinal);

    public int Count => _tools.Count;
    public IReadOnlyCollection<BridgedTool> All => _tools.Values;

    public static string LlmName(string module, string tool) => $"{module}_{tool.Replace('.', '_')}";

    /// <param name="parameters">JSON Schema of the arguments (take it from shared/contracts/&lt;module&gt;.json input).</param>
    public BridgedTool Register(string module, string tool, string description, JsonElement? parameters = null)
    {
        if (!modules.IsRegistered(module)) throw new UnknownModuleException($"Unknown module '{module}'");
        var schema = parameters ?? JsonDocument.Parse("""{"type":"object","properties":{}}""").RootElement.Clone();
        var t = new BridgedTool(LlmName(module, tool), description, schema, module, tool);
        _tools[t.Name] = t;
        return t;
    }

    /// <summary>OpenAI-style tool specs for brain.complete(tools=…).</summary>
    public List<object> Specs() => _tools.Values.Select(t => (object)new
    {
        type = "function",
        function = new { name = t.Name, description = t.Description, parameters = t.Parameters },
    }).ToList();

    /// <summary>Reads <c>tool_calls: [{id?, name, arguments}]</c> (arguments = object or JSON string) from a complete result
    /// (structuredContent, or the JSON text block for SDKs that do not send structured output).</summary>
    public static List<BrainToolCall> ParseToolCalls(McpToolResult result)
    {
        var list = new List<BrainToolCall>();
        if (result.IsError) return list;
        JsonElement s;
        if (result.Structured is { ValueKind: JsonValueKind.Object } st) s = st;
        else
        {
            try { s = JsonDocument.Parse(result.Text).RootElement.Clone(); }
            catch (JsonException) { return list; }
        }
        if (s.ValueKind != JsonValueKind.Object || !s.TryGetProperty("tool_calls", out var calls)
            || calls.ValueKind != JsonValueKind.Array) return list;
        foreach (var c in calls.EnumerateArray())
        {
            var fn = c.TryGetProperty("function", out var f) ? f : c; // OpenAI shape or flat
            if (!fn.TryGetProperty("name", out var n) || n.GetString() is not { Length: > 0 } name) continue;
            var args = fn.TryGetProperty("arguments", out var a) ? a : default;
            if (args.ValueKind == JsonValueKind.String)
            {
                try { args = JsonDocument.Parse(args.GetString()!).RootElement.Clone(); }
                catch (JsonException) { args = default; }
            }
            list.Add(new BrainToolCall(c.TryGetProperty("id", out var id) ? id.GetString() : null, name,
                args.ValueKind == JsonValueKind.Object ? args.Clone() : JsonDocument.Parse("{}").RootElement.Clone()));
        }
        return list;
    }

    /// <summary>Execute one call; errors become the tool message content (the LLM can explain them to the user).</summary>
    public async Task<object> InvokeAsync(BrainToolCall call, TimeSpan timeout, CancellationToken ct)
    {
        string content;
        if (!_tools.TryGetValue(call.Name, out var t))
            content = JsonSerializer.Serialize(new { error = $"unknown tool {call.Name}" });
        else
        {
            try
            {
                var r = await modules.CallAsync(t.Module, t.Tool, call.Arguments, timeout, ct);
                content = r.IsError
                    ? JsonSerializer.Serialize(new { error = McpToolResult.CleanError(r.Text) })
                    : r.Structured?.GetRawText() ?? r.Text;
            }
            catch (Exception ex) when (ex is not OperationCanceledException)
            {
                content = JsonSerializer.Serialize(new { error = ex.Message });
            }
        }
        return new { role = "tool", name = call.Name, content, tool_call_id = call.Id };
    }
}
