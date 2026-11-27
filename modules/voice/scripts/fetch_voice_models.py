#!/usr/bin/env python3
"""Download TTS models into the models dir (OUTSIDE the repo). Stdlib only.

  python fetch_voice_models.py --piper                 # ru_RU-denis-medium (male) Piper fallback, ~63 MB
  python fetch_voice_models.py --piper --voice dmitri  # alternative male voice
  python fetch_voice_models.py --xtts                  # XTTS-v2, ~1.9 GB; needs COQUI_TOS_AGREED=1 or --agree-cpml

Models dir: --models-dir, else $VA_MODELS_DIR, else $VA_DATA_DIR/models, else
%LOCALAPPDATA%\\VoiceAssistant\\models (Windows) / ~/.local/share/voice-assistant/models.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import urllib.request
from pathlib import Path

HF = "https://huggingface.co"
PIPER_REPO = "rhasspy/piper-voices"
PIPER_VOICES = {"denis": "ru/ru_RU/denis/medium/ru_RU-denis-medium",
                "dmitri": "ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium"}
XTTS_REPOS = ["coqui/XTTS-v2", "tts-hub/XTTS-v2"]  # official, then the mirror coqui-tts 0.28 uses
XTTS_FILES = ["config.json", "vocab.json", "speakers_xtts.pth", "LICENSE.txt", "model.pth"]
CPML = "https://coqui.ai/cpml"


def default_models_dir() -> Path:
    if env := os.environ.get("VA_MODELS_DIR"):
        return Path(env).expanduser()
    if env := os.environ.get("VA_DATA_DIR"):
        return Path(env).expanduser() / "models"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VoiceAssistant" / "models"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voice-assistant" / "models"


def download(url: str, dst: Path, force: bool = False) -> None:
    if dst.exists() and dst.stat().st_size > 0 and not force:
        print(f"  ok (exists) {dst.name}")
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "oxifide-assistant/0.1"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {dst.name}: {done >> 20}/{total >> 20} MB", end="", flush=True)
    print(f"\r  ok {dst.name} ({done >> 20} MB)          ")
    os.replace(tmp, dst)


def fetch_piper(models: Path, voice: str, force: bool) -> None:
    path = PIPER_VOICES[voice]
    print(f"Piper {voice} -> {models}")
    for ext in (".onnx", ".onnx.json"):
        download(f"{HF}/{PIPER_REPO}/resolve/main/{path}{ext}", models / (Path(path).name + ext), force)


def fetch_xtts(models: Path, agree: bool, force: bool) -> None:
    if not (agree or os.environ.get("COQUI_TOS_AGREED") == "1"):
        sys.exit(f"XTTS-v2 is under the Coqui Public Model License (non-commercial): {CPML}\n"
                 "Re-run with --agree-cpml or set COQUI_TOS_AGREED=1 if you agree.")
    dst = models / "xtts_v2"
    print(f"XTTS-v2 -> {dst}")
    last: Exception | None = None
    for repo in XTTS_REPOS:
        try:
            for name in XTTS_FILES:
                download(f"{HF}/{repo}/resolve/main/{name}", dst / name, force)
            (dst / "tos_agreed.txt").write_text("I have read, understood and agreed to the Terms and Conditions.")
            return
        except Exception as e:  # try the mirror
            last = e
            print(f"\n  {repo} failed: {e}")
    sys.exit(f"XTTS-v2 download failed: {last}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--piper", action="store_true", help="Piper ru_RU fallback voice")
    ap.add_argument("--voice", choices=sorted(PIPER_VOICES), default="denis")
    ap.add_argument("--xtts", action="store_true", help="XTTS-v2 (CPML licence)")
    ap.add_argument("--agree-cpml", action="store_true", help="accept the Coqui Public Model License")
    ap.add_argument("--models-dir", type=Path, default=None)
    ap.add_argument("--force", action="store_true", help="re-download existing files")
    a = ap.parse_args()
    if not (a.piper or a.xtts):
        a.piper = True
    models = (a.models_dir or default_models_dir()).expanduser().resolve()
    here = Path(__file__).resolve()
    repo_root = next((p for p in here.parents if (p / ".git").exists()), None)
    if repo_root and models.is_relative_to(repo_root):
        sys.exit(f"Refusing to download models into the repository ({models}). Use a folder outside it.")
    if shutil.disk_usage(models.anchor or "/").free < (3 << 30) and a.xtts:
        print("warning: less than 3 GB free disk space")
    if a.piper:
        fetch_piper(models, a.voice, a.force)
    if a.xtts:
        fetch_xtts(models, a.agree_cpml, a.force)
    print("done.")


if __name__ == "__main__":
    main()
