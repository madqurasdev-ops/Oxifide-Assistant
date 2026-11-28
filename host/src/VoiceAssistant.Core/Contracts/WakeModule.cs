namespace VoiceAssistant.Core.Contracts;

/// <summary>
/// Light always-on process of the voice module (modules.json name "voice-wake",
/// <c>python -m va_voice.wake_server</c>). Tool names live on this type (not in
/// <see cref="VoiceTools"/>) so <c>scripts/gen_contracts.py --check</c> stays
/// clean: wake.set_enabled / wake.status are still planned in voice.json.
/// </summary>
public static class WakeModule
{
    public const string Name = "voice-wake";
    public const string SetEnabled = "wake.set_enabled";
    public const string Status = "wake.status";
}
