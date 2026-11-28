#!/usr/bin/env python3
"""Download and unpack the wake-word model into the models dir (never into the repo). Stdlib only; Windows-friendly.

  python modules/voice/tools/download_wake_model.py vosk      # v1 default: vosk-model-small-ru-0.22 (~45 MB zip)
  python modules/voice/tools/download_wake_model.py sherpa    # alternative: sherpa-onnx ru streaming zipformer int8
  --models-dir DIR   (default: $VA_MODELS_DIR, else <data dir>/models, as in va_voice.config)
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

MODELS = {
    "vosk": {
        "url": "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip",
        "sha256": "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4",
        "subdir": "",
        "check": "vosk-model-small-ru-0.22/am/final.mdl",
    },
    "sherpa": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
               "sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16.tar.bz2",
        "sha256": "6ba68a01ff3c5445aaf2d61e9b97b026f1149dcc9049d11af3f44f55176341d8",
        "subdir": "kws",
        "check": "kws/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16/tokens.txt",
    },
}


def default_models_dir() -> Path:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from va_voice.config import default_models_dir as d  # noqa: PLC0415
        return d()
    except Exception:
        if env := os.environ.get("VA_MODELS_DIR"):
            return Path(env).expanduser()
        if sys.platform == "win32":
            return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VoiceAssistant" / "models"
        return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voice-assistant" / "models"


def download(url: str, dest: Path) -> str:
    h = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as f:  # noqa: S310 (fixed https URLs)
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done >> 20}/{total >> 20} MB", end="", file=sys.stderr)
    print(file=sys.stderr)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("engine", choices=sorted(MODELS))
    ap.add_argument("--models-dir", type=Path, default=None)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    spec = MODELS[a.engine]
    root = (a.models_dir or default_models_dir()).expanduser()
    if (root / spec["check"]).exists() and not a.force:
        print(f"already present: {root / spec['check']}")
        return 0
    target = root / spec["subdir"] if spec["subdir"] else root
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / spec["url"].rsplit("/", 1)[1]
        print(f"downloading {spec['url']}", file=sys.stderr)
        digest = download(spec["url"], archive)
        if digest != spec["sha256"]:
            print(f"sha256 mismatch: got {digest}, expected {spec['sha256']}", file=sys.stderr)
            return 2
        unpack = Path(tmp) / "unpack"
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as z:
                z.extractall(unpack)
        else:
            with tarfile.open(archive, "r:bz2") as t:
                t.extractall(unpack, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(unpack)
        for item in unpack.iterdir():
            dest = target / item.name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.move(str(item), str(dest))
    print(f"ok: {root / spec['check']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
