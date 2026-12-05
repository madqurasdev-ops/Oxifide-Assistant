using VoiceAssistant.Core.Mcp;
using VoiceAssistant.Core.Modules;

namespace VoiceAssistant.Core.Pipeline;

public enum FailureKind
{
    /// <summary>Transient: worth retrying (timeout, crash, network).</summary>
    Transient,
    /// <summary>Module venv / Python packages are missing: run the installer.</summary>
    NotInstalled,
    /// <summary>No API key for any LLM provider.</summary>
    NoKeys,
    /// <summary>No microphone / audio device.</summary>
    NoAudioDevice,
    /// <summary>Model file is missing (STT/TTS/wake).</summary>
    NoModel,
}

/// <summary>Turns technical module errors into short Russian messages for the owner (ARCHITECTURE §5.2: errors in UI).</summary>
public static class UserFacingErrors
{
    public const string NoKeysText =
        "Мозги не настроены: нет ни одного ключа. Впишите NVIDIA_API_KEY, GEMINI_API_KEY или OPENROUTER_API_KEY в файл .env " +
        "в папке Oxifide-Assistant и сохраните — модуль Мозгов перезапустится сам.";

    public static FailureKind Classify(Exception ex)
    {
        var m = ex.Message;
        if (ex is ModuleNotInstalledException) return FailureKind.NotInstalled;
        if (m.Contains("no available providers", StringComparison.OrdinalIgnoreCase)
            || m.Contains("set NVIDIA_API_KEY", StringComparison.OrdinalIgnoreCase)) return FailureKind.NoKeys;
        if (m.Contains("is not installed. Install", StringComparison.OrdinalIgnoreCase)
            || m.Contains("No module named", StringComparison.OrdinalIgnoreCase)) return FailureKind.NotInstalled;
        if (m.Contains("PortAudio", StringComparison.OrdinalIgnoreCase)
            || m.Contains("Error querying device", StringComparison.OrdinalIgnoreCase)
            || m.Contains("No input device", StringComparison.OrdinalIgnoreCase)
            || m.Contains("No output device", StringComparison.OrdinalIgnoreCase)
            || m.Contains("Invalid number of channels", StringComparison.OrdinalIgnoreCase)
            || m.Contains("Invalid device", StringComparison.OrdinalIgnoreCase)) return FailureKind.NoAudioDevice;
        if (m.Contains("not found", StringComparison.OrdinalIgnoreCase)
            && (m.Contains("voice", StringComparison.OrdinalIgnoreCase) || m.Contains("model", StringComparison.OrdinalIgnoreCase)
                || m.Contains(".onnx", StringComparison.OrdinalIgnoreCase))) return FailureKind.NoModel;
        if (m.Contains("wake.models is empty", StringComparison.OrdinalIgnoreCase)) return FailureKind.NoModel;
        return FailureKind.Transient;
    }

    /// <summary>Voice problems that retrying will not fix: switch to text mode.</summary>
    public static bool IsPermanent(FailureKind k) => k is FailureKind.NotInstalled or FailureKind.NoAudioDevice or FailureKind.NoModel;

    public static string Brain(Exception ex) => Classify(ex) switch
    {
        FailureKind.NoKeys => NoKeysText,
        FailureKind.NotInstalled => $"Мозги не установлены. {Tail(ex)}",
        _ when ex is TimeoutException or OperationCanceledException => "Мозги не ответили вовремя (таймаут). Попробуйте ещё раз.",
        _ => $"Мозги сейчас не отвечают: {ex.Message}",
    };

    public static string VoiceInput(Exception ex) => Classify(ex) switch
    {
        FailureKind.NotInstalled => $"Голосовой ввод недоступен — работаю в текстовом режиме. Не установлены пакеты голоса: {Tail(ex)}",
        FailureKind.NoAudioDevice => "Микрофон не найден — работаю в текстовом режиме. Подключите микрофон и включите прослушивание снова.",
        FailureKind.NoModel => $"Нет модели распознавания речи или слова активации — работаю в текстовом режиме. {Tail(ex)}",
        _ => $"Голос: {ex.Message}",
    };

    public static string VoiceOutput(Exception ex) => Classify(ex) switch
    {
        FailureKind.NotInstalled => $"Озвучка недоступна (не установлены пакеты TTS), отвечаю только текстом. {Tail(ex)}",
        FailureKind.NoAudioDevice => "Не найдено устройство вывода звука — отвечаю только текстом.",
        FailureKind.NoModel => $"Нет модели голоса (TTS) — отвечаю только текстом. {Tail(ex)}",
        _ => $"Голос (TTS): {ex.Message}",
    };

    private static string Tail(Exception ex) => ex.Message.Trim();
}
