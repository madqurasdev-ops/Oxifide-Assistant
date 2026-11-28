#!/usr/bin/env python3
"""E05: XTTS-v2 on the user's Windows GPU (CUDA sm_120), latency, VRAM with Whisper, Piper, fallback, Cyrillic path.

  py -3.11 e05_xtts_gpu.py                  # full run (needs VA_VOICE_REF, voice venv, NVIDIA GPU)
  py -3.11 e05_xtts_gpu.py --dry-run        # no GPU load, no model download: syntax/env only

Exit: 0 = no FAIL checks, 1 = at least one FAIL, 3 = bad arguments / cannot start.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "common"))
from mcp_stdio import McpError, McpServer, Report  # noqa: E402

PHRASE = "Здравствуй, путник. Меня зовут Артём, я со станции ВДНХ."
CYR_DIR_NAME = "голоса Артёма"
FIRST_AUDIO_PASS_S = 10.0
FIRST_AUDIO_FAIL_S = 20.0
PRELOAD_FAIL_S = 90.0
VRAM_WARN_MIB = 7000
VRAM_FAIL_MIB = 7800


def nvidia_smi() -> dict | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    q = "name,compute_cap,memory.used,memory.total,driver_version"
    r = subprocess.run([exe, f"--query-gpu={q}", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True, timeout=15)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    line = r.stdout.strip().splitlines()[0]
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 5:
        return None
    try:
        used, total = float(parts[2]), float(parts[3])
    except ValueError:
        used, total = None, None
    return {"name": parts[0], "compute_cap": parts[1], "memory_used_mib": used,
            "memory_total_mib": total, "driver": parts[4], "raw": line}


def torch_info() -> dict:
    info: dict = {"imported": False}
    try:
        import torch  # type: ignore
    except ImportError as e:
        info["error"] = f"torch не установлен: {e}"
        return info
    info.update(imported=True, version=getattr(torch, "__version__", "?"),
                cuda_build=str(getattr(getattr(torch, "version", None), "cuda", None)),
                cuda_available=bool(torch.cuda.is_available()))
    if info["cuda_available"]:
        info["device_name"] = torch.cuda.get_device_name(0)
        cap = torch.cuda.get_device_capability(0)
        info["capability"] = list(cap)
        info["sm"] = f"sm_{cap[0]}{cap[1]}"
    return info


def child_rss_mib(pid: int) -> list[dict]:
    rows = []
    if sys.platform == "win32":
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process | Where-Object {{ $_.ParentProcessId -eq {pid} }}) | "
             "Select-Object ProcessId,Name,WorkingSetSize,CommandLine | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=20)
        if r.returncode != 0 or not r.stdout.strip():
            return rows
        try:
            data = json.loads(r.stdout)
        except ValueError:
            return rows
        if isinstance(data, dict):
            data = [data]
        for p in data or []:
            ws = int(p.get("WorkingSetSize") or 0)
            rows.append({"pid": p.get("ProcessId"), "name": p.get("Name"), "rss_mib": round(ws / 1048576, 1)})
        return rows
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            if open(d / "stat", encoding="utf-8").read().split()[3] != str(pid):
                continue
            rss = int(open(d / "status", encoding="utf-8").read().split("VmRSS:")[1].split()[0]) / 1024
            rows.append({"pid": int(d.name), "rss_mib": round(rss, 1)})
        except (OSError, IndexError, ValueError):
            continue
    return rows


def start_voice(python: str, env: dict[str, str], log: Path, repo: Path | None) -> McpServer:
    return McpServer(python, "va_voice", env, log, cwd=str(repo) if repo else None)


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", default=sys.executable, help="интерпретатор venv модуля voice")
    ap.add_argument("--repo", type=Path, default=None, help="корень репозитория (cwd сервера)")
    ap.add_argument("--voice-ref", default=os.environ.get("VA_VOICE_REF", ""),
                    help="папка/файлы референсов; иначе VA_VOICE_REF")
    ap.add_argument("--models-dir", default=os.environ.get("VA_MODELS_DIR", ""),
                    help="каталог моделей; иначе VA_MODELS_DIR / default")
    ap.add_argument("--results", type=Path, default=HERE / "results")
    ap.add_argument("--audio-backend", default="null", choices=("null", "sounddevice"),
                    help="null = без колонок (мерим событие tts_audio_start); sounddevice = реальное воспроизведение")
    ap.add_argument("--dry-run", action="store_true", help="не грузить XTTS/Whisper/CUDA-тензоры, только проверки окружения")
    ap.add_argument("--skip-whisper", action="store_true")
    ap.add_argument("--phrase", default=PHRASE)
    return ap.parse_args()


def base_env(a: argparse.Namespace, voice_ref: str, engine: str = "auto") -> dict[str, str]:
    env = {
        "VOICE_AUDIO_BACKEND": a.audio_backend,
        "VA_TTS_ENGINE": engine,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    if voice_ref:
        env["VA_VOICE_REF"] = voice_ref
    if a.models_dir:
        env["VA_MODELS_DIR"] = a.models_dir
    if os.environ.get("COQUI_TOS_AGREED"):
        env["COQUI_TOS_AGREED"] = os.environ["COQUI_TOS_AGREED"]
    return env


def check_cuda(rep: Report, dry: bool) -> dict:
    smi = nvidia_smi()
    info = torch_info()
    rep.meta["nvidia_smi"] = smi
    rep.meta["torch"] = info
    if smi:
        rep.add("cuda:smi", "INFO", f"{smi['name']}, compute {smi['compute_cap']}, "
                f"VRAM {smi['memory_used_mib']}/{smi['memory_total_mib']} MiB, driver {smi['driver']}")
    else:
        rep.add("cuda:smi", "SKIP" if dry else "WARN", "nvidia-smi недоступен")

    if not info.get("imported"):
        rep.add("cuda:torch", "SKIP" if dry else "FAIL", info.get("error", "нет torch"))
        return info
    ver = str(info.get("version") or "")
    ok_ver = ver.startswith("2.8.0") and "cu128" in ver
    if ok_ver:
        rep.add("cuda:torch", "PASS", f"torch {ver}")
    else:
        # dry-run on a CPU wheel (2.8.0+cpu) is not a product failure
        st = "SKIP" if dry or "cpu" in ver else "FAIL"
        rep.add("cuda:torch", st, f"ожидался torch 2.8.0+cu128, сейчас {ver}")

    if not info.get("cuda_available"):
        rep.add("cuda:available", "SKIP" if dry else "FAIL",
                "torch.cuda.is_available() = False — XTTS уйдёт в Piper (no_cuda)")
        return info
    cap = tuple(info.get("capability") or ())
    sm = info.get("sm", "")
    name = info.get("device_name", "")
    if cap == (12, 0) or sm == "sm_120":
        rep.add("cuda:sm_120", "PASS", f"{name}: {sm}")
    else:
        rep.add("cuda:sm_120", "FAIL", f"{name}: capability {cap} / {sm}, нужен sm_120 (Blackwell, RTX 5060 Ti)")
    if "5060" not in name:
        rep.add("cuda:device", "WARN", f"устройство «{name}», в ТЗ — RTX 5060 Ti (проверка sm_120 важнее имени)")
    else:
        rep.add("cuda:device", "PASS", name)
    return info


def run_session(python: str, env: dict, log: Path, repo: Path | None, timeout: float = 180):
    srv = start_voice(python, env, log, repo)
    try:
        tools = {t["name"] for t in srv.request("tools/list", timeout=30).get("tools", [])}
    except Exception:
        srv.close()
        raise
    return srv, tools


def _call_preload(srv: McpServer, components: list[str], timeout: float, t0: float) -> tuple[dict, float]:
    try:
        st = srv.call("models.preload", {"components": components}, timeout=timeout)
    except McpError:
        st = srv.call("preload", {"components": components}, timeout=timeout)
    return st, time.monotonic() - t0


def status(srv: McpServer) -> dict:
    try:
        return srv.call("models.status", {}, timeout=30)
    except McpError:
        return srv.call("status", {}, timeout=30)


def speak_to_file(srv: McpServer, text: str, path: Path, timeout: float = 180) -> dict:
    try:
        return srv.call("speak.to_file", {"text": text, "path": str(path)}, timeout=timeout)
    except McpError:
        return srv.call("synthesize_to_file", {"text": text, "path": str(path)}, timeout=timeout)


def speak_timed(srv: McpServer, text: str, timeout: float = 180) -> dict:
    t0 = time.monotonic()
    try:
        rid = srv.call_async("speak", {"text": text})
    except Exception:
        raise
    ev = srv.wait_event("voice/tts_audio_start", t0, timeout=timeout)
    # older servers emitted voice.speaking_started
    if ev is None:
        ev = srv.wait_event("voice.speaking_started", t0, timeout=max(1.0, timeout - (time.monotonic() - t0)))
    first = (ev[0] - t0) if ev else None
    msg = srv.wait(rid, timeout=timeout)
    result = McpServer.parse_tool_result(msg["result"])
    return {"result": result, "first_audio_s": None if first is None else round(first, 2),
            "total_s": round(msg["_t"] - t0, 2), "event": ev[1] if ev else None}


def tts_block(st: dict) -> dict:
    t = st.get("tts")
    return t if isinstance(t, dict) else {}


def check_preload_speak(rep: Report, a: argparse.Namespace, work: Path) -> McpServer | None:
    env = base_env(a, a.voice_ref, "xtts" if a.voice_ref else "auto")
    log = a.results / "logs" / "e05-xtts.log"
    try:
        srv, tools = run_session(a.python, env, log, a.repo)
    except Exception as e:
        rep.add("xtts:start", "FAIL", f"не удалось запустить va_voice: {e}")
        return None
    rep.add("xtts:start", "PASS", f"va_voice pid={srv.pid}, tools={len(tools)}")
    try:
        st, dt = _call_preload(srv, ["tts"], PRELOAD_FAIL_S, time.monotonic())
    except Exception as e:
        rep.add("xtts:preload", "FAIL", f"models.preload [tts]: {e}")
        srv.close()
        return None
    info = tts_block(st) or tts_block(status(srv))
    engine = info.get("engine_active")
    device = (info.get("backend") or {}).get("device")
    fb = info.get("fallback")
    if engine == "xtts" and dt <= PRELOAD_FAIL_S:
        rep.add("xtts:preload", "PASS", f"engine=xtts device={device} за {dt:.1f} с",
                seconds=round(dt, 1), status=info)
    else:
        rep.add("xtts:preload", "FAIL",
                f"ожидали engine=xtts на cuda за ≤{PRELOAD_FAIL_S:.0f} с, получили "
                f"engine={engine} device={device} fallback={fb} за {dt:.1f} с",
                seconds=round(dt, 1), status=info)
        return srv  # keep it for fallback inspection

    wav = work / "xtts.wav"
    try:
        timed = speak_timed(srv, a.phrase, timeout=180)
    except Exception as e:
        # still try to_file so we have an artifact
        try:
            speak_to_file(srv, a.phrase, wav)
        except Exception:
            pass
        rep.add("xtts:speak", "FAIL", f"speak: {e}")
        return srv
    res = timed["result"]
    first = timed["first_audio_s"]
    ok_done = res.get("status") == "done"
    if ok_done:
        rep.add("xtts:speak", "PASS", f"status=done duration_s={res.get('duration_s')} total={timed['total_s']} с",
                **{k: res[k] for k in res if k in ("status", "duration_s", "utterance_id")})
    else:
        rep.add("xtts:speak", "FAIL", f"speak вернул {res}")
    if first is None:
        # to_file as a fallback measurement of synthesis (not first-audio)
        try:
            t0 = time.monotonic()
            out = speak_to_file(srv, a.phrase, wav, timeout=180)
            rep.add("xtts:first_audio", "FAIL",
                    f"событие tts_audio_start не пришло; speak.to_file занял {time.monotonic()-t0:.1f} с "
                    f"(duration_s={out.get('duration_s')})")
        except Exception as e:
            rep.add("xtts:first_audio", "FAIL", f"нет tts_audio_start и to_file не удался: {e}")
    elif first <= FIRST_AUDIO_PASS_S:
        rep.add("xtts:first_audio", "PASS",
                f"до первого звука (voice/tts_audio_start) {first:.2f} с (порог {FIRST_AUDIO_PASS_S:.0f} с)",
                first_audio_s=first)
    elif first <= FIRST_AUDIO_FAIL_S:
        rep.add("xtts:first_audio", "WARN",
                f"до первого звука {first:.2f} с (желательно ≤{FIRST_AUDIO_PASS_S:.0f}, fail >{FIRST_AUDIO_FAIL_S:.0f})",
                first_audio_s=first)
    else:
        rep.add("xtts:first_audio", "FAIL",
                f"до первого звука {first:.2f} с > {FIRST_AUDIO_FAIL_S:.0f} с", first_audio_s=first)
    try:
        if not wav.exists():
            speak_to_file(srv, a.phrase, wav, timeout=180)
        if wav.exists():
            rep.meta["xtts_wav"] = str(wav)
    except Exception:
        pass
    return srv


def check_vram_whisper(rep: Report, srv: McpServer, skip: bool) -> None:
    if skip:
        rep.add("vram:whisper", "SKIP", "передан --skip-whisper")
        return
    smi0 = nvidia_smi()
    try:
        st, dt = _call_preload(srv, ["stt"], 180, time.monotonic())
    except Exception as e:
        rep.add("vram:whisper", "FAIL", f"models.preload [stt] при загруженном XTTS: {e}")
        return
    smi1 = nvidia_smi()
    loaded = (st.get("loaded") or {})
    kids = child_rss_mib(srv.pid)
    detail = {"preload_stt_s": round(dt, 1), "loaded": loaded, "workers_rss_mib": kids}
    if smi0 and smi1 and smi1.get("memory_used_mib") is not None:
        used, total = smi1["memory_used_mib"], smi1["memory_total_mib"]
        delta = used - (smi0["memory_used_mib"] or 0)
        detail.update(vram_used_mib=used, vram_total_mib=total, vram_delta_mib=round(delta, 1))
        if used >= VRAM_FAIL_MIB or (total and used >= total):
            rep.add("vram:whisper", "FAIL",
                    f"VRAM {used:.0f}/{total:.0f} MiB после tts+stt (порог fail {VRAM_FAIL_MIB} на карте 8 ГБ)", **detail)
        elif used >= VRAM_WARN_MIB:
            rep.add("vram:whisper", "WARN",
                    f"VRAM {used:.0f}/{total:.0f} MiB тесно (предупреждение с {VRAM_WARN_MIB})", **detail)
        else:
            rep.add("vram:whisper", "PASS",
                    f"VRAM {used:.0f}/{total:.0f} MiB (tts уже был, stt +{delta:.0f} MiB, {dt:.1f} с)", **detail)
    else:
        if loaded.get("stt") and loaded.get("tts"):
            rep.add("vram:whisper", "WARN",
                    "tts+stt загружены, но VRAM измерить не удалось (нет nvidia-smi)", **detail)
        else:
            rep.add("vram:whisper", "FAIL", f"stt не загрузился: {st}", **detail)


def check_piper(rep: Report, a: argparse.Namespace, work: Path) -> None:
    env = base_env(a, a.voice_ref, "piper")
    log = a.results / "logs" / "e05-piper.log"
    wav = work / "piper.wav"
    try:
        srv, _ = run_session(a.python, env, log, a.repo)
    except Exception as e:
        rep.add("piper:run", "FAIL", f"не удалось запустить va_voice для Piper: {e}")
        return
    try:
        st, dt = _call_preload(srv, ["tts"], 60, time.monotonic())
        info = tts_block(st) or tts_block(status(srv))
        if info.get("engine_active") != "piper":
            rep.add("piper:run", "FAIL", f"engine_active={info.get('engine_active')}, ждали piper", status=info)
            return
        t0 = time.monotonic()
        out = speak_to_file(srv, a.phrase, wav, timeout=60)
        wall = time.monotonic() - t0
        if not out.get("path") and not wav.exists():
            rep.add("piper:run", "FAIL", f"speak.to_file не дал файл: {out}")
            return
        rep.add("piper:run", "PASS",
                f"Piper preload {dt:.1f} с, to_file {wall:.1f} с, duration_s={out.get('duration_s')}",
                preload_s=round(dt, 2), wall_s=round(wall, 2), duration_s=out.get("duration_s"))
        # compare with XTTS wav duration if we have it in meta — wall times are informational
        rep.meta["piper_wav"] = str(wav)
        rep.meta["piper_to_file_s"] = round(wall, 2)
    except Exception as e:
        rep.add("piper:run", "FAIL", f"Piper: {e}")
    finally:
        srv.close()


def check_fallback(rep: Report, a: argparse.Namespace, work: Path) -> None:
    env = base_env(a, "", "auto")
    env.pop("VA_VOICE_REF", None)
    # explicit empty overrides a shell-exported VA_VOICE_REF that McpServer copies from os.environ
    env["VA_VOICE_REF"] = ""
    log = a.results / "logs" / "e05-fallback.log"
    try:
        srv, _ = run_session(a.python, env, log, a.repo)
    except Exception as e:
        rep.add("fallback:forced", "FAIL", f"не удалось запустить va_voice: {e}")
        return
    try:
        st, _ = _call_preload(srv, ["tts"], 60, time.monotonic())
        info = tts_block(st) or tts_block(status(srv))
        fb = info.get("fallback") or {}
        code = fb.get("code") if isinstance(fb, dict) else None
        engine = info.get("engine_active")
        wav = work / "fallback-piper.wav"
        out = speak_to_file(srv, "Проверка запасного голоса.", wav, timeout=60)
        ok_file = wav.exists() or bool(out.get("path"))
        if engine == "piper" and code and ok_file:
            rep.add("fallback:forced", "PASS",
                    f"без референса: engine=piper, fallback.code={code}, файл {wav.name}",
                    fallback=fb)
        else:
            rep.add("fallback:forced", "FAIL",
                    f"ждали Piper с fallback.code (no_reference/…) и wav; "
                    f"engine={engine} code={code} file={ok_file} info={info}")
    except Exception as e:
        rep.add("fallback:forced", "FAIL", f"принудительный фолбэк: {e}")
    finally:
        srv.close()


def check_cyrillic(rep: Report, a: argparse.Namespace, work: Path) -> None:
    if not a.voice_ref or not Path(a.voice_ref).exists():
        rep.add("cyrillic:path", "SKIP", "нет VA_VOICE_REF — нечего копировать в путь с кириллицей")
        return
    src = Path(a.voice_ref)
    root = work / CYR_DIR_NAME
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    files: list[Path] = []
    if src.is_file():
        files = [src]
    else:
        files = [p for p in src.iterdir() if p.is_file() and p.suffix.lower() in {".wav", ".flac", ".ogg", ".mp3"}]
    if not files:
        rep.add("cyrillic:path", "FAIL", f"в {src} нет аудиоклипов")
        return
    for p in files:
        shutil.copy2(p, root / p.name)
    env = base_env(a, str(root), "xtts")
    log = a.results / "logs" / "e05-cyrillic.log"
    wav = root / "проверка.wav"
    try:
        srv, _ = run_session(a.python, env, log, a.repo)
    except Exception as e:
        rep.add("cyrillic:path", "FAIL", f"запуск с путём «{root}»: {e}")
        return
    try:
        st, dt = _call_preload(srv, ["tts"], PRELOAD_FAIL_S, time.monotonic())
        info = tts_block(st) or tts_block(status(srv))
        engine = info.get("engine_active")
        fb = info.get("fallback")
        out = speak_to_file(srv, "Проверка пути.", wav, timeout=180)
        ok = engine == "xtts" and (wav.exists() or out.get("path"))
        if ok:
            rep.add("cyrillic:path", "PASS",
                    f"VA_VOICE_REF=«{root}», engine=xtts, to_file ok за {dt:.1f}+ с",
                    path=str(root), seconds=round(dt, 1))
        else:
            rep.add("cyrillic:path", "FAIL",
                    f"путь «{root}»: engine={engine} fallback={fb} out={out}", path=str(root))
    except Exception as e:
        rep.add("cyrillic:path", "FAIL", f"путь с кириллицей «{root}»: {e}", path=str(root))
    finally:
        srv.close()


def main() -> int:
    a = parse_args()
    if a.repo:
        a.repo = a.repo.expanduser().resolve()
    a.results = a.results.expanduser().resolve()
    a.results.mkdir(parents=True, exist_ok=True)
    (a.results / "logs").mkdir(exist_ok=True)
    work = a.results / "work"
    work.mkdir(exist_ok=True)

    if a.voice_ref:
        a.voice_ref = str(Path(a.voice_ref).expanduser())
    elif os.environ.get("VA_VOICE_REF"):
        a.voice_ref = os.environ["VA_VOICE_REF"]

    rep = Report("E05-xtts-gpu", a.results)
    rep.meta.update({"dry_run": a.dry_run, "python": a.python, "voice_ref_set": bool(a.voice_ref),
                     "audio_backend": a.audio_backend})

    check_cuda(rep, a.dry_run)
    if a.dry_run:
        for cid, title in (
            ("xtts:preload", "dry-run: XTTS preload пропущен"),
            ("xtts:speak", "dry-run: speak пропущен"),
            ("xtts:first_audio", "dry-run: замер до первого звука пропущен"),
            ("vram:whisper", "dry-run: VRAM + Whisper пропущен"),
            ("piper:run", "dry-run: сравнение с Piper пропущено"),
            ("fallback:forced", "dry-run: принудительный фолбэк пропущен"),
            ("cyrillic:path", "dry-run: путь с кириллицей пропущен"),
        ):
            if not any(c["id"] == cid for c in rep.checks):
                rep.add(cid, "SKIP", title)
        jp, tp = rep.write()
        print(f"\nИтог E05 (dry-run): {rep.overall()}. Отчёт: {tp}")
        return 0 if rep.overall() != "FAIL" else 1

    if not a.voice_ref:
        print("ОШИБКА: укажите --voice-ref или VA_VOICE_REF (папка клипов, вне репо). Для проверки без GPU: --dry-run")
        return 3

    srv = None
    try:
        srv = check_preload_speak(rep, a, work)
        if srv is not None:
            check_vram_whisper(rep, srv, a.skip_whisper)
            try:
                srv.call("models.unload", {"components": ["tts", "stt"]}, timeout=60)
            except Exception:
                try:
                    srv.call("unload", {"components": ["tts", "stt"]}, timeout=60)
                except Exception:
                    pass
            srv.close()
            srv = None
        check_piper(rep, a, work)
        check_fallback(rep, a, work)
        check_cyrillic(rep, a, work)
    finally:
        if srv is not None:
            try:
                srv.close()
            except Exception:
                pass

    jp, tp = rep.write()
    print(f"\nИтог E05: {rep.overall()}. Отчёт: {jp}\n              {tp}")
    return 0 if rep.overall() != "FAIL" else 1


if __name__ == "__main__":
    sys.exit(main())
