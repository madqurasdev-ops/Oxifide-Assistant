using System.Text.Json;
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
    /// <summary>Send <see cref="AssistantPipeline.Tools"/> to brain.complete (function calling). Off until the Brain
    /// supports `tools` (brain.json: complete.tools is still rejected by va_brain v1).</summary>
    public bool EnableToolCalling { get; set; }
    public int MaxToolRounds { get; set; } = 3;
    /// <summary>Pause the music (music module, DotyFi) while the assistant speaks and resume it afterwards. Only when the
    /// music module is already running (the user used it recently) and the check is fast; never starts the module.</summary>
    public bool DuckMusic { get; set; } = true;
    public TimeSpan MusicDuckTimeout { get; set; } = TimeSpan.FromSeconds(1.5);
    /// <summary>Music integration on (Settings «Музыка → Включить»): a spoken turn starts the music module in the background
    /// (on demand, it idle-unloads after modules.json idleTimeoutSeconds) so ducking can pause the player before speech.</summary>
    public bool PrewarmMusic { get; set; }
    /// <summary>Delay before re-arming the wake process after a start/arm failure.</summary>
    public TimeSpan WakeRetry { get; set; } = TimeSpan.FromSeconds(5);
}

/// <summary>
/// v1 conversation flow, entirely host-driven (modules never call each other, ARCHITECTURE §6):
/// wake → Voice listen.start (waits for the wake word, records, transcribes) → [Memory get_session + search + get_profile]
/// → Personality persona.compose → Brain complete (+ optional tool calls via <see cref="ToolBridge"/>) → Voice speak;
/// in the background Memory ingest ×2 (→ summarize_now → Brain complete → Memory upsert_summary).
/// Text typed in the UI takes the same path without Voice. Every module is optional for the host: failures become
/// messages in the UI (and a short spoken phrase), never a host crash.
/// </summary>
public sealed class AssistantPipeline
{
    private readonly ModuleManager _modules;
    private readonly SemaphoreSlim _turnGate = new(1, 1);
    private readonly object _turnLock = new();
    private CancellationTokenSource? _turnCts;
    private string? _brainRequestId;
    private volatile string? _voiceOutputProblem;
    private AssistantState _state = AssistantState.Idle;
    private CancellationTokenSource? _wakeRetryCts;
    private int _wakeBusy;
    private int _wakeFailures;

    public PipelineOptions Options { get; }
    public AssistantState State => _state;
    /// <summary>The host asked the voice-wake process to stay armed (KeepAlive is also set on the slot).</summary>
    public bool WakeActive { get; private set; }
    /// <summary>True when modules.json lists the secondary voice-wake process.</summary>
    public bool UsesWakeProcess => _modules.IsRegistered(WakeModule.Name);
    /// <summary>Host-side tools the Brain may call (e.g. music.* once modules/music is registered).</summary>
    public ToolBridge Tools { get; }

    public event Action<AssistantState>? StateChanged;
    public event Action<ChatLine>? LineAdded;
    public event Action<string>? ErrorOccurred;
    /// <summary>Voice input cannot work (no packages / no microphone / no model): UI switches to text mode.</summary>
    public event Action<string>? VoiceInputUnavailable;
    /// <summary>Technical messages for the host log only (not shown in the chat).</summary>
    public event Action<string>? Diagnostic;
    /// <summary>A completed turn (user text, reply) — for tests and diagnostics.</summary>
    public event Action<string, string>? TurnCompleted;
    /// <summary>
    /// The wake loop cannot open the microphone (no input device): not an error and not a mute. Raised with true on the
    /// first such failure and with false once listening works again (the loop retries every few seconds).
    /// Primary signal: voice/error {code: no_microphone} (voice.json) or that code/PortAudio text in the listen.start error;
    /// <see cref="LooksLikeNoMicrophone"/> and the repeated-hidden-failure heuristic remain as a fallback for older modules.
    /// </summary>
    public event Action<bool>? MicUnavailableChanged;
    public bool MicUnavailable { get; private set; }
    /// <summary>Every voice notification (data.event, payload clone), for UI-side status that is not part of the turn logic (e.g. voice/tts_fallback).</summary>
    public event Action<string, JsonElement>? VoiceEvent;
    /// <summary>A local timer fired (UI: tray notification / popup). The line is also added and spoken.</summary>
    public event Action<LocalTimer>? TimerFired;

