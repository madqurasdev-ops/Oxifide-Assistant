// E08 host check: one pass through the real AssistantPipeline with NO cloud keys.
// Prints one JSON object to stdout (last line). Uses a temporary VA_DATA_DIR, never the user's memory.
using System.Diagnostics;
using System.Text.Json;
using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Pipeline;
using VoiceAssistant.Core.Skills;

var checks = new List<Dictionary<string, object?>>();
var optional = new List<string>();
var errors = new List<string>();
string? dataDir = null;

int Finish()
{
    if (dataDir != null)
        try { Directory.Delete(dataDir, true); } catch { /* ignore */ }
    List<string> errs; lock (errors) errs = errors.ToList();
    Console.WriteLine(JsonSerializer.Serialize(new { checks, notes = optional, pipeline_errors = errs },
        new JsonSerializerOptions { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping }));
    return checks.Any(c => c["status"] as string == "FAIL") ? 1 : 0;
}

try
{
    var opts = ParseArgs(args);
    string Opt(string k, string d = "") => opts.TryGetValue(k, out var v) ? v : d;
    var repo = ResolveRepo(Opt("repo", ""));
    string VenvPy(string m) => Path.Combine(repo, "modules", m, ".venv", OperatingSystem.IsWindows() ? "Scripts\\python.exe" : "bin/python");
    var brainPy = Opt("brain-python", VenvPy("brain"));
    var personalityPy = Opt("personality-python", VenvPy("personality"));
    var memoryPy = Opt("memory-python", VenvPy("memory"));
    var timerSeconds = int.Parse(Opt("timer-seconds", "10"));
    dataDir = Path.Combine(Path.GetTempPath(), "va-e08-" + Guid.NewGuid().ToString("N"));
    var workDir = Path.Combine(dataDir, "cwd");
    Directory.CreateDirectory(workDir);

    var noKeys = new Dictionary<string, string>
    {
        ["NVIDIA_API_KEY"] = "", ["GEMINI_API_KEY"] = "", ["OPENROUTER_API_KEY"] = "", ["OLLAMA_API_KEY"] = "",
        ["BRAIN_CONFIG"] = "", ["BRAIN_PROVIDER_ORDER"] = "", ["BRAIN_OLLAMA"] = "", ["BRAIN_LOCAL_SKILLS"] = "",
        ["OLLAMA_BASE_URL"] = "", ["OLLAMA_MODEL"] = "", ["PYTHONIOENCODING"] = "utf-8", ["PYTHONUTF8"] = "1",
    };
    var modules = new List<ModuleDefinition>
    {
        new() { Name = ModuleNames.Brain, Command = brainPy, Args = ["-m", "va_brain"], WorkingDirectory = workDir,
                Env = new(noKeys), StartupTimeoutSeconds = 60 },
    };
    if (File.Exists(personalityPy))
        modules.Add(new() { Name = ModuleNames.Personality, Command = personalityPy, Args = ["-m", "va_personality"],
            WorkingDirectory = Path.Combine(repo, "modules", "personality"), Env = new() { ["VA_DATA_DIR"] = dataDir }, StartupTimeoutSeconds = 60 });
    else optional.Add("personality venv not found: answering without persona");
    if (File.Exists(memoryPy))
        modules.Add(new() { Name = ModuleNames.Memory, Command = memoryPy, Args = ["-m", "va_memory"],
            WorkingDirectory = Path.Combine(repo, "modules", "memory"), Env = new() { ["VA_DATA_DIR"] = dataDir }, StartupTimeoutSeconds = 60 });
    else optional.Add("memory venv not found: answering without memory");

    void Add(string id, string status, string title, Dictionary<string, object?>? d = null)
    {
        var c = new Dictionary<string, object?> { ["id"] = id, ["status"] = status, ["title"] = title };
        if (d != null) foreach (var (k, v) in d) c[k] = v;
        checks.Add(c);
    }

    var lines = new List<ChatLine>();
    await using (var mm = new ModuleManager(new ModuleRegistry { IdleCheckIntervalSeconds = 5, Modules = modules }))
    {
        var pipeline = new AssistantPipeline(mm, new PipelineOptions { SpeakReplies = false });
        pipeline.ErrorOccurred += e => { lock (errors) errors.Add(e); };
        pipeline.LineAdded += l => { lock (lines) lines.Add(l); };
        var fired = new TaskCompletionSource<(LocalTimer T, long Ms)>(TaskCreationOptions.RunContinuationsAsynchronously);
        var sw = new Stopwatch();
        pipeline.TimerFired += t => fired.TrySetResult((t, sw.ElapsedMilliseconds));

        ChatLine? LastAssistant() { lock (lines) return lines.LastOrDefault(l => l.Role == "assistant"); }

        try
        {
            var t0 = Stopwatch.StartNew();
            var reply = await pipeline.HandleUserTextAsync("Который час?", speak: false);
            var coldMs = t0.ElapsedMilliseconds;
            var last = LastAssistant();
            var now = DateTime.Now;
            var shown = last?.Text ?? "";
            var hhmm = System.Text.RegularExpressions.Regex.Match(shown, @"\b(\d{1,2}):(\d{2})\b");
            var okTime = hhmm.Success && Math.Abs((new DateTime(now.Year, now.Month, now.Day,
                int.Parse(hhmm.Groups[1].Value), int.Parse(hhmm.Groups[2].Value), 0) - now).TotalMinutes) <= 2;
            Add("E08-H1", reply != null && last?.Meta == "навык · time" && okTime ? "PASS" : "FAIL",
                "Хост: «Который час?» отвечает навык time, время совпадает с часами ОС",
                new() { ["meta"] = last?.Meta, ["display"] = shown, ["os_time"] = now.ToString("HH:mm"), ["cold_ms"] = coldMs,
                        ["state"] = pipeline.State.ToString() });

            sw.Restart();
            await pipeline.HandleUserTextAsync($"Поставь таймер на {timerSeconds} секунд", speak: false);
            var active = pipeline.Timers.Active.Count;
            var done = await Task.WhenAny(fired.Task, Task.Delay(TimeSpan.FromSeconds(timerSeconds + 15)));
            if (done == fired.Task)
            {
                var (t, ms) = fired.Task.Result;
                var drift = ms / 1000.0 - timerSeconds;
                bool lineSeen; lock (lines) lineSeen = lines.Any(l => l.Meta == "таймер" && l.Text == t.FireText);
                Add("E08-H2", active == 1 && Math.Abs(drift) <= 1.5 && lineSeen ? "PASS" : "FAIL",
                    $"Хост: таймер на {timerSeconds} с срабатывает через хост (TimerFired + реплика)",
                    new() { ["fired_after_s"] = Math.Round(ms / 1000.0, 2), ["fire_text"] = t.FireText, ["active_after_start"] = active });
            }
            else Add("E08-H2", "FAIL", $"Хост: таймер на {timerSeconds} с не сработал за {timerSeconds + 15} с", new() { ["active_after_start"] = active });

            await pipeline.HandleUserTextAsync("Поставь таймер на 5 минут", speak: false);
            var before = pipeline.Timers.Active.Count;
            var c1 = await pipeline.HandleUserTextAsync("Отмени таймер", speak: false);
            var after = pipeline.Timers.Active.Count;
            var c2 = await pipeline.HandleUserTextAsync("Отмени таймер", speak: false);
            Add("E08-H3", before == 1 && after == 0 && c1 != c2 ? "PASS" : "FAIL",
                "Хост: «Отмени таймер» снимает таймер; повторная отмена — «нечего снимать»",
                new() { ["active_before"] = before, ["active_after"] = after, ["reply_cancel"] = c1, ["reply_none"] = c2 });

            int errCount; lock (errors) errCount = errors.Count;
            var r4 = await pipeline.HandleUserTextAsync("Расскажи про себя", speak: false);
            var l4 = LastAssistant();
            List<string> newErr; lock (errors) newErr = errors.Skip(errCount).ToList();
            Add("E08-H4", r4 != null && l4?.Meta == "Мозги не настроены" && pipeline.State == AssistantState.Idle
                         && !newErr.Any(e => e.StartsWith("Мозги")) ? "PASS" : "FAIL",
                "Хост без ключей: «Расскажи про себя» → честное «Мозги не настроены», без ошибки",
                new() { ["meta"] = l4?.Meta, ["spoken"] = r4, ["state"] = pipeline.State.ToString(), ["errors"] = newErr });
        }
        catch (Exception ex)
        {
            Add("E08-H0", "FAIL", "Хост: исключение в прогоне",
                new() { ["reason"] = "run_error", ["error"] = ex.GetType().Name + ": " + ex.Message });
        }
    }
    return Finish();
}
catch (Exception ex)
{
    var reason = ex is DirectoryNotFoundException or FileNotFoundException or UnauthorizedAccessException
        ? "repo_not_found"
        : "startup_error";
    checks.Add(new Dictionary<string, object?>
    {
        ["id"] = "E08-H0",
        ["status"] = "FAIL",
        ["title"] = "Хост: не удалось разрешить корень репо или запустить проверку",
        ["reason"] = reason,
        ["error"] = ex.Message,
    });
    return Finish();
}

