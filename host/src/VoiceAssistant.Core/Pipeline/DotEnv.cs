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
}
