"""Reference clips for XTTS zero-shot cloning: discovery, cache key (stdlib only) and preprocessing (numpy).

Preprocessing runs inside the XTTS worker (numpy/soundfile/scipy come with coqui-tts); the voice
process itself only needs `collect_reference_files` and `latents_cache_key`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("va_voice.refaudio")
AUDIO_EXTS = {".wav", ".flac", ".ogg", ".mp3"}
MIN_TOTAL_S = 6.0
MAX_TOTAL_S = 30.0
CACHE_VERSION = 1


def reference_spec(configured: str) -> str:
    """VA_VOICE_REF (env) wins over tts.xtts.reference (config)."""
    return os.environ.get("VA_VOICE_REF", "").strip() or (configured or "").strip()


def collect_reference_files(spec: str) -> list[Path]:
    """`spec` is a file, a folder (its audio files, non-recursive) or several of them joined by os.pathsep."""
    files: list[Path] = []
    for part in filter(None, (p.strip().strip('"') for p in spec.split(os.pathsep))):
        p = Path(part).expanduser()
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXTS)
        elif p.is_file() and p.suffix.lower() in AUDIO_EXTS:
            files.append(p)
        else:
            log.warning("voice reference not found or not audio: %s", p)
    seen: set[Path] = set()
    return [f for f in files if not (f.resolve() in seen or seen.add(f.resolve()))]


def _file_digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def latents_cache_key(files: list[Path], params: dict[str, Any]) -> str:
    """Content hash of the clips (order-independent) + every parameter that changes the latents."""
    payload = {
        "v": CACHE_VERSION,
        "files": sorted(_file_digest(f) for f in files),
        "params": params,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]


# ---------------- preprocessing (numpy; worker side) ----------------

@dataclass
class PreparedRef:
    source: str
    path: str
    seconds: float


def load_mono(path: str | Path) -> tuple[Any, int]:
    import numpy as np
    import soundfile as sf
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return np.ascontiguousarray(data.mean(axis=1), dtype=np.float32), int(sr)


def resample(x: Any, sr: int, target: int) -> Any:
    import numpy as np
    if sr == target or len(x) == 0:
        return x.astype(np.float32)
    try:
        from math import gcd

        from scipy.signal import resample_poly
        g = gcd(sr, target)
        return resample_poly(x, target // g, sr // g).astype(np.float32)
    except ImportError:  # linear fallback, good enough for conditioning
        n = int(round(len(x) * target / sr))
        return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def trim_silence(x: Any, sr: int, top_db: float = 40.0, frame_ms: int = 20,
                 edge_keep_ms: int = 100, max_pause_ms: int = 600, pause_keep_ms: int = 300) -> Any:
    """Cut leading/trailing silence and shorten inner pauses longer than max_pause_ms."""
    import numpy as np
    if len(x) == 0:
        return x
    frame = max(1, sr * frame_ms // 1000)
    n = len(x) // frame
    if n == 0:
        return x
    rms = np.sqrt(np.mean(x[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    voiced = 20 * np.log10(rms / (rms.max() + 1e-12)) > -top_db
    if not voiced.any():
        return x[:0]
    idx = np.flatnonzero(voiced)
    keep = edge_keep_ms // frame_ms
    first, last = max(0, idx[0] - keep), min(n, idx[-1] + 1 + keep)
    max_pause, pause_keep = max_pause_ms // frame_ms, pause_keep_ms // frame_ms
    keep_frame = np.ones(n, dtype=bool)
    i = first
    while i < last:  # inner silent runs longer than max_pause keep only pause_keep frames
        if voiced[i]:
            i += 1
            continue
        j = i
        while j < last and not voiced[j]:
            j += 1
        if j - i > max_pause:
            keep_frame[i + pause_keep:j] = False
        i = j
    chunks = [x[k * frame:(k + 1) * frame] for k in range(first, last) if keep_frame[k]]
    return np.concatenate(chunks) if chunks else x[:0]


def normalize(x: Any, target_dbfs: float = -20.0, peak: float = 0.95) -> Any:
    """RMS to target_dbfs, then limit the peak so nothing clips."""
    import numpy as np
    if len(x) == 0:
        return x
    rms = float(np.sqrt(np.mean(x ** 2)))
    if rms < 1e-6:
        return x
    y = x * (10 ** (target_dbfs / 20) / rms)
    m = float(np.abs(y).max())
    if m > peak:
        y = y * (peak / m)
    return y.astype(np.float32)


def preprocess_references(files: list[str | Path], out_dir: str | Path, sample_rate: int = 22050,
                          top_db: float = 40.0, min_clip_s: float = 1.0) -> tuple[list[PreparedRef], list[str]]:
    """mono -> resample -> trim silence -> normalize -> 16-bit WAV in out_dir. Returns (clips, warnings)."""
    import soundfile as sf
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    prepared: list[PreparedRef] = []
    warnings: list[str] = []
    for i, f in enumerate(files):
        try:
            x, sr = load_mono(f)
        except Exception as e:  # unreadable clip: skip, keep the rest
            warnings.append(f"cannot read {Path(f).name}: {e}")
            continue
        y = normalize(trim_silence(resample(x, sr, sample_rate), sample_rate, top_db))
        sec = len(y) / sample_rate
        if sec < min_clip_s:
            warnings.append(f"{Path(f).name}: only {sec:.1f}s of speech after trimming, skipped")
            continue
        dst = out / f"ref{i:02d}.wav"
        sf.write(str(dst), y, sample_rate, subtype="PCM_16")
        prepared.append(PreparedRef(str(f), str(dst), round(sec, 2)))
    total = sum(p.seconds for p in prepared)
    warnings += total_warnings(total)
    return prepared, warnings


def total_warnings(total_s: float) -> list[str]:
    if total_s < MIN_TOTAL_S:
        return [f"voice references total {total_s:.1f}s < {MIN_TOTAL_S:.0f}s: clone will be unstable, add clean clips"]
    if total_s > MAX_TOTAL_S:
        return [f"voice references total {total_s:.1f}s > {MAX_TOTAL_S:.0f}s: XTTS uses only the first "
                f"{MAX_TOTAL_S:.0f}s for the GPT latents; pick the cleanest clips"]
    return []
