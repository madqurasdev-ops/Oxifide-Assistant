using System.Text.Json;

namespace VoiceAssistant.Core.Contracts;

// DTOs for shared/contracts/*.json (source of truth, ARCHITECTURE §7). Names of modules/tools/events are
// generated into ContractNames.g.cs by scripts/gen_contracts.py — do not hardcode tool-name strings.
// JSON is snake_case (McpJson.Options); extra fields in results are ignored.

public sealed record ChatMessage(string Role, string Content);

public sealed record ChatOptions(double? Temperature, int? MaxTokens);

public sealed record HealthResult(bool Ok, string Version, long? RssBytes, string? Detail);

// --- brain ---
public sealed record CompleteResult(string RequestId, string Text, string Provider, string Model, JsonElement? Usage,
    string? FinishReason);

public sealed record EmbedResult(List<List<double>> Vectors, string Space, int Dim);

// --- memory ---
public sealed record MemoryHit(string Id, string Kind, string Text, double Score, string? Ts);

public sealed record SearchResult(List<MemoryHit> Hits);

public sealed record SessionSummary(string Id, string Text, string? Ts);

public sealed record SessionResult(string SessionId, SessionSummary? Summary, List<ChatMessage> Messages);

public sealed record EmbedRequest(string Id, string Text);

public sealed record IngestResult(string MessageId, string? MemoryId, bool NeedsSummary, List<EmbedRequest>? EmbedRequests);

public sealed record SummarizeNowResult(bool NeedsLlm, string SessionId, string? Prompt, string? RequestId,
    string? System, int? MaxTokens, string? CoversFrom, string? CoversTo);

public sealed record UpsertSummaryResult(string Id, int SummarizedCount, List<EmbedRequest>? EmbedRequests);

// --- personality ---
public sealed record ComposeResult(string System, string StyleHints, string SafetyPrefix, List<ChatMessage>? Messages,
    ChatOptions? ChatOptions);

// --- voice ---
public sealed record ListenResult(string UtteranceId, string Status, string? WakeWord, string? Text, string? Language,
    double DurationS);

public sealed record SpeakResult(string UtteranceId, string Status, double DurationS);

public sealed record TranscribeResult(string Text, string? UtteranceId = null, string? Language = null, double DurationS = 0);