    /// <summary>Timers started by the Brain's local timer skill (live in the host: modules idle-unload).</summary>
    public LocalTimers Timers { get; }

    public AssistantPipeline(ModuleManager modules, PipelineOptions? options = null, LocalTimers? timers = null,
        ToolBridge? tools = null)
    {
        _modules = modules;
        Options = options ?? new PipelineOptions();
        Tools = tools ?? new ToolBridge(modules);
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
        if (!n.TryGetModuleEvent(out var ev, out var payload)) return;
        if (module == WakeModule.Name)
        {
            VoiceEvent?.Invoke(ev, payload.ValueKind == JsonValueKind.Undefined ? payload : payload.Clone());
            OnWakeEvent(ev, payload);
            return;
        }
        if (module != ModuleNames.Voice) return;
        VoiceEvent?.Invoke(ev, payload.ValueKind == JsonValueKind.Undefined ? payload : payload.Clone());
        switch (ev)
        {
            case VoiceEvents.Error when payload.ValueKind == JsonValueKind.Object
                                    && payload.TryGetProperty("code", out var code)
                                    && LooksLikeNoMicrophone(code.GetString()):
                SetMicUnavailable(true);
                break;
            case VoiceEvents.Wake:
                SetState(AssistantState.Listening);
                PrewarmTts();
                break;
            case VoiceEvents.Vad:
                var speech = payload.ValueKind == JsonValueKind.Object
                             && payload.TryGetProperty("state", out var st) && st.GetString() == "speech";
                SetState(speech ? AssistantState.Listening : AssistantState.Thinking);
                break;
            case VoiceEvents.TtsAudioStart:
                SetState(AssistantState.Speaking);
                break;
        }
    }

    /// <summary>Arm the voice-wake process when settings and the registry allow it. No-op without voice-wake
    /// (the UI then starts <see cref="RunWakeLoopAsync"/>).</summary>
    public Task StartAsync(CancellationToken ct = default)
    {
        if (!Options.WakeWordEnabled || !UsesWakeProcess) return Task.CompletedTask;
        return SetWakeEnabledAsync(true, ct);
    }

    /// <summary>Enable or disable the always-on wake process. Idempotent; disabling clears KeepAlive so the
    /// supervisor may idle-unload the process.</summary>
    public async Task SetWakeEnabledAsync(bool enabled, CancellationToken ct = default)
    {
        Options.WakeWordEnabled = enabled;
        if (!UsesWakeProcess)
        {
            WakeActive = false;
            return;
        }
        _wakeRetryCts?.Cancel();
        if (!enabled)
        {
            WakeActive = false;
            try
            {
                await _modules.CallAsync(WakeModule.Name, WakeModule.SetEnabled, new { enabled = false },
                    Options.ToolTimeout, ct).ConfigureAwait(false);
            }
            catch (Exception ex)
            {
                Diagnostic?.Invoke($"wake.set_enabled(false): {ex.Message}");
            }
            _modules.SetKeepAlive(WakeModule.Name, false);
            return;
        }

        WakeActive = true;
        _modules.SetKeepAlive(WakeModule.Name, true);
        try
        {
            await _modules.CallAsync(WakeModule.Name, WakeModule.SetEnabled, new { enabled = true },
                Options.ToolTimeout, ct).ConfigureAwait(false);
            _wakeFailures = 0;
            SetMicUnavailable(false);
        }
        catch (Exception ex)
        {
            if (LooksLikeNoMicrophone(ex.Message))
            {
                SetMicUnavailable(true);
                ScheduleWakeRetry("микрофон недоступен");
            }
            else
                ScheduleWakeRetry(ex.Message);
        }
    }

    public async Task ArmWakeAsync(CancellationToken ct = default)
    {
        if (!WakeActive || !UsesWakeProcess) return;
        try
        {
            await _modules.CallAsync(WakeModule.Name, WakeModule.SetEnabled, new { enabled = true },
                Options.ToolTimeout, ct).ConfigureAwait(false);
            SetMicUnavailable(false);
            _wakeFailures = 0;
        }
        catch (Exception ex)
        {
            if (LooksLikeNoMicrophone(ex.Message)) SetMicUnavailable(true);
            ScheduleWakeRetry(ex.Message);
        }
    }

