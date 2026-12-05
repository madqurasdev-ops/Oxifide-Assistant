"""Hand-off of recorded commands from the voice-wake process to the heavy voice process (same module, two processes).

voice-wake writes ``<dir>/<utterance_id>.wav`` (16 kHz s16le mono) after the wake word and reports it with
``voice/vad {state: "silence", utterance_id, duration_s}``; the host then calls ``transcribe(utterance_id)`` on the
heavy process, which finds the file here. Raw PCM never crosses MCP (contract voice.json, audio_channel).
Stdlib only: imported by the light wake process.
"""
from __future__ import annotations

import os
import re
import tempfile
import wave
from pathlib import Path

KEEP_FILES = 8
_ID_RE = re.compile(r"^[0-9a-f]{8,32}$")


def utterance_dir() -> Path:
    if env := os.environ.get("VA_VOICE_UTTERANCE_DIR"):
        return Path(env).expanduser()
    return Path(tempfile.gettempdir()) / "va-voice-utterances"


def utterance_path(utterance_id: str) -> Path:
    if not _ID_RE.match(utterance_id or ""):
        raise ValueError(f"Bad utterance_id: {utterance_id!r}")
    return utterance_dir() / f"{utterance_id}.wav"


def save_utterance(utterance_id: str, pcm: bytes, rate: int) -> Path:
    path = utterance_path(utterance_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm)
    os.replace(tmp, path)  # the heavy process never sees a half-written file
    _prune(path.parent)
    return path


def load_utterance(utterance_id: str) -> bytes | None:
    """PCM of a hand-off file, or None if there is none (unknown / pruned / malformed id)."""
    if not _ID_RE.match(utterance_id or ""):
        return None
    path = utterance_path(utterance_id)
    if not path.is_file():
        return None
    with wave.open(str(path), "rb") as f:
        return f.readframes(f.getnframes())


def _prune(d: Path) -> None:
    files = sorted(d.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[KEEP_FILES:]:
        old.unlink(missing_ok=True)