static Dictionary<string, string> ParseArgs(string[] a)
{
    var d = new Dictionary<string, string>();
    for (var i = 0; i + 1 < a.Length; i += 2)
        if (a[i].StartsWith("--")) d[a[i][2..]] = a[i + 1];
    return d;
}

static bool IsRepo(string dir) =>
    Directory.Exists(Path.Combine(dir, "host")) && Directory.Exists(Path.Combine(dir, "modules"));

static string RequireRepo(string path, string source)
{
    if (File.Exists(path))
        throw new DirectoryNotFoundException($"{source} is a file, not a directory: {path}");
    if (!Directory.Exists(path))
        throw new DirectoryNotFoundException($"{source} path not found: {path}");
    if (!IsRepo(path))
        throw new DirectoryNotFoundException($"{source} is not an Oxifide repo (no host/ and modules/): {path}");
    return path;
}

/// <summary>--repo, else VA_REPO_ROOT / VA_REPO, else walk up from cwd and the exe folder.</summary>
static string ResolveRepo(string explicitRepo)
{
    if (!string.IsNullOrWhiteSpace(explicitRepo))
        return RequireRepo(Path.GetFullPath(explicitRepo), "--repo");
    foreach (var envName in new[] { "VA_REPO_ROOT", "VA_REPO" })
    {
        var e = Environment.GetEnvironmentVariable(envName);
        if (!string.IsNullOrWhiteSpace(e))
            return RequireRepo(Path.GetFullPath(e), envName);
    }
    for (var d = new DirectoryInfo(Directory.GetCurrentDirectory()); d != null; d = d.Parent)
        if (IsRepo(d.FullName)) return d.FullName;
    for (var d = new DirectoryInfo(AppContext.BaseDirectory); d != null; d = d.Parent)
        if (IsRepo(d.FullName)) return d.FullName;
    throw new DirectoryNotFoundException(
        "Repo not found. Pass --repo PATH, set VA_REPO_ROOT, or run from the repo (a folder with host/ and modules/).");
}
