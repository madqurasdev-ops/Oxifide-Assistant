using System.Text.Json;
using VoiceAssistant.Host.Services;
using VoiceAssistant.Host.ViewModels;
using Xunit;

namespace VoiceAssistant.Host.Tests;

public sealed class MusicSettingsTests
{
    [Theory]
    [InlineData(null, "auto")]
    [InlineData("Dotify", "dotyfi")]
    [InlineData("smtc", "smtc")]
    [InlineData("media_keys", "keys")]
    [InlineData("none", "stub")]
    [InlineData("winamp", "auto")]
    public void Backend_is_normalized_like_va_music(string? value, string expected) =>
        Assert.Equal(expected, new HostSettings { MusicBackend = value! }.Normalized().MusicBackend);

    [Fact]
    public void Music_settings_reach_only_the_music_module_env()
    {
        var env = new Dictionary<string, string>();
        var applier = new ModuleSettingsApplier(env);
        applier.Apply(new HostSettings(), "nvidia");
        Assert.Equal("auto", env[EnvKeys.MusicBackend]);
        Assert.Equal(HostSettings.DefaultDotyfiAppIds, env[EnvKeys.MusicDotyfiAppIds]);
        var changed = applier.Apply(new HostSettings { MusicBackend = "smtc", MusicDotyfiAppIds = "dotify.app" }, "nvidia");
        Assert.Equal(["music"], changed);
        Assert.Equal("smtc", env[EnvKeys.MusicBackend]);
        Assert.Equal("dotify.app", env[EnvKeys.MusicDotyfiAppIds]);
        Assert.True(ModuleSettingsApplier.IsSettingsKey(EnvKeys.MusicBackend));
        Assert.False(ModuleSettingsApplier.IsSettingsKey("GEMINI_API_KEY"));
    }

    [Fact]
    public void First_start_seeds_music_backend_from_dotenv()
    {
        var store = new SettingsStore(Fixtures.TempSettingsPath());
        var s = store.Load(new Dictionary<string, string> { [EnvKeys.MusicBackend] = "dotify", [EnvKeys.MusicDotyfiAppIds] = "x,y" });
        Assert.Equal("dotyfi", s.MusicBackend);
        Assert.Equal("x,y", s.MusicDotyfiAppIds);
    }

    [Fact]
    public void Vm_backend_change_raises_changed_and_hides_dotyfi_ids_for_smtc()
    {
        var vm = new SettingsViewModel(null, new HostSettings(), new FakeMemory(), [new("nvidia", false)]);
        var changed = new List<string>();
        vm.Changed += changed.Add;
        Assert.True(vm.IsDotyfiIdsVisible);
        vm.MusicBackend = "smtc";
        Assert.False(vm.IsDotyfiIdsVisible);
        Assert.Contains(nameof(SettingsViewModel.MusicBackend), changed);
        Assert.Equal("smtc", vm.Current.MusicBackend);
    }

    [Theory]
    [InlineData("""{"ok":true,"backend":"dotyfi","status":"playing","track":{"title":"Трек","artist":"Артист"}}""", "Играет: Артист — Трек · dotyfi")]
    [InlineData("""{"ok":true,"backend":"stub","status":"paused","track":null}""", "Пауза · stub")]
    [InlineData("""{"ok":false,"supported":true,"backend":"smtc","error":{"code":"unavailable","message":"нет сеанса"}}""", "Плеер недоступен · smtc: нет сеанса")]
    public void Now_playing_status_line(string json, string expected) =>
        Assert.Equal(expected, MusicStatusService.Format(JsonDocument.Parse(json).RootElement));
}
