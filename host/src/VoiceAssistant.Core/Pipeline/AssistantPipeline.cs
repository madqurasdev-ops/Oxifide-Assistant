using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Mcp;
using VoiceAssistant.Core.Modules;

namespace VoiceAssistant.Core.Pipeline;

public enum AssistantState { Idle, Listening, Thinking, Speaking, Error }

public sealed record ChatLine(string Role, string Text, DateTimeOffset At, string? Meta = null);

public sealed class PipelineOptions
{
    public string SessionId { get; set; } = "default";
    public bool SpeakReplies { get; set; } = true;
    public bool WakeWordEnabled { get; set; } = true;
    public TimeSpan ChatTimeout { get; set; } = TimeSpan.FromSeconds(90);
    public TimeSpan ToolTimeout { get; set; } = TimeSpan.FromSeconds(30);
    public TimeSpan SpeakTimeout { get; set; } = TimeSpan.FromMinutes(3);
    public TimeSpan MaxUtterance { get; set; } = TimeSpan.FromSeconds(15);
}

/// <summary>
/// v1 conversation flow, entirely host-driven (modules never call each other):
/// wake → STT (Voice.listen) → Personality.build_context → Brain.chat → Personality.remember
/// (→ Brain.summarize → Personality.apply_summary) → Voice.speak.
/// </summary>
public sealed class AssistantPipeline
{
    private readonly ModuleManager _modules;
    private readonly SemaphoreSlim _turnGate = new(1, 1);
    private AssistantState _state = AssistantState.Idle;

    public PipelineOptions Options { get; }
    public AssistantState State => _state;

    public event Action<AssistantState>? StateChanged;
    public event Action<ChatLine>? LineAdded;
    public event Action<string>? ErrorOccurred;

    public AssistantPipeline(ModuleManager modules, PipelineOptions? options = null)
    {
        _modules = modules;
        Options = options ?? new PipelineOptions();
        _modules.Notification += OnModuleNotification;
    }

    private void SetState(AssistantState s)
    {
        if (_state == s) return;
        _state = s;
        StateChanged?.Invoke(s);
    }

    private void OnModuleNotification(string module, McpNotification n)
    {
        if (module != ModuleNames.Voice || !n.TryGetModuleEvent(out var ev, out _)) return;
        switch (ev)
        {
            case VoiceEvents.WakeDetected:
            case VoiceEvents.SpeechStarted:
                SetState(AssistantState.Listening);
                break;
            case VoiceEvents.SpeechEnded:
                SetState(AssistantState.Thinking);
                break;
            case VoiceEvents.SpeakingStarted:
                SetState(AssistantState.Speaking);
                break;
        }
    }

    /// <summary>One text turn. Returns the assistant reply (or null on failure).</summary>
    public async Task<string?> HandleUserTextAsync(string text, bool speak, CancellationToken ct = default)
    {
        text = text.Trim();
        if (text.Length == 0) return null;
        await _turnGate.WaitAsync(ct);
        try
        {
            LineAdded?.Invoke(new ChatLine("user", text, DateTimeOffset.Now));
            SetState(AssistantState.Thinking);

            var context = await BuildContextAsync(text, ct);
            var reply = await _modules.CallAsync<ChatResult>(ModuleNames.Brain, BrainTools.Chat, new
            {
                messages = context.Messages,
                temperature = context.ChatOptions?.Temperature,
                max_tokens = context.ChatOptions?.MaxTokens,
            }, Options.ChatTimeout, ct);

            LineAdded?.Invoke(new ChatLine("assistant", reply.Text, DateTimeOffset.Now, $"{reply.Provider} · {reply.Model}"));
            _ = RememberAsync(text, reply.Text); // memory upkeep must not delay the answer

            if (speak && Options.SpeakReplies && !string.IsNullOrWhiteSpace(reply.Text))
                await SpeakAsync(reply.Text, ct);
            SetState(AssistantState.Idle);
            return reply.Text;
        }
        catch (OperationCanceledException)
        {
            SetState(AssistantState.Idle);
            return null;
        }
        catch (Exception ex)
        {
            Fail(ex);
            return null;
        }
        finally
        {
            _turnGate.Release();
        }
    }

