using System.Text.Json;

namespace VoiceAssistant.Core.Contracts;

// Mirrors shared/contracts/mcp-contracts.json (the source of truth). Keep in sync.

public static class ModuleNames
{
    public const string Voice = "voice";
    public const string Personality = "personality";
    public const string Brain = "brain";
}

public static class BrainTools
{
    public const string Chat = "chat";
    public const string Embed = "embed";
    public const string Summarize = "summarize";
    public const string ListProviders = "list_providers";
}

public static class PersonalityTools
{
    public const string BuildContext = "build_context";
    public const string Remember = "remember";
    public const string ApplySummary = "apply_summary";
    public const string StoreEmbeddings = "store_embeddings";
    public const string MemoryAdd = "memory_add";
    public const string MemorySearch = "memory_search";
    public const string MemoryForget = "memory_forget";
    public const string GetPersona = "get_persona";
    public const string UpdatePersona = "update_persona";
    public const string Stats = "stats";
}

public static class VoiceTools
{
    public const string Listen = "listen";
    public const string CancelListen = "cancel_listen";
    public const string TranscribeFile = "transcribe_file";
    public const string Speak = "speak";
    public const string StopSpeaking = "stop_speaking";
    public const string SynthesizeToFile = "synthesize_to_file";
    public const string Preload = "preload";
    public const string Unload = "unload";
    public const string Status = "status";
}

public static class VoiceEvents
{
    public const string WakeDetected = "voice.wake_detected";
    public const string SpeechStarted = "voice.speech_started";
    public const string SpeechEnded = "voice.speech_ended";
    public const string SpeakingStarted = "voice.speaking_started";
    public const string SpeakingEnded = "voice.speaking_ended";
}

public sealed record ChatMessage(string Role, string Content);

public sealed record ChatOptions(double? Temperature, int? MaxTokens);

public sealed record ChatResult(string Text, string Provider, string Model, JsonElement? Usage);

public sealed record SummarizeRequest(string RequestId, string SessionId, List<ChatMessage> Messages,
    string Instruction, int MaxWords, string? Language);

public sealed record EmbedRequest(long MemoryId, string Text);

public sealed record BuildContextResult(List<ChatMessage> Messages, ChatOptions? ChatOptions);

public sealed record RememberResult(List<long>? StoredIds, SummarizeRequest? SummarizeRequest,
    List<EmbedRequest>? EmbedRequests);

public sealed record ApplySummaryResult(long MemoryId, int SummarizedCount, List<EmbedRequest>? EmbedRequests);

public sealed record SummarizeResult(string Summary, string? Provider, string? Model);

public sealed record EmbedResult(List<List<double>> Vectors, string Space, int Dim);

public sealed record ListenResult(string Status, string? WakeWord, string? Text, string? Language, double DurationS);

public sealed record SpeakResult(string Status, double DurationS);
