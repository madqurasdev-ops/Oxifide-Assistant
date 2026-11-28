"""E05: сколько секунд речи в референсах VA_VOICE_REF (файл, папка или несколько путей через ; / :). Только числа."""
from __future__ import annotations

import os
import sys
import wave
from pathlib import Path

from _kit import emit


def seconds(p: Path) -> float | None:
    try:
        with wave.open(str(p), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        pass
    try:
        import soundfile as sf
        i = sf.info(str(p))
        return i.frames / float(i.samplerate)
    except Exception:
        return None


def main() -> int:
    raw = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("VA_VOICE_REF", "")
    parts = [x for x in raw.replace(";", os.pathsep).split(os.pathsep) if x]
    files: list[Path] = []
    for x in parts:
        p = Path(x)
        if p.is_dir():
            files += sorted(q for q in p.iterdir() if q.suffix.lower() in {".wav", ".flac", ".ogg", ".mp3"})
        elif p.is_file():
            files.append(p)
    secs = [seconds(f) for f in files]
    emit({"ok": True, "files": len(files), "seconds": round(sum(s for s in secs if s), 1), "unreadable": sum(1 for s in secs if s is None)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
