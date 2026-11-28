using VoiceAssistant.Core.Contracts;

namespace VoiceAssistant.Host.Services;

/// <summary>
/// Pushes <see cref="HostSettings"/> into the env dictionary the ModuleManager passes to module processes.
/// A module reads its env at start, so a changed module has to be restarted by the caller.
/// </summary>
public sealed class ModuleSettingsApplier(IDictionary<string, string> moduleEnv)
{
    private static readonly Dictionary<string, string> KeyOwners = new()
    {
        [EnvKeys.SttModel] = "voice",
        [EnvKeys.TtsEngine] = "voice",
        [EnvKeys.WakeThreshold] = WakeModule.Name,
        [EnvKeys.BrainOllama] = "brain",
        [EnvKeys.BrainLocalSkills] = "brain",
        [EnvKeys.MusicEnabled] = "music",
        [EnvKeys.MusicVolume] = "music",
        [EnvKeys.MusicBackend] = "music",
        [EnvKeys.MusicDotyfiAppIds] = "music",
    };

    /// <summary>Keys written by the Settings tab (a .env reload must not override them).</summary>
    public static bool IsSettingsKey(string key) => KeyOwners.ContainsKey(key) || key == EnvKeys.BrainProviderOrder;

    /// <summary>Writes the env (BRAIN_PROVIDER_ORDER is left to <see cref="IBrainStatus"/>); returns modules whose env changed.</summary>
    public IReadOnlySet<string> Apply(HostSettings settings, string effectiveProvider)
    {
        var changed = new HashSet<string>();
        foreach (var (key, value) in settings.ToModuleEnv(effectiveProvider))
        {
            if (!KeyOwners.TryGetValue(key, out var owner)) continue;
            if (moduleEnv.TryGetValue(key, out var old) && old == value) continue;
            moduleEnv[key] = value;
            changed.Add(owner);
        }
        return changed;
    }
}