    private void ScheduleWakeRetry(string reason)
    {
        if (!WakeActive) return;
        if (Interlocked.Increment(ref _wakeFailures) == 1)
            ErrorOccurred?.Invoke($"Не удалось запустить wake-word: {reason}");
        _wakeRetryCts?.Cancel();
        var cts = new CancellationTokenSource();
        _wakeRetryCts = cts;
        _ = Task.Run(async () =>
        {
            try
            {
                await Task.Delay(Options.WakeRetry, cts.Token).ConfigureAwait(false);
                if (WakeActive) await ArmWakeAsync(cts.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException) { }
        });
    }

    private void OnWakeEvent(string ev, JsonElement payload)
    {
        if (ev == VoiceEvents.Error && payload.ValueKind == JsonValueKind.Object
            && payload.TryGetProperty("code", out var code)
            && LooksLikeNoMicrophone(code.GetString()))
        {
            SetMicUnavailable(true);
            ScheduleWakeRetry("микрофон недоступен");
            return;
        }
        if (ev == VoiceEvents.Wake)
        {
            SetState(AssistantState.Listening);
            PrewarmTts();
            PrewarmMusic();
            return;
        }
        if (ev != VoiceEvents.Vad || payload.ValueKind != JsonValueKind.Object) return;
        var vad = payload.TryGetProperty("state", out var st) ? st.GetString() : null;
        if (vad == "speech")
        {
            SetState(AssistantState.Listening);
            return;
        }
        if (vad != "silence") return;
        var utteranceId = payload.TryGetProperty("utterance_id", out var id) ? id.GetString() : null;
        if (string.IsNullOrWhiteSpace(utteranceId)) return;
        SetState(AssistantState.Thinking);
        _ = HandleWakeUtteranceAsync(utteranceId);
    }

    /// <summary>STT on the heavy voice process by utterance_id (audio stays in the module; no raw PCM over MCP),
    /// then the usual turn. Re-arms wake afterwards.</summary>
    private async Task HandleWakeUtteranceAsync(string utteranceId)
    {
        if (Interlocked.CompareExchange(ref _wakeBusy, 1, 0) != 0) return;
        try
        {
            var result = await _modules.CallAsync<TranscribeResult>(
                ModuleNames.Voice, VoiceTools.Transcribe, new { utterance_id = utteranceId },
                Options.ChatTimeout).ConfigureAwait(false);
            var text = result.Text?.Trim() ?? "";
            if (text.Length == 0) return;
            await HandleUserTextAsync(text, Options.SpeakReplies).ConfigureAwait(false);
        }
        catch (Exception ex)
        {
            ErrorOccurred?.Invoke($"Распознать речь не удалось: {ex.Message}");
            SetState(AssistantState.Idle);
        }
        finally
        {
            Interlocked.Exchange(ref _wakeBusy, 0);
            try { await ArmWakeAsync().ConfigureAwait(false); }
            catch (Exception ex) { Diagnostic?.Invoke($"перевзвод wake: {ex.Message}"); }
        }
    }

    /// <summary>One turn (typed text or a transcript). Returns the text shown/spoken to the user, or null if cancelled.</summary>
    public async Task<string?> HandleUserTextAsync(string text, bool speak, CancellationToken ct = default)
    {
        text = text.Trim();
        if (text.Length == 0) return null;
        await _turnGate.WaitAsync(ct);
        using var turn = CancellationTokenSource.CreateLinkedTokenSource(ct);
        lock (_turnLock) _turnCts = turn;
        var tct = turn.Token;
        try
        {
            LineAdded?.Invoke(new ChatLine("user", text, DateTimeOffset.Now));
            SetState(AssistantState.Thinking);
            if (speak && Options.SpeakReplies)
            {
                PrewarmTts();
                PrewarmMusic();
            }

            var context = await ComposeAsync(text, tct);
            var answer = await AskBrainAsync(context, tct);
            var spoken = answer.Text;
            var shown = answer.Text;
            if (answer.Skill is { } skill)
            {
                // Local skill (time, timer, calculator…): actions run in the host; UI shows digits (display), TTS words.
                spoken = ApplySkillActions(skill, answer.Text);
                shown = spoken == answer.Text ? skill.Display ?? answer.Text : spoken;
            }
            LineAdded?.Invoke(new ChatLine("assistant", shown, DateTimeOffset.Now, answer.Meta));
            if (answer.Remember)
                _ = RememberAsync(text, answer.Text); // memory upkeep must not delay the answer

            if (speak && Options.SpeakReplies && !string.IsNullOrWhiteSpace(spoken))
                await SpeakAsync(spoken, tct);
            SetState(AssistantState.Idle);
            TurnCompleted?.Invoke(text, spoken);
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
            lock (_turnLock) _turnCts = null;
            _turnGate.Release();
        }
    }

    private sealed record Composed(List<ChatMessage> Messages, ChatOptions? ChatOptions);

    /// <param name="Remember">false for replies that are not conversation (no keys, Brain down, local skills).</param>
    /// <param name="Skill">brain.complete <c>skill</c> (local skill without LLM): display text and host actions.</param>
    private sealed record Answer(string Text, string? Meta, bool Remember, LocalSkillInfo? Skill = null);

    /// <summary>Spoken when the Brain module itself fails (crashed, timed out); the reason goes to ErrorOccurred.</summary>
    public const string BrainDownText = "Мозги сейчас не отвечают. Что случилось — написал во вкладке «Статус».";

    /// <summary>
    /// brain.complete with degradation: no keys / Brain not installed / Brain down → a clear phrase in the chat (spoken
    /// too) + the technical reason in ErrorOccurred; never an exception. Results with finish_reason no_provider or
    /// local_skill (va_brain with local skills / Ollama) are shown but not stored in memory.
    /// </summary>
    private async Task<Answer> AskBrainAsync(Composed context, CancellationToken ct)
    {
        var messages = context.Messages.Cast<object>().ToList();
        var tools = Options.EnableToolCalling && Tools.Count > 0 ? Tools.Specs() : null;
        try
        {
            for (var round = 0; ; round++)
            {
                var rid = Guid.NewGuid().ToString("N");
                lock (_turnLock) _brainRequestId = rid;
                var raw = await _modules.CallAsync(ModuleNames.Brain, BrainTools.Complete, new
                {
                    messages,
                    temperature = context.ChatOptions?.Temperature,
                    max_tokens = context.ChatOptions?.MaxTokens,
                    request_id = rid,
                    tools,
                }, Options.ChatTimeout, ct);
                var reply = raw.As<CompleteResult>();
                var skillReply = raw.As<BrainReply>();
                var calls = ToolBridge.ParseToolCalls(raw);
                if (tools != null && calls.Count > 0 && round < Options.MaxToolRounds)
                {
                    messages.Add(new ChatMessage("assistant", reply.Text ?? ""));
                    foreach (var call in calls)
                        messages.Add(await Tools.InvokeAsync(call, Options.ToolTimeout, ct));
                    continue;
                }
                if (skillReply.Skill is { } skill)
                {
                    // va_brain with local skills marks skill replies (incl. brain_not_configured); never remembered.
                    var meta = skill.Name switch
                    {
                        "brain_not_configured" => "Мозги не настроены",
                        "brain_unavailable" => "Мозги недоступны",
                        _ => $"навык · {skill.Name}",
                    };
                    return new Answer(reply.Text, meta, false, skill);
                }
                return reply.FinishReason switch
                {
                    "no_provider" => new Answer(reply.Text, "Мозги не настроены", false),
                    "local_skill" => new Answer(reply.Text, $"навык · {reply.Model}", false),
                    _ => new Answer(reply.Text, $"{reply.Provider} · {reply.Model}", true),
                };
            }
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception ex)
        {
            var kind = UserFacingErrors.Classify(ex);
            if (kind != FailureKind.NoKeys)
            {
                var why = ex is OperationCanceledException or TimeoutException ? "нет ответа (таймаут)" : McpToolResult.CleanError(ex.Message);
                ErrorOccurred?.Invoke($"Мозги: {why}");
            }
            // No keys / not installed: actionable text in the chat. Anything else: the in-character phrase (host-ui-v3).
            var text = kind is FailureKind.NoKeys or FailureKind.NotInstalled ? UserFacingErrors.Brain(ex) : BrainDownText;
            return new Answer(text, kind == FailureKind.NoKeys ? "Мозги не настроены" : "Мозги недоступны", false);
        }
        finally
        {
            lock (_turnLock) _brainRequestId = null;
        }
    }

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
        // TODO(Стыковщик, v2): embedding.mode=external → first Brain embed([text]) and pass
        // query_embedding = { space, vector } to Memory search. v1 uses local-hash inside Memory.
        var sessionTask = TryMemoryAsync("get_session", () => _modules.CallAsync<SessionResult>(ModuleNames.Memory,
            MemoryTools.GetSession, new { session_id = Options.SessionId }, Options.ToolTimeout, ct));
        var searchTask = TryMemoryAsync("search", () => _modules.CallAsync<SearchResult>(ModuleNames.Memory,
            MemoryTools.Search, new { query = text }, Options.ToolTimeout, ct));
        var profileTask = TryMemoryAsync("get_profile", () => _modules.CallAsync<JsonElement?>(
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

    /// <summary>Background tasks of the last turn (memory ingest/summary) — awaited by tests and on shutdown.</summary>
    public Task PendingMemoryWork { get; private set; } = Task.CompletedTask;

    private Task RememberAsync(string userText, string assistantText)
    {
        var task = RememberCoreAsync(userText, assistantText);
        PendingMemoryWork = task;
        return task;
    }

    private async Task RememberCoreAsync(string userText, string assistantText)
    {
        try
        {
            var ts = DateTimeOffset.UtcNow.ToString("o");
            await _modules.CallAsync<IngestResult>(ModuleNames.Memory, MemoryTools.Ingest,
                new { role = "user", text = userText, session_id = Options.SessionId, ts }, Options.ToolTimeout);
            var r = await _modules.CallAsync<IngestResult>(ModuleNames.Memory, MemoryTools.Ingest,
                new { role = "assistant", text = assistantText, session_id = Options.SessionId }, Options.ToolTimeout);
            if (r.NeedsSummary) await SummarizeAsync();
            // TODO(Стыковщик, v2): embedding.mode=external → for r.EmbedRequests (and upsert_summary's):
            // Brain embed(texts) → Memory store_embeddings(items, space).
        }
        catch (Exception ex)
        {
            ErrorOccurred?.Invoke($"Память: {ex.Message}");
        }
    }

    /// <summary>§7.4: summarization is orchestrated by the host (Memory never calls the Brain).</summary>
    public async Task SummarizeAsync(bool force = false)
    {
        var req = await _modules.CallAsync<SummarizeNowResult>(ModuleNames.Memory, MemoryTools.SummarizeNow,
            new { session_id = Options.SessionId, force }, Options.ToolTimeout);
        if (!req.NeedsLlm || string.IsNullOrWhiteSpace(req.Prompt)) return;
        var raw = await _modules.CallAsync(ModuleNames.Brain, BrainTools.Complete, new
        {
            system = req.System,
            messages = new[] { new ChatMessage("user", req.Prompt!) },
            max_tokens = req.MaxTokens,
            temperature = 0.2,
        }, Options.ChatTimeout);
        var s = raw.As<CompleteResult>();
        // Not an LLM summary (no keys / local skill): keep the raw history, Memory will ask again later.
        if (s.FinishReason is "no_provider" or "local_skill") return;
        if (raw.As<BrainReply>().Skill is not null) return; // local skill / Brain not configured
        await _modules.CallAsync<UpsertSummaryResult>(ModuleNames.Memory, MemoryTools.UpsertSummary, new
        {
            session_id = req.SessionId,
            text = s.Text,
            request_id = req.RequestId,
            covers_from = req.CoversFrom,
            covers_to = req.CoversTo,
        }, Options.ToolTimeout);
    }

    /// <summary>Speak; a permanent TTS problem (no packages/model/device) is reported once, then replies stay text-only
    /// until <see cref="ResetVoiceOutput"/>.</summary>
    public async Task SpeakAsync(string text, CancellationToken ct = default)
    {
        if (_voiceOutputProblem != null) return;
        var ducked = await DuckMusicAsync();
        try
        {
            SetState(AssistantState.Speaking);
            await _modules.CallAsync<SpeakResult>(ModuleNames.Voice, VoiceTools.Speak, new { text }, Options.SpeakTimeout, ct);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            var msg = UserFacingErrors.VoiceOutput(ex);
            if (UserFacingErrors.IsPermanent(UserFacingErrors.Classify(ex))) _voiceOutputProblem = msg;
            ErrorOccurred?.Invoke(msg);
        }
        finally
        {
            if (ducked) await ResumeMusicAsync();
        }
    }

    /// <summary>music.now_playing → "playing" → music.pause. Best effort within <see cref="PipelineOptions.MusicDuckTimeout"/>;
    /// returns true only if we paused something that must be resumed.</summary>
    private async Task<bool> DuckMusicAsync()
    {
        if (!Options.DuckMusic || !_modules.IsRegistered(ModuleNames.Music)) return false;
        if (_musicPrewarm is { IsCompleted: false } warming) // started at the turn start: give it the duck budget
            await Task.WhenAny(warming, Task.Delay(Options.MusicDuckTimeout));
        if (!IsRunning(ModuleNames.Music))
        {
            Diagnostic?.Invoke("music duck: skip (music not running)");
            return false;
        }
        try
        {
            using var cts = new CancellationTokenSource(Options.MusicDuckTimeout);
            var np = await _modules.CallAsync(ModuleNames.Music, MusicTools.NowPlaying, null, Options.MusicDuckTimeout, cts.Token);
            if (np.IsError || np.As<JsonElement>() is not { ValueKind: JsonValueKind.Object } o
                || !o.TryGetProperty("status", out var st) || st.GetString() != "playing")
            {
                Diagnostic?.Invoke("music duck: skip (not playing)");
                return false;
            }
            var paused = await _modules.CallAsync(ModuleNames.Music, MusicTools.Pause, null, Options.MusicDuckTimeout, cts.Token);
            // Backends differ: smtc/keys answer {accepted, status}, stub {status}; failures are {ok:false, supported:false|true, error}.
            var done = paused.As<JsonElement>() is { ValueKind: JsonValueKind.Object } p && !paused.IsError
                       && !(p.TryGetProperty("ok", out var ok) && ok.ValueKind == JsonValueKind.False)
                       && (p.TryGetProperty("accepted", out var acc)
                           ? acc.ValueKind == JsonValueKind.True
                           : p.TryGetProperty("status", out var ps) && ps.GetString() == "paused");
            Diagnostic?.Invoke(done ? "music duck: pause" : "music duck: pause not accepted");
            return done;
        }
        catch (Exception ex)
        {
            Diagnostic?.Invoke($"music duck skipped: {ex.Message}");
            return false;
        }
    }

    private Task? _musicPrewarm;

    /// <summary>Start the music module (no tool call, so its idle timer runs from now) when the integration is on.</summary>
    public void PrewarmMusic()
    {
        if (!Options.PrewarmMusic || !Options.DuckMusic || !_modules.IsRegistered(ModuleNames.Music)
            || !_modules.IsInstalled(ModuleNames.Music) || IsRunning(ModuleNames.Music)) return;
        if (_musicPrewarm is { IsCompleted: false }) return;
        _musicPrewarm = Task.Run(async () =>
        {
            try
            {
                await _modules.GetClientAsync(ModuleNames.Music);
                Diagnostic?.Invoke("music: started on demand (spoken turn)");
            }
            catch (Exception ex)
            {
                Diagnostic?.Invoke($"music: start failed: {ex.Message}");
            }
        });
    }

    private async Task ResumeMusicAsync()
    {
        try
        {
            await _modules.CallAsync(ModuleNames.Music, MusicTools.Play, new { }, Options.ToolTimeout);
            Diagnostic?.Invoke("music duck: resume");
        }
        catch (Exception ex)
        {
            Diagnostic?.Invoke($"music resume failed: {ex.Message}");
        }
    }

    private int _prewarmRunning;
    private volatile bool _prewarmUnsupported;

    /// <summary>
    /// Non-blocking voice models.preload(["tts"]) at the start of a dialog (wake / push-to-talk / a spoken text turn):
    /// a cloning TTS (XTTS-v2) needs 15–25 s to load and the Voice module answers with Piper until it is ready, so the
    /// load overlaps with STT + Brain. Errors are only logged (speak reports real TTS problems); a Voice without
    /// models.preload (older module) disables further attempts.
    /// </summary>
    public void PrewarmTts()
    {
        if (_prewarmUnsupported || _voiceOutputProblem != null || !Options.SpeakReplies
            || !_modules.IsRegistered(ModuleNames.Voice) || !_modules.IsInstalled(ModuleNames.Voice)) return;
        if (Interlocked.Exchange(ref _prewarmRunning, 1) == 1) return;
        _ = Task.Run(async () =>
        {
            try
            {
                var r = await _modules.CallAsync(ModuleNames.Voice, VoiceTools.ModelsPreload,
                    new { components = new[] { "tts" } }, TimeSpan.FromMinutes(2));
                if (r.IsError)
                {
                    if (r.Text.Contains("Unknown tool", StringComparison.OrdinalIgnoreCase)) _prewarmUnsupported = true;
                    Diagnostic?.Invoke($"voice models.preload(tts): {McpToolResult.CleanError(r.Text)}");
                }
            }
            catch (McpRpcException ex) when (ex.Code == -32601 || ex.Message.Contains("Unknown tool", StringComparison.OrdinalIgnoreCase))
            {
                _prewarmUnsupported = true;
            }
            catch (Exception ex)
            {
                Diagnostic?.Invoke($"voice models.preload(tts) failed: {ex.Message}");
            }
            finally
            {
                Interlocked.Exchange(ref _prewarmRunning, 0);
            }
        });
    }

    /// <summary>Try TTS again after the owner fixed the setup (e.g. toggled "speak replies").</summary>
    public void ResetVoiceOutput() => _voiceOutputProblem = null;

    public string? VoiceOutputProblem => _voiceOutputProblem;

    /// <summary>Push-to-talk: record one utterance now (no wake word) and answer it.</summary>
    public Task<bool> ListenOnceAsync(CancellationToken ct = default) => ListenAndHandleAsync(false, ct);

    /// <summary>
    /// Always-on loop: wait for the wake word, answer, repeat. Voice is KeepAlive while the loop runs (not idle-stopped,
    /// restarted by the supervisor after a crash); transient errors back off 2…30 s; permanent ones (no packages,
    /// microphone or model) stop the loop and raise <see cref="VoiceInputUnavailable"/> → text mode.
    /// </summary>
    public async Task RunWakeLoopAsync(CancellationToken ct)
    {
        _modules.SetKeepAlive(ModuleNames.Voice, true);
        try
        {
            var failures = 0;
            while (!ct.IsCancellationRequested)
            {
                var r = await ListenCoreAsync(true, ct);
                if (r == ListenOutcome.Permanent) return;
                failures = r == ListenOutcome.Ok ? 0 : failures + 1;
                if (failures > 0)
                    await Task.Delay(TimeSpan.FromSeconds(MicUnavailable ? 3 : Math.Min(30, 2 * failures)), ct); // auto-pickup of a plugged-in mic
            }
        }
        catch (OperationCanceledException) { }
        finally
        {
            _modules.SetKeepAlive(ModuleNames.Voice, false);
            try { await _modules.CallAsync(ModuleNames.Voice, VoiceTools.ListenStop, null, Options.ToolTimeout); }
            catch (Exception) { /* voice already gone */ }
            SetState(AssistantState.Idle);
        }
    }

    private enum ListenOutcome { Ok, Transient, Permanent }

    private async Task<bool> ListenAndHandleAsync(bool waitForWake, CancellationToken ct)
    {
        try { return await ListenCoreAsync(waitForWake, ct) == ListenOutcome.Ok; }
        catch (OperationCanceledException) { SetState(AssistantState.Idle); return false; }
    }

    private async Task<ListenOutcome> ListenCoreAsync(bool waitForWake, CancellationToken ct)
    {
        ListenResult r;
        // listen.start blocks until the wake word, so "the mic works again" cannot wait for its result:
        // if the call is still running 1.5 s after a retry, the input stream opened.
        CancellationTokenSource? probe = null;
        if (MicUnavailable)
        {
            probe = new CancellationTokenSource();
            _ = Task.Delay(TimeSpan.FromMilliseconds(1500), probe.Token)
                .ContinueWith(t => { if (!t.IsCanceled) SetMicUnavailable(false); }, TaskScheduler.Default);
        }
        try
        {
            if (!waitForWake)
            {
                SetState(AssistantState.Listening);
                PrewarmTts();
            }
            // §7: followup=false → wait for the wake word first (v1: inside the same voice process).
            r = await _modules.CallAsync<ListenResult>(ModuleNames.Voice, VoiceTools.ListenStart, new
            {
                followup = !waitForWake,
                timeout_ms = (int?)null,
                max_utterance_ms = (int)Options.MaxUtterance.TotalMilliseconds,
            }, timeout: null, ct);
            SetMicUnavailable(false);
            _hiddenListenFailures = 0;
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception ex) when (LooksLikeNoMicrophone(ex.Message) || IsRepeatedHiddenListenFailure(ex.Message))
        {
            // host-ui-v3 P0 «нет микрофона»: dedicated state, no error line; the loop keeps retrying every 3 s.
            SetMicUnavailable(true);
            SetState(AssistantState.Idle);
            return ListenOutcome.Transient;
        }
        catch (Exception ex)
        {
            var kind = UserFacingErrors.Classify(ex);
            var msg = UserFacingErrors.VoiceInput(ex);
            SetState(AssistantState.Idle);
            if (UserFacingErrors.IsPermanent(kind))
            {
                ErrorOccurred?.Invoke(msg);
                VoiceInputUnavailable?.Invoke(msg);
                return ListenOutcome.Permanent;
            }
            Fail(new McpException(msg, ex));
            return ListenOutcome.Transient;
        }
        finally
        {
            probe?.Cancel();
        }
        if (r.Status == "ok" && !string.IsNullOrWhiteSpace(r.Text))
            await HandleUserTextAsync(r.Text!, speak: true, ct);
        else
            SetState(AssistantState.Idle);
        return ListenOutcome.Ok;
    }

    private int _hiddenListenFailures;

    /// <summary>
    /// Fallback for a voice module without voice/error: an unexposed exception arrives as the bare
    /// "Error executing tool listen.start". One such failure is an ordinary error; the second in a row is treated as a
    /// missing device (the loop retries every few seconds, so a wrong guess corrects itself).
    /// </summary>
    private bool IsRepeatedHiddenListenFailure(string? message)
    {
        if (message is null || !message.TrimEnd().EndsWith("listen.start", StringComparison.Ordinal)) return false;
        return ++_hiddenListenFailures >= 2;
    }

    private void SetMicUnavailable(bool value)
    {
        if (MicUnavailable == value) return;
        MicUnavailable = value;
        MicUnavailableChanged?.Invoke(value);
    }

    /// <summary>Contract code no_microphone (voice/error) plus PortAudio / sounddevice "no input device" texts.</summary>
    public static bool LooksLikeNoMicrophone(string? message)
    {
        if (string.IsNullOrWhiteSpace(message)) return false;
        var m = message.ToLowerInvariant();
        string[] marks =
        [
            "no_microphone", "device_unavail", "no microphone", "no default input", "no input device",
            "error querying device", "invalid input device", "invalid number of channels", "portaudio",
        ];
        return marks.Any(m.Contains);
    }

    /// <summary>
    /// Interrupt: cancel the running turn (brain.complete.cancel + MCP cancellation), stop TTS (speak.stop) and a
    /// push-to-talk recording. The wake loop keeps running.
    /// </summary>
    public async Task CancelTurnAsync()
    {
        string? rid;
        lock (_turnLock)
        {
            rid = _brainRequestId;
            _turnCts?.Cancel();
        }
        var tasks = new List<Task>();
        if (rid != null)
            tasks.Add(IgnoreErrors(_modules.CallAsync(ModuleNames.Brain, BrainTools.CompleteCancel, new { request_id = rid }, Options.ToolTimeout)));
        if (IsRunning(ModuleNames.Voice))
            tasks.Add(IgnoreErrors(_modules.CallAsync(ModuleNames.Voice, VoiceTools.SpeakStop, null, Options.ToolTimeout)));
        await Task.WhenAll(tasks);
        SetState(AssistantState.Idle);
    }

    public Task StopSpeakingAsync() => IsRunning(ModuleNames.Voice)
        ? _modules.CallAsync(ModuleNames.Voice, VoiceTools.SpeakStop, null, Options.ToolTimeout)
        : Task.CompletedTask;

    private bool IsRunning(string module) =>
        _modules.GetStatuses().Any(s => s.Name == module && s.State == ModuleState.Running);

    private static async Task IgnoreErrors(Task t)
    {
        try { await t; } catch (Exception) { /* best effort */ }
    }

    private void Fail(Exception ex)
    {
        ErrorOccurred?.Invoke(ex.Message);
        SetState(AssistantState.Error);
    }
}
