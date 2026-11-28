using System.Collections.Concurrent;
using System.Text;

namespace VoiceAssistant.Core.Diagnostics;

/// <summary>
/// Host log file: &lt;data dir&gt;/logs/host-YYYYMMDD.log (Windows: %LOCALAPPDATA%\VoiceAssistant\logs). One line per event,
/// module stderr is prefixed with [module]. Writes are queued so callers (UI thread, module pipes) never block on disk.
/// Secrets are never passed here: .env values go only into module process environments.
/// </summary>
public sealed class HostLog : IDisposable
{
    private readonly BlockingCollection<string> _queue = new(boundedCapacity: 10_000);
    private readonly Thread _writer;
    public string Directory { get; }
    public string CurrentFile => Path.Combine(Directory, $"host-{DateTime.Now:yyyyMMdd}.log");

    public HostLog(string directory, int keepDays = 14)
    {
        Directory = directory;
        System.IO.Directory.CreateDirectory(directory);
        Prune(keepDays);
        _writer = new Thread(WriteLoop) { IsBackground = true, Name = "host-log" };
        _writer.Start();
    }

    /// <summary>VA_DATA_DIR (process env or .env) else the same default the Python modules use.</summary>
    public static string DefaultDirectory(IReadOnlyDictionary<string, string>? dotEnv = null)
    {
        var dataDir = Environment.GetEnvironmentVariable("VA_DATA_DIR");
        if (string.IsNullOrWhiteSpace(dataDir) && dotEnv != null) dotEnv.TryGetValue("VA_DATA_DIR", out dataDir);
        if (string.IsNullOrWhiteSpace(dataDir))
        {
            dataDir = OperatingSystem.IsWindows()
                ? Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA") ?? Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "VoiceAssistant")
                : Path.Combine(Environment.GetEnvironmentVariable("XDG_DATA_HOME") is { Length: > 0 } x
                    ? x : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".local", "share"), "voice-assistant");
        }
        return Path.Combine(ExpandPath(dataDir), "logs");
    }

    public static string ExpandPath(string path)
    {
        path = Environment.ExpandEnvironmentVariables(path.Trim());
        if (path == "~" || path.StartsWith("~/") || path.StartsWith("~\\"))
            path = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile) + path[1..];
        return path;
    }

    private string[] _secrets = [];

    /// <summary>Defense in depth: values (API keys from .env) masked if a module ever prints them.</summary>
    public void RedactValues(IEnumerable<string> values) =>
        _secrets = values.Where(v => v.Length >= 8).Distinct().ToArray();

    public void Write(string source, string message)
    {
        foreach (var s in _secrets) message = message.Replace(s, "***");
        var line = $"{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff} [{source}] {message.ReplaceLineEndings(" ⏎ ")}";
        _queue.TryAdd(line);
    }

    private void WriteLoop()
    {
        foreach (var line in _queue.GetConsumingEnumerable())
        {
            try { File.AppendAllText(CurrentFile, line + Environment.NewLine, Encoding.UTF8); }
            catch (IOException) { /* disk full / locked: drop the line, never crash the host */ }
            catch (UnauthorizedAccessException) { }
        }
    }

    private void Prune(int keepDays)
    {
        try
        {
            foreach (var f in System.IO.Directory.EnumerateFiles(Directory, "host-*.log"))
                if (File.GetLastWriteTime(f) < DateTime.Now.AddDays(-keepDays)) File.Delete(f);
        }
        catch (Exception) { /* best effort */ }
    }

    public void Dispose()
    {
        _queue.CompleteAdding();
        _writer.Join(TimeSpan.FromSeconds(2));
    }
}
