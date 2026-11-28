using System.Text.Json;

namespace VoiceAssistant.Core.Skills;

/// <summary>
/// brain.chat result as the pipeline reads it: the contract fields plus the optional extension
/// field <c>skill</c> (set when a local no-LLM skill answered). Kept here instead of Contracts.cs
/// so the contract mirror stays untouched (docking point for Стыковщик).
/// </summary>
public sealed record BrainReply(string Text, string Provider, string Model, JsonElement? Usage, LocalSkillInfo? Skill);

/// <summary><c>display</c>: text for the chat UI (digits); the reply <c>text</c> is TTS-friendly (words).</summary>
public sealed record LocalSkillInfo(string Name, string? Display, List<SkillAction>? Actions);

public sealed record SkillAction(
    string Type,
    string? Id = null,
    double? Seconds = null,
    string? Label = null,
    string? FireText = null,
    string? NoneText = null)
{
    public const string TimerStart = "timer.start";
    public const string TimerCancel = "timer.cancel";
}
