using Xunit;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Host.Services;

namespace VoiceAssistant.Host.Tests;

/// <summary>«Память» card actions against the real memory module (venv from scripts/setup_dev.sh).</summary>
public sealed class MemoryActionsTests : IAsyncLifetime
{
    private readonly string _data = Directory.CreateTempSubdirectory("va-mem-").FullName;
    private ModuleManager _mm = null!;

    private static string RepoRoot()
    {
        for (var d = new DirectoryInfo(AppContext.BaseDirectory); d != null; d = d.Parent)
            if (Directory.Exists(Path.Combine(d.FullName, "modules")) && Directory.Exists(Path.Combine(d.FullName, "host")))
                return d.FullName;
        throw new DirectoryNotFoundException("repo root");
    }

    public Task InitializeAsync()
    {
        var dir = Path.Combine(RepoRoot(), "modules", "memory");
        var py = Path.Combine(dir, ".venv", OperatingSystem.IsWindows() ? "Scripts\\python.exe" : "bin/python");
        if (!File.Exists(py))
            throw new InvalidOperationException($"{py} not found: run scripts/setup_dev.sh (CI does this before dotnet test).");
        _mm = new ModuleManager(new ModuleRegistry
        {
            Modules = [new ModuleDefinition
            {
                Name = ModuleNames.Memory, Command = py, Args = ["-m", "va_memory"], WorkingDirectory = dir,
                Env = new() { ["VA_DATA_DIR"] = _data },
            }],
        });
        return Task.CompletedTask;
    }

    public async Task DisposeAsync()
    {
        await _mm.DisposeAsync();
        try { Directory.Delete(_data, true); } catch { /* ignore */ }
    }

    [Fact]
    public async Task Stats_forget_last_and_clear_are_wired_to_memory_tools()
    {
        var actions = new McpMemoryActions(_mm);
        Assert.Null(await actions.GetStatsAsync()); // asleep: the card does not wake the module

        var t = TimeSpan.FromSeconds(20);
        await _mm.CallAsync(ModuleNames.Memory, MemoryTools.Remember, new { text = "люблю чай" }, t);
        await _mm.CallAsync(ModuleNames.Memory, MemoryTools.Remember, new { text = "собаку зовут Рекс" }, t);
        var st = await actions.GetStatsAsync();
        Assert.NotNull(st);
        Assert.Equal(2, st!.Fragments);
        Assert.True(st.LastSummaryKnown);   // field present (contract stats.last_summary_at)…
        Assert.Null(st.LastSummary);        // …and null: no summaries yet

        await _mm.CallAsync(ModuleNames.Memory, MemoryTools.UpsertSummary, new { session_id = "default", text = "сводка" }, t);
        st = await actions.GetStatsAsync();
        Assert.NotNull(st!.LastSummary);
        Assert.True(DateTimeOffset.Now - st.LastSummary!.Value < TimeSpan.FromMinutes(1));

        Assert.True(await actions.ForgetLastAsync());
        Assert.Equal(2, (await actions.GetStatsAsync())!.Fragments);

        Assert.True(await actions.ClearAllAsync());
        st = await actions.GetStatsAsync();
        Assert.Equal(0, st!.Fragments);
        Assert.Null(st.LastSummary);
        Assert.False(await actions.ForgetLastAsync()); // nothing left to forget
    }
}
