namespace VoiceAssistant.Core.Pipeline;

/// <summary>Tiny .env reader (KEY=VALUE, # comments). Values are passed to module processes, never logged.</summary>
public static class DotEnv
{
    public static Dictionary<string, string> Load(string path)
    {
        var result = new Dictionary<string, string>();
        if (!File.Exists(path)) return result;
        foreach (var raw in File.ReadAllLines(path))
        {
            var line = raw.Trim();
            if (line.Length == 0 || line.StartsWith('#')) continue;
            var eq = line.IndexOf('=');
            if (eq <= 0) continue;
            var value = line[(eq + 1)..].Trim().Trim('"', '\'');
            if (value.Length > 0) result[line[..eq].Trim()] = value;
        }
        return result;
    }

    /// <summary>
    /// Sets (or, for a null/empty value, removes) KEY in a .env file, keeping every other line (comments included).
    /// The value is never logged. Atomic: temp file + move.
    /// </summary>
    public static void Upsert(string path, string key, string? value)
    {
        var lines = File.Exists(path) ? File.ReadAllLines(path).ToList() : [];
        var idx = lines.FindIndex(l =>
        {
            var t = l.Trim();
            var eq = t.IndexOf('=');
            return !t.StartsWith('#') && eq > 0 && t[..eq].Trim() == key;
        });
        if (string.IsNullOrEmpty(value))
        {
            if (idx < 0) return;
            lines.RemoveAt(idx);
        }
        else if (idx >= 0) lines[idx] = $"{key}={value}";
        else lines.Add($"{key}={value}");
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path))!);
        var tmp = path + ".tmp";
        File.WriteAllLines(tmp, lines);
        File.Move(tmp, path, overwrite: true);
    }
}
