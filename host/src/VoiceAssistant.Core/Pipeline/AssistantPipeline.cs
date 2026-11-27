using VoiceAssistant.Core.Contracts;
using VoiceAssistant.Core.Mcp;
using VoiceAssistant.Core.Modules;
using VoiceAssistant.Core.Skills;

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
/// v1 conversation flow, entirely host-driven (modules never call each other, ARCHITECTURE §6):
/// wake → Voice listen.start → [Memory get_session + search + get_profile] → Personality persona.compose
/// → Brain complete → Voice speak; in the background Memory ingest ×2 (→ summarize_now → Brain complete
/// → Memory upsert_summary).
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
    /// <summary>A local timer fired (UI: tray notification / popup). The line is also added and spoken.</summary>
    public event Action<LocalTimer>? TimerFired;

    /// <summary>Timers started by the Brain's local timer skill (live in the host: modules idle-unload).</summary>
    public LocalTimers Timers { get; }

    public AssistantPipeline(ModuleManager modules, PipelineOptions? options = null, LocalTimers? timers = null)
    {
        _modules = modules;
        Options = options ?? new PipelineOptions();
        Timers = timers ?? new LocalTimers();
        Timers.Fired += OnTimerFired;
        _modules.Notification += OnModuleNotification;
    }

    private void OnTimerFired(LocalTimer t)
    {
        LineAdded?.Invoke(new ChatLine("assistant", t.FireText, DateTimeOffset.Now, "таймер"));
        TimerFired?.Invoke(t);
        if (Options.SpeakReplies) _ = SpeakAsync(t.FireText);
    }

    /// <summary>Apply actions returned by a local skill; may replace the spoken text (e.g. nothing to cancel).</summary>
    private string ApplySkillActions(LocalSkillInfo skill, string text)
    {
        foreach (var a in skill.Actions ?? [])
        {
            try
            {
                switch (a.Type)
                {
                    case SkillAction.TimerStart when a.Seconds is > 0 && !string.IsNullOrWhiteSpace(a.FireText):
                        Timers.Start(TimeSpan.FromSeconds(a.Seconds.Value), a.FireText!, a.Label, a.Id);
                        break;
                    case SkillAction.TimerCancel:
                        if (Timers.CancelAll() == 0 && !string.IsNullOrWhiteSpace(a.NoneText)) text = a.NoneText!;
                        break;
                }
            }
            catch (ArgumentException ex)
            {
                ErrorOccurred?.Invoke($"Навык {skill.Name}: {ex.Message}");
            }
        }
        return text;
    }

    private void SetState(AssistantState s)
    {
        if (_state == s) return;
        _state = s;
        StateChanged?.Invoke(s);
    }

    private void OnModuleNotification(string module, McpNotification n)
    {
        if (module != ModuleNames.Voice || !n.TryGetModuleEvent(out var ev, out var payload)) return;
        switch (ev)
        {
            case VoiceEvents.Wake:
                SetState(AssistantState.Listening);
                break;
            case VoiceEvents.Vad:
                var speech = payload.ValueKind == System.Text.Json.JsonValueKind.Object
                             && payload.TryGetProperty("state", out var st) && st.GetString() == "speech";
                SetState(speech ? AssistantState.Listening : AssistantState.Thinking);
                break;
            case VoiceEvents.TtsAudioStart:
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

            var context = await ComposeAsync(text, ct);
            var reply = await AskBrainAsync(context, ct);

            var spoken = reply.Text;
            if (reply.Skill is { } skill)
            {
                // Local skill (time, timer, calculator…): not stored in memory — it would only crowd
                // out real conversation and trigger summarization for nothing.
                spoken = ApplySkillActions(skill, reply.Text);
                var shown = spoken == reply.Text ? skill.Display ?? reply.Text : spoken;
                var meta = skill.Name switch
                {
                    "brain_not_configured" => "Мозги не настроены",
                    "brain_unavailable" => "Мозги недоступны",
                    _ => $"навык · {skill.Name}",
                };
                LineAdded?.Invoke(new ChatLine("assistant", shown, DateTimeOffset.Now, meta));
            }
            else
            {
                LineAdded?.Invoke(new ChatLine("assistant", reply.Text, DateTimeOffset.Now, $"{reply.Provider} · {reply.Model}"));
                _ = RememberAsync(text, reply.Text); // memory upkeep must not delay the answer
            }

            if (speak && Options.SpeakReplies && !string.IsNullOrWhiteSpace(spoken))
                await SpeakAsync(spoken, ct);
            SetState(AssistantState.Idle);
            return spoken;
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

    /// <summary>Spoken when the Brain module itself fails (cannot start, crashed, timed out).</summary>
    public const string BrainDownText = "Мозги сейчас не отвечают. Что случилось — написал во вкладке «Статус».";

    /// <summary>
    /// brain.complete; a module failure becomes an in-character reply (marked as skill brain_unavailable,
    /// so it is not remembered) and the technical reason goes to ErrorOccurred instead of the chat.
    /// "No keys" is handled inside the Brain module itself (provider "none", skill brain_not_configured).
    /// </summary>
    private async Task<BrainReply> AskBrainAsync(Composed context, CancellationToken ct)
    {
        try
        {
            return await _modules.CallAsync<BrainReply>(ModuleNames.Brain, BrainTools.Complete, new
            {
                messages = context.Messages,
                temperature = context.ChatOptions?.Temperature,
                max_tokens = context.ChatOptions?.MaxTokens,
            }, Options.ChatTimeout, ct);
        }
        catch (Exception ex) when (ex is not OperationCanceledException || !ct.IsCancellationRequested)
        {
            var why = ex is OperationCanceledException or TimeoutException ? "нет ответа (таймаут)" : ex.Message;
            ErrorOccurred?.Invoke($"Мозги: {why}");
            return new BrainReply(BrainDownText, "none", "", null,
                new LocalSkillInfo("brain_unavailable", BrainDownText, null));
        }
    }


    private sealed record Composed(List<ChatMessage> Messages, ChatOptions? ChatOptions);

    /// <summary>Memory reads are optional for a turn: on failure answer without them.</summary>
    private async Task<T?> TryMemoryAsync<T>(string what, Func<Task<T>> call)
    {
        try
        {
            return await call();
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            ErrorOccurred?.Invoke($"Память недоступна ({what}): {ex.Message}");
            return default;
        }
    }

    private async Task<Composed> ComposeAsync(string text, CancellationToken ct)
    {
        // TODO(Стыковщик): embedding.mode=external → first Brain embed([text]) and pass
        // query_embedding = { space, vector } to Memory search.
        var sessionTask = TryMemoryAsync("get_session", () => _modules.CallAsync<SessionResult>(ModuleNames.Memory,
            MemoryTools.GetSession, new { session_id = Options.SessionId }, Options.ToolTimeout, ct));
        var searchTask = TryMemoryAsync("search", () => _modules.CallAsync<SearchResult>(ModuleNames.Memory,
            MemoryTools.Search, new { query = text }, Options.ToolTimeout, ct));
        var profileTask = TryMemoryAsync("get_profile", () => _modules.CallAsync<System.Text.Json.JsonElement?>(
            ModuleNames.Memory, MemoryTools.GetProfile, null, Options.ToolTimeout, ct));
        await Task.WhenAll(sessionTask, searchTask, profileTask);
        var session = sessionTask.Result;
        var history = session?.Messages ?? [];
        try
        {
            var c = await _modules.CallAsync<ComposeResult>(ModuleNames.Personality, PersonalityTools.PersonaCompose, new
            {
                user_text = text,
                profile = profileTask.Result,
                memories = searchTask.Result?.Hits,
                summary = session?.Summary?.Text,
                history,
            }, Options.ToolTimeout, ct);
            if (c.Messages is { Count: > 0 } msgs) return new Composed(msgs, c.ChatOptions);
            return new Composed([new ChatMessage("system", c.System), .. history, new ChatMessage("user", text)], c.ChatOptions);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            // Degrade gracefully: answer without persona rather than not at all.
            ErrorOccurred?.Invoke($"Личность недоступна, отвечаю без персоны: {ex.Message}");
            return new Composed([.. history, new ChatMessage("user", text)], null);
        }
    }

    private async Task RememberAsync(string userText, string assistantText)
    {
        try
        {
            var ts = DateTimeOffset.UtcNow.ToString("o");
            await _modules.CallAsync<IngestResult>(ModuleNames.Memory, MemoryTools.Ingest,
                new { role = "user", text = userText, session_id = Options.SessionId, ts }, Options.ToolTimeout);
            var r = await _modules.CallAsync<IngestResult>(ModuleNames.Memory, MemoryTools.Ingest,
                new { role = "assistant", text = assistantText, session_id = Options.SessionId }, Options.ToolTimeout);
            if (r.NeedsSummary) await SummarizeAsync();
            // TODO(Стыковщик): embedding.mode=external → for r.EmbedRequests (and upsert_summary's):
            // Brain embed(texts) → Memory store_embeddings(items, space).
        }
        catch (Exception ex)
        {
            ErrorOccurred?.Invoke($"Память: {ex.Message}");
        }
    }

    /// <summary>§7.4: summarization is orchestrated by the host (Memory never calls the Brain).</summary>
    private async Task SummarizeAsync()
    {
        var req = await _modules.CallAsync<SummarizeNowResult>(ModuleNames.Memory, MemoryTools.SummarizeNow,
            new { session_id = Options.SessionId }, Options.ToolTimeout);
        if (!req.NeedsLlm || string.IsNullOrWhiteSpace(req.Prompt)) return;
        var s = await _modules.CallAsync<BrainReply>(ModuleNames.Brain, BrainTools.Complete, new
        {
            system = req.System,
            messages = new[] { new ChatMessage("user", req.Prompt!) },
            max_tokens = req.MaxTokens,
            temperature = 0.2,
        }, Options.ChatTimeout);
        if (s.Skill is not null) return; // not an LLM summary (local skill / Brain not configured): keep raw history
        await _modules.CallAsync<UpsertSummaryResult>(ModuleNames.Memory, MemoryTools.UpsertSummary, new
        {
            session_id = req.SessionId,
            text = s.Text,
            request_id = req.RequestId,
            covers_from = req.CoversFrom,
            covers_to = req.CoversTo,
        }, Options.ToolTimeout);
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
            _ = _modules.CallAsync(ModuleNames.Voice, VoiceTools.ListenStop, null, Options.ToolTimeout);
            SetState(AssistantState.Idle);
        }
    }

    private async Task<bool> ListenAndHandleAsync(bool waitForWake, CancellationToken ct)
    {
        try
        {
            if (!waitForWake) SetState(AssistantState.Listening);
            // §7: followup=false → wait for the wake word first (v1: inside the same voice process).
            var r = await _modules.CallAsync<ListenResult>(ModuleNames.Voice, VoiceTools.ListenStart, new
            {
                followup = !waitForWake,
                timeout_ms = (int?)null,
                max_utterance_ms = (int)Options.MaxUtterance.TotalMilliseconds,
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
        _modules.CallAsync(ModuleNames.Voice, VoiceTools.SpeakStop, null, Options.ToolTimeout);

    private void Fail(Exception ex)
    {
        ErrorOccurred?.Invoke(ex.Message);
        SetState(AssistantState.Error);
    }
}
