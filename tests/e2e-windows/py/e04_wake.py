"""E04: wake-word «Артём» и ложные срабатывания. Запускать python из modules/voice/.venv.

  files:    python e04_wake.py files   --repo R --wav-dir fixtures/wav --model <папка Vosk> [--engine vosk] [--workers 3]
  speaker:  python e04_wake.py speaker --repo R --wav-dir fixtures/wav ...        (Windows: wav через динамики -> живой микрофон)
  live:     python e04_wake.py live    --repo R --seconds 45                       (считает срабатывания, пока вы говорите)

Файловый режим: на каждый wav поднимается отдельный процесс `va_voice.wake_server` с VOICE_AUDIO_BACKEND=file:<wav>
(wav подаётся в реальном времени, как с микрофона), ждём событие voice/wake. Ожидание берётся из manifest.json
(expected_wake: must|must_not|...) или из имени файла: wake_*/persona_* -> должен; остальное -> не должен.
Последняя строка stdout — JSON с итогом. Ключей и игровых файлов здесь нет: только синтетика Piper.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from _kit import McpError, McpServer, emit

MODULE = "va_voice.wake_server"


def expectation(name: str) -> str:
    n = name.lower()
    if n.startswith(("wake_", "persona_")):
        return "must"
    return "must_not"


def wav_seconds(p: Path) -> float:
    with wave.open(str(p), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def base_env(a: argparse.Namespace, extra: dict[str, str]) -> dict[str, str]:
    env = {"PYTHONDONTWRITEBYTECODE": "1"}
    if a.model:
        env["VA_WAKE_MODEL"] = a.model
    if a.engine:
        env["VA_WAKE_ENGINE"] = a.engine
    env.update(extra)
    return env


def run_one(a: argparse.Namespace, wav: Path, log_dir: Path) -> dict:
    """Один файл -> один процесс wake_server."""
    exp = expectation(wav.name)
    dur = wav_seconds(wav)
    utter_dir = Path(tempfile.mkdtemp(prefix="e04-utt-"))
    env = base_env(a, {"VOICE_AUDIO_BACKEND": f"file:{wav}", "VA_VOICE_UTTERANCE_DIR": str(utter_dir)})
    row: dict = {"file": wav.name, "expected": exp, "duration_s": round(dur, 2)}
    t_start = time.monotonic()
    try:
        srv = McpServer(sys.executable, MODULE, env, log_dir / f"e04-{wav.stem}.server.log", cwd=str(Path(a.repo) / "modules" / "voice"))
    except Exception as e:
        row.update(result="error", detail=f"сервер не стартовал: {type(e).__name__}: {e}")
        return row
    try:
        t0 = time.monotonic()
        srv.call("wake.set_enabled", {"enabled": True}, timeout=120)
        t_armed = time.monotonic()
        row["load_s"] = round(t_armed - t_start, 2)
        hit = srv.wait_event("voice/wake", t0, timeout=dur + (4.0 if exp == "must" else 2.5))
        if hit:
            t, ev = hit
            row["wake_latency_s"] = round(t - t_armed, 2)
            row["phrase"] = ev.get("phrase")
            row["score"] = ev.get("score")
            uid = ev.get("utterance_id")
            vad = srv.wait_event("voice/vad", t, timeout=a.followup_wait)
            if vad and vad[1].get("utterance_id") == uid:
                row["followup_s"] = vad[1].get("duration_s")
                f = utter_dir / f"{uid}.wav"
                row["followup_wav"] = f.exists()
                if f.exists():
                    row["followup_path"] = str(f)
                    if a.keep_utterances:
                        keep = Path(a.keep_utterances)
                        keep.mkdir(parents=True, exist_ok=True)
                        (keep / f"{wav.stem}.followup.wav").write_bytes(f.read_bytes())
        row["detected"] = bool(hit)
        row["result"] = "pass" if (bool(hit) == (exp == "must")) else "fail"
        try:
            st = srv.call("wake.status", {}, timeout=10)
            row["engine"] = st.get("engine")
            row["model_loaded"] = st.get("model_loaded")
            if st.get("error"):  # движок/микрофон упал: «нет срабатывания» тогда ничего не доказывает
                row["result"] = "error"
                row["detail"] = f"wake.status.error: {st.get('error')}"
        except Exception:
            pass
    except (McpError, Exception) as e:
        row.update(result="error", detail=f"{type(e).__name__}: {e}")
    finally:
        srv.close()
    return row


def mode_files(a: argparse.Namespace) -> int:
    wavs = sorted(Path(a.wav_dir).resolve().glob("*.wav"))
    if a.only:
        wavs = [w for w in wavs if any(s in w.name for s in a.only.split(","))]
    if not wavs:
        emit({"ok": False, "error": f"в {a.wav_dir} нет wav"})
        return 0
    log_dir = Path(a.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        rows = list(ex.map(lambda w: run_one(a, w, log_dir), wavs))
    emit(summarize(rows))
    return 0


def summarize(rows: list[dict]) -> dict:
    must = [r for r in rows if r["expected"] == "must"]
    neg = [r for r in rows if r["expected"] == "must_not"]
    errs = [r for r in rows if r.get("result") == "error"]
    hits = [r for r in must if r.get("detected")]
    false = [r for r in neg if r.get("detected")]
    lat = [r["wake_latency_s"] for r in hits if "wake_latency_s" in r]
    follow = [r for r in hits if r["file"].startswith(("wake_artem_time", "persona_"))]
    return {"ok": True, "rows": rows, "must": len(must), "hits": len(hits), "negatives": len(neg),
            "false_wakes": len(false), "false_files": [r["file"] for r in false],
            "missed_files": [r["file"] for r in must if not r.get("detected")],
            "errors": [{"file": r["file"], "detail": r.get("detail")} for r in errs],
            "latency_median_s": round(statistics.median(lat), 2) if lat else None,
            "latency_max_s": round(max(lat), 2) if lat else None,
            "followup_ok": sum(1 for r in follow if r.get("followup_wav") and (r.get("followup_s") or 0) > 0.3),
            "followup_total": len(follow)}


def mode_speaker(a: argparse.Namespace) -> int:
    if sys.platform != "win32":
        emit({"ok": False, "error": "режим speaker только для Windows (winsound)", "unsupported": True})
        return 0
    import winsound
    wavs = sorted(Path(a.wav_dir).resolve().glob("*.wav"))
    pick = [w for w in wavs if w.name.startswith(("wake_artem__", "false_"))][: a.max_files]
    env = base_env(a, {"VOICE_AUDIO_BACKEND": "", "VA_VOICE_UTTERANCE_DIR": tempfile.mkdtemp(prefix="e04-utt-")})
    log_dir = Path(a.log_dir)
    srv = McpServer(sys.executable, MODULE, env, log_dir / "e04-speaker.server.log", cwd=str(Path(a.repo) / "modules" / "voice"))
    rows = []
    try:
        for w in pick:
            exp = expectation(w.name)
            srv.call("wake.set_enabled", {"enabled": True}, timeout=120)
            time.sleep(1.0)
            t0 = time.monotonic()
            winsound.PlaySound(str(w), winsound.SND_FILENAME)
            hit = srv.wait_event("voice/wake", t0, timeout=4.0)
            srv.call("wake.set_enabled", {"enabled": False}, timeout=10)
            time.sleep(0.5)
            rows.append({"file": w.name, "expected": exp, "detected": bool(hit),
                         "result": "pass" if bool(hit) == (exp == "must") else "fail"})
    finally:
        srv.close()
    emit(summarize(rows))
    return 0


def mode_live(a: argparse.Namespace) -> int:
    env = base_env(a, {"VOICE_AUDIO_BACKEND": "", "VA_VOICE_UTTERANCE_DIR": tempfile.mkdtemp(prefix="e04-utt-")})
    srv = McpServer(sys.executable, MODULE, env, Path(a.log_dir) / "e04-live.server.log", cwd=str(Path(a.repo) / "modules" / "voice"))
    n = 0
    t_end = time.monotonic() + a.seconds
    try:
        while time.monotonic() < t_end:
            srv.call("wake.set_enabled", {"enabled": True}, timeout=120)
            t0 = time.monotonic()
            hit = srv.wait_event("voice/wake", t0, timeout=max(0.1, t_end - time.monotonic()))
            if not hit:
                break
            n += 1
            print(f"  wake #{n}", flush=True)
            time.sleep(a.rearm_s)  # хост перевзводит wake после хода; тут — просто пауза
        try:
            st = srv.call("wake.status", {}, timeout=10)
        except Exception:
            st = {}
    finally:
        srv.close()
    emit({"ok": True, "wakes": n, "seconds": a.seconds, "engine": st.get("engine"), "error": st.get("error")})
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["files", "speaker", "live"])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--wav-dir", default="")
    ap.add_argument("--model", default="")
    ap.add_argument("--engine", default="")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--only", default="")
    ap.add_argument("--log-dir", default=".")
    ap.add_argument("--followup-wait", type=float, default=8.0)
    ap.add_argument("--keep-utterances", default="")
    ap.add_argument("--max-files", type=int, default=8)
    ap.add_argument("--seconds", type=float, default=45)
    ap.add_argument("--rearm-s", type=float, default=1.5)
    a = ap.parse_args()
    try:
        return {"files": mode_files, "speaker": mode_speaker, "live": mode_live}[a.mode](a)
    except Exception as e:
        emit({"ok": False, "error": f"{type(e).__name__}: {e}"})
        return 0


if __name__ == "__main__":
    sys.exit(main())
