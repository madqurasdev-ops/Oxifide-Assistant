"""E06: Metro 2033 .vba (Ogg Vorbis) -> WAV -> clean reference clips for XTTS (VA_VOICE_REF).

  python e06_vba_to_refs.py --input <папка с .vba> --ref-out <папка VA_VOICE_REF вне репо>

Exit codes: 0 = all files decoded and the reference set is 6-30 s; 2 = partial success (some files
broken / not Ogg, but the reference set is usable); 1 = no usable reference set (< 6 s); 3 = bad arguments.
Needs numpy + soundfile (+ scipy for best resampling) - all present in the voice venv with [xtts].
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "common"))

try:
    import numpy as np
    import soundfile as sf
except ImportError as e:  # message in Russian for the user
    print(f"ОШИБКА: нужен пакет {e.name}. Запускайте python из venv модуля voice "
          f"(modules\\voice\\.venv\\Scripts\\python.exe) или: pip install numpy soundfile scipy")
    sys.exit(3)

from mcp_stdio import Report  # noqa: E402

AUDIO_EXTS = {".vba", ".ogg"}
OGG_MAGIC = b"OggS"


# ---------------- decode ----------------

class DecodeError(Exception):
    pass


def find_ogg_offset(path: Path) -> int:
    head = path.read_bytes()[:65536]
    if len(head) < 4:
        raise DecodeError(f"файл пустой или слишком маленький ({len(head)} байт)")
    if head[:4] == OGG_MAGIC:
        return 0
    off = head.find(OGG_MAGIC)
    if off < 0:
        sig = head[:4]
        shown = sig.decode("latin-1") if all(32 <= b < 127 for b in sig) else sig.hex(" ")
        raise DecodeError(f"не Ogg: сигнатура «{shown}» вместо «OggS»")
    return off


def ogg_truncation(data: bytes) -> str | None:
    """Walk Ogg pages: the stream must end with a complete page flagged end-of-stream (EOS)."""
    pos, last_flags, pages = 0, None, 0
    while pos + 27 <= len(data):
        if data[pos:pos + 4] != OGG_MAGIC:
            return f"мусор внутри Ogg на смещении {pos}"
        nseg = data[pos + 26]
        if pos + 27 + nseg > len(data):
            return f"обрезан на странице {pages + 1} (таблица сегментов неполная)"
        size = 27 + nseg + sum(data[pos + 27:pos + 27 + nseg])
        if pos + size > len(data):
            return f"обрезан на странице {pages + 1}: не хватает {pos + size - len(data)} байт"
        last_flags = data[pos + 5]
        pages += 1
        pos += size
    if pages == 0:
        return "нет ни одной страницы Ogg"
    if pos != len(data):
        return f"лишние {len(data) - pos} байт после последней страницы"
    if not (last_flags or 0) & 0x04:
        return "нет последней страницы (флаг EOS) — файл обрезан"
    return None


def decode(path: Path, ffmpeg: str | None, accept_truncated: bool = False) -> tuple[np.ndarray, int, str]:
    """Returns (float32 [frames, channels], sample_rate, how)."""
    off = find_ogg_offset(path)
    problem = ogg_truncation(path.read_bytes()[off:])
    if problem and not accept_truncated:
        raise DecodeError(f"Ogg повреждён: {problem}")
    src = path
    tmp = None
    how = "soundfile"
    if off:
        tmp = Path(tempfile.mkstemp(suffix=".ogg")[1])
        tmp.write_bytes(path.read_bytes()[off:])
        src, how = tmp, f"soundfile (заголовок {off} байт перед OggS отброшен)"
    try:
        try:
            data, sr = sf.read(str(src), dtype="float32", always_2d=True)
            if len(data) == 0:
                raise DecodeError("Ogg без аудиоданных")
            return data, int(sr), how
        except DecodeError:
            raise
        except Exception as e:
            err = f"Ogg повреждён или обрезан ({e})"
            if not ffmpeg:
                raise DecodeError(err + "; ffmpeg не найден — запасной декодер недоступен") from e
            out = Path(tempfile.mkstemp(suffix=".wav")[1])
            try:
                r = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(src), "-acodec", "pcm_s16le", str(out)],
                                   capture_output=True, text=True, timeout=120)
                if r.returncode != 0 or not out.exists() or out.stat().st_size < 1000:
                    raise DecodeError(err + f"; ffmpeg тоже не смог: {r.stderr.strip()[:200]}") from e
                data, sr = sf.read(str(out), dtype="float32", always_2d=True)
                return data, int(sr), "ffmpeg (частичное восстановление)"
            finally:
                out.unlink(missing_ok=True)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


# ---------------- clip preparation (same rules as va_voice.refaudio) ----------------

def resample(x: np.ndarray, sr: int, target: int) -> np.ndarray:
    if sr == target:
        return x.astype(np.float32)
    try:
        from math import gcd

        from scipy.signal import resample_poly
        g = gcd(sr, target)
        return resample_poly(x, target // g, sr // g).astype(np.float32)
    except ImportError:
        n = int(round(len(x) * target / sr))
        return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def frame_db(x: np.ndarray, sr: int, frame_ms: int = 20) -> tuple[np.ndarray, int]:
    frame = sr * frame_ms // 1000
    n = len(x) // frame
    rms = np.sqrt(np.mean(x[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-12), frame


def trim_and_split(x: np.ndarray, sr: int, top_db: float, clip_max: float,
                   max_pause_ms: int = 600, keep_pause_ms: int = 300, edge_ms: int = 100) -> list[np.ndarray]:
    """Trim edges, shorten long pauses, split into pieces <= clip_max at the pauses."""
    db, frame = frame_db(x, sr)
    if len(db) == 0:
        return []
    voiced = db > db.max() - top_db
    if not voiced.any():
        return []
    idx = np.flatnonzero(voiced)
    edge = edge_ms // 20
    first, last = max(0, idx[0] - edge), min(len(db), idx[-1] + 1 + edge)
    keep = np.zeros(len(db), dtype=bool)
    keep[first:last] = True
    pauses: list[int] = []  # frame index (in kept timeline) of pause middles = split candidates
    i = first
    while i < last:
        if voiced[i]:
            i += 1
            continue
        j = i
        while j < last and not voiced[j]:
            j += 1
        if j - i > max_pause_ms // 20:
            keep[i + keep_pause_ms // 20:j] = False
        if j - i >= 8:  # >= 160 ms pause: a place to cut
            pauses.append(i + min(j - i, keep_pause_ms // 20) // 2)
        i = j
    # map frame index -> sample position in the compacted signal
    pos = np.cumsum(keep) - 1
    y = np.concatenate([x[k * frame:(k + 1) * frame] for k in range(len(db)) if keep[k]])
    cut_points = sorted({int(pos[p]) * frame for p in pauses if keep[p]})
    max_len = int(clip_max * sr)
    pieces, start = [], 0
    while len(y) - start > max_len:
        cands = [c for c in cut_points if start + 2 * sr <= c <= start + max_len]
        cut = cands[-1] if cands else start + max_len
        pieces.append(y[start:cut])
        start = cut
    pieces.append(y[start:])
    return pieces


def normalize(x: np.ndarray, target_dbfs: float = -20.0, peak: float = 0.95) -> np.ndarray:
    rms = float(np.sqrt(np.mean(x ** 2)))
    if rms < 1e-7:
        return x
    y = x * (10 ** (target_dbfs / 20) / rms)
    m = float(np.abs(y).max())
    return (y * (peak / m) if m > peak else y).astype(np.float32)


def check_quality(x_raw_mono: np.ndarray, piece: np.ndarray, sr: int, a: argparse.Namespace) -> str | None:
    clip_ratio = float(np.mean(np.abs(x_raw_mono) >= 0.99))
    if clip_ratio > a.max_clip_ratio:
        return f"клиппинг: {clip_ratio * 100:.2f}% сэмплов у предела (порог {a.max_clip_ratio * 100:.2f}%)"
    level = 20 * np.log10(float(np.sqrt(np.mean(piece ** 2))) + 1e-12)
    if level < a.min_level_db:
        return f"слишком тихо: {level:.1f} dBFS (порог {a.min_level_db} dBFS)"
    sec = len(piece) / sr
    if sec < a.clip_min:
        return f"слишком коротко: {sec:.1f} с речи (минимум {a.clip_min} с)"
    return None


def inside_git_repo(p: Path) -> Path | None:
    for parent in [p, *p.parents]:
        if (parent / ".git").exists():
            return parent
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, default=HERE / "samples", help="папка с .vba/.ogg (рекурсивно)")
    ap.add_argument("--wav-out", type=Path, default=HERE / "results" / "wav", help="куда класть полный WAV каждого файла")
    ap.add_argument("--ref-out", type=Path, default=HERE / "results" / "voice_ref",
                    help="папка референсов = VA_VOICE_REF (вне репозитория!)")
    ap.add_argument("--results", type=Path, default=HERE / "results")
    ap.add_argument("--sr", type=int, default=22050)
    ap.add_argument("--target-total", type=float, default=24.0, help="сколько секунд набрать (6-30)")
    ap.add_argument("--min-total", type=float, default=6.0)
    ap.add_argument("--max-total", type=float, default=30.0)
    ap.add_argument("--clip-min", type=float, default=2.0)
    ap.add_argument("--clip-max", type=float, default=12.0)
    ap.add_argument("--top-db", type=float, default=40.0)
    ap.add_argument("--min-level-db", type=float, default=-40.0, help="RMS речи ниже — «слишком тихо»")
    ap.add_argument("--max-clip-ratio", type=float, default=0.001)
    ap.add_argument("--ffmpeg", default="auto", help="auto | none | путь к ffmpeg (запасной декодер)")
    ap.add_argument("--accept-truncated", action="store_true", help="брать уцелевшую часть обрезанных Ogg (по умолчанию — ошибка)")
    ap.add_argument("--allow-in-repo", action="store_true", help="разрешить ref-out внутри git-репозитория (не надо)")
    a = ap.parse_args()

    rep = Report("E06-vba", a.results)
    rep.meta.update({"input": str(a.input), "ref_out": str(a.ref_out), "wav_out": str(a.wav_out)})
    if not a.input.is_dir():
        print(f"ОШИБКА: папка с .vba не найдена: {a.input}")
        return 3
    repo = inside_git_repo(a.ref_out.resolve())
    if repo and not a.allow_in_repo:
        print(f"ОШИБКА: папка референсов {a.ref_out} внутри git-репозитория {repo}. Игровое аудио в git не кладём — "
              f"укажите папку вне репо (например %LOCALAPPDATA%\\VoiceAssistant\\voices\\artem).")
        return 3
    ffmpeg = None if a.ffmpeg == "none" else (shutil.which("ffmpeg") if a.ffmpeg == "auto" else a.ffmpeg)
    rep.meta["ffmpeg"] = ffmpeg or "нет"

    files = sorted(p for p in a.input.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS)
    if not files:
        print(f"ОШИБКА: в {a.input} нет файлов .vba/.ogg")
        return 1
    a.wav_out.mkdir(parents=True, exist_ok=True)
    a.ref_out.mkdir(parents=True, exist_ok=True)
    for old in a.ref_out.glob("e06_*.wav"):  # only our own previous output
        old.unlink()

    t0 = time.monotonic()
    candidates: list[dict] = []
    table: list[dict] = []
    errors = 0
    for f in files:
        rel = str(f.relative_to(a.input))
        try:
            data, sr, how = decode(f, ffmpeg, a.accept_truncated)
        except DecodeError as e:
            errors += 1
            table.append({"file": rel, "status": "ошибка", "reason": str(e)})
            # WARN, not FAIL: a few broken files are expected; overall follows refs:total (exit 2 if any were skipped)
            rep.add(f"decode:{rel}", "WARN", f"Файл {rel}: {e} — пропущен, остальные обрабатываются")
            continue
        wav_path = a.wav_out / (f.stem + ".wav")
        sf.write(str(wav_path), data, sr, subtype="PCM_16")
        mono = data.mean(axis=1).astype(np.float32)
        rep.add(f"decode:{rel}", "PASS", f"{rel} → {wav_path.name}", seconds=round(len(mono) / sr, 2),
                sample_rate=sr, channels=data.shape[1], decoder=how)
        x = resample(mono, sr, a.sr)
        pieces = trim_and_split(x, a.sr, a.top_db, a.clip_max)
        if not pieces:
            table.append({"file": rel, "status": "отброшен", "reason": "тишина: речь не найдена"})
            continue
        for k, piece in enumerate(pieces):
            name = f"{f.stem}" + (f"#{k + 1}" if len(pieces) > 1 else "")
            reason = check_quality(x, piece, a.sr, a)
            if reason:
                table.append({"file": rel, "piece": name, "status": "отброшен", "reason": reason,
                              "seconds": round(len(piece) / a.sr, 2)})
                continue
            candidates.append({"file": rel, "piece": name, "audio": normalize(piece),
                               "seconds": round(len(piece) / a.sr, 2)})

    total = 0.0
    taken = 0
    for c in candidates:
        if total >= a.target_total:
            table.append({"file": c["file"], "piece": c["piece"], "status": "не нужен",
                          "reason": f"уже набрано {total:.1f} с из целевых {a.target_total:.0f}", "seconds": c["seconds"]})
            continue
        if total + c["seconds"] > a.max_total:
            table.append({"file": c["file"], "piece": c["piece"], "status": "не нужен",
                          "reason": f"превысит максимум {a.max_total:.0f} с", "seconds": c["seconds"]})
            continue
        taken += 1
        out = a.ref_out / f"e06_{taken:02d}_{c['piece'].replace('#', '_')}.wav"
        sf.write(str(out), c["audio"], a.sr, subtype="PCM_16")
        total += c["seconds"]
        table.append({"file": c["file"], "piece": c["piece"], "status": "взят", "reason": "", "seconds": c["seconds"],
                      "output": out.name})

    for row in table:
        if row["status"] == "отброшен":
            rep.add(f"quality:{row.get('piece', row['file'])}", "WARN", f"{row['file']}: отброшен — {row['reason']}")
    in_range = a.min_total <= total <= a.max_total
    rep.add("refs:total", "PASS" if in_range else "FAIL",
            f"референсы для XTTS: {taken} клипов, {total:.1f} с (цель {a.min_total:.0f}–{a.max_total:.0f} с)",
            ref_out=str(a.ref_out), seconds=round(total, 1))
    rep.meta["elapsed_s"] = round(time.monotonic() - t0, 1)
    rep.meta["table"] = table
    jp, tp = rep.write()

    md = ["| файл | кусок | статус | с | причина / выход |", "|---|---|---|---|---|"]
    for r in table:
        md.append(f"| {r['file']} | {r.get('piece', '')} | {r['status']} | {r.get('seconds', '')} | "
                  f"{r.get('reason') or r.get('output', '')} |")
    (a.results / "E06-clips.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (a.results / "E06-clips.json").write_text(json.dumps(table, ensure_ascii=False, indent=2), encoding="utf-8")

    code = 1 if not in_range else (2 if errors else 0)
    verdict = {0: "УСПЕХ", 2: "ЧАСТИЧНЫЙ УСПЕХ (есть битые/не-Ogg файлы)", 1: "НЕУДАЧА (мало чистой речи)"}[code]
    print(f"\nИтог E06: {verdict}. Файлов: {len(files)}, ошибок: {errors}, клипов взято: {taken}, {total:.1f} с.")
    print(f"VA_VOICE_REF={a.ref_out}")
    print(f"Отчёт: {jp}\n       {tp}\n       {a.results / 'E06-clips.md'}")
    return code


if __name__ == "__main__":
    sys.exit(main())