    private async Task<BuildContextResult> BuildContextAsync(string text, CancellationToken ct)
    {
        try
        {
            // TODO(Стыковщик): embedding.mode=external → first Brain.embed([text]) and pass
            // query_embedding = { space, vector } here.
            return await _modules.CallAsync<BuildContextResult>(ModuleNames.Personality, PersonalityTools.BuildContext,
                new { user_text = text, session_id = Options.SessionId }, Options.ToolTimeout, ct);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            // Degrade gracefully: answer without persona/memory rather than not at all.
            ErrorOccurred?.Invoke($"Личность недоступна, отвечаю без контекста: {ex.Message}");
            return new BuildContextResult([new ChatMessage("user", text)], null);
        }
    }

    private async Task RememberAsync(string userText, string assistantText)
    {
        try
        {
            var r = await _modules.CallAsync<RememberResult>(ModuleNames.Personality, PersonalityTools.Remember,
                new { user_text = userText, assistant_text = assistantText, session_id = Options.SessionId },
                Options.ToolTimeout);
            if (r.SummarizeRequest is { } req)
            {
                var s = await _modules.CallAsync<SummarizeResult>(ModuleNames.Brain, BrainTools.Summarize, new
                {
                    messages = req.Messages,
                    instruction = req.Instruction,
                    max_words = req.MaxWords,
                    language = req.Language,
                }, Options.ChatTimeout);
                await _modules.CallAsync(ModuleNames.Personality, PersonalityTools.ApplySummary,
                    new { request_id = req.RequestId, summary = s.Summary }, Options.ToolTimeout);
            }
            // TODO(Стыковщик): embedding.mode=external → for r.EmbedRequests (and apply_summary's):
            // Brain.embed(texts) → Personality.store_embeddings(items, space).
        }
        catch (Exception ex)
        {
            ErrorOccurred?.Invoke($"Память: {ex.Message}");
        }
    }

    public async Task SpeakAsync(string text, CancellationToken ct = default)
    {
        try
        {
            SetState(AssistantState.Speaking);
            await _modules.CallAsync<SpeakResult>(ModuleNames.Voice, VoiceTools.Speak, new { text }, Options.SpeakTimeout, ct);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            ErrorOccurred?.Invoke($"Голос (TTS): {ex.Message}");
        }
    }

    /// <summary>Push-to-talk: record one utterance now (no wake word) and answer it.</summary>
    public Task<bool> ListenOnceAsync(CancellationToken ct = default) => ListenAndHandleAsync(false, ct);

    /// <summary>Always-on loop: wait for the wake word, answer, repeat. Keeps the Voice module alive while running.</summary>
    public async Task RunWakeLoopAsync(CancellationToken ct)
    {
        _modules.SetKeepAlive(ModuleNames.Voice, true);
        try
        {
            var failures = 0;
            while (!ct.IsCancellationRequested)
            {
                var ok = await ListenAndHandleAsync(true, ct);
                failures = ok ? 0 : failures + 1;
                if (failures > 0) await Task.Delay(TimeSpan.FromSeconds(Math.Min(30, 2 * failures)), ct);
            }
        }
        catch (OperationCanceledException) { }
        finally
        {
            _modules.SetKeepAlive(ModuleNames.Voice, false);
            _ = _modules.CallAsync(ModuleNames.Voice, VoiceTools.CancelListen, null, Options.ToolTimeout);
            SetState(AssistantState.Idle);
        }
    }

    private async Task<bool> ListenAndHandleAsync(bool waitForWake, CancellationToken ct)
    {
        try
        {
            if (!waitForWake) SetState(AssistantState.Listening);
            var r = await _modules.CallAsync<ListenResult>(ModuleNames.Voice, VoiceTools.Listen, new
            {
                wait_for_wake = waitForWake,
                wake_timeout_s = (double?)null,
                max_utterance_s = Options.MaxUtterance.TotalSeconds,
            }, timeout: null, ct);
            if (r.Status == "ok" && !string.IsNullOrWhiteSpace(r.Text))
                await HandleUserTextAsync(r.Text!, speak: true, ct);
            else
                SetState(AssistantState.Idle);
            return true;
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception ex)
        {
            Fail(ex);
            return false;
        }
    }

    public Task StopSpeakingAsync() =>
        _modules.CallAsync(ModuleNames.Voice, VoiceTools.StopSpeaking, null, Options.ToolTimeout);

    private void Fail(Exception ex)
    {
        ErrorOccurred?.Invoke(ex.Message);
        SetState(AssistantState.Error);
    }
}
