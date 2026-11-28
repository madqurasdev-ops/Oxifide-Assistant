"""Synthetic .vba test fixtures for E06 (NO game audio): Piper speech -> Ogg Vorbis -> *.vba.

  python make_synthetic_vba.py --piper-model <models>\\ru_RU-dmitri-medium.onnx --out samples

Creates: 4 good clips (~5-9 s), 1 long clip (~20 s, gets split), 1 clipped, 1 too quiet, 1 too short,
1 broken (truncated Ogg), 1 non-Ogg. Needs piper-tts, numpy, soundfile (voice venv).
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import wave
from pathlib import Path

PHRASES = {
    "artem_01_good": "Меня зовут Артём. Я вырос на станции ВДНХ и почти не помню, как выглядело небо до войны.",
    "artem_02_good": "Наверху радиация и твари. Без противогаза и запасных фильтров туда лучше не соваться.",
    "artem_03_good": "Хантер сказал, что если он не вернётся, я должен дойти до Полиса и всё рассказать.",
    "artem_04_good": "В туннелях всегда кажется, что кто-то смотрит из темноты. Я стараюсь не оборачиваться.",
    "artem_05_long": ("Когда я был маленьким, отчим рассказывал мне про город наверху. Про улицы, полные людей, "
                      "про солнце и деревья. Я слушал и не верил. Потом пришли чёрные, и станция начала гибнуть. "
                      "Тогда я понял, что больше не могу просто сидеть и ждать. Я взял автомат и ушёл в туннель."),
    "artem_06_clipped": "Патроны на исходе, фильтр почти забит, нужно двигаться дальше.",
    "artem_07_quiet": "Тише. Слышишь? Там, за поворотом, кто-то есть.",
    "artem_08_short": "Да.",
}


def synth(voice, text: str):
    import numpy as np
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        voice.synthesize_wav(text, w)
    buf.seek(0)
    with wave.open(buf, "rb") as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
    return x, sr


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--piper-model", required=True, help="path to ru_RU-*.onnx (+ .onnx.json next to it)")
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("samples"))
    a = ap.parse_args()
    import numpy as np
    import soundfile as sf
    from piper import PiperVoice
    voice = PiperVoice.load(str(a.piper_model))
    a.out.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for name, text in PHRASES.items():
        x, sr = synth(voice, text)
        pad = np.zeros(int(sr * 0.4), dtype="float32")  # some leading/trailing silence to trim
        x = np.concatenate([pad, x, pad])
        if name.endswith("_clipped"):
            x = np.clip(x * 12.0, -1.0, 1.0)
        elif name.endswith("_quiet"):
            x = x * 10 ** (-48 / 20) / max(1e-6, float(np.abs(x).max()))
        stereo = np.stack([x, x * 0.98], axis=1)  # game files are often stereo: exercise down-mix
        path = a.out / f"{name}.vba"
        sf.write(str(path), stereo, sr, format="OGG", subtype="VORBIS")
        sizes[name] = (len(x) / sr, path.stat().st_size)
    good = (a.out / "artem_02_good.vba").read_bytes()
    (a.out / "artem_90_broken.vba").write_bytes(good[: len(good) // 3])  # truncated Ogg
    (a.out / "artem_91_not_ogg.vba").write_bytes(b"RIFF\x00\x00\x00\x00WAVEthis is not an ogg file" + os.urandom(2048))
    for n, (sec, size) in sizes.items():
        print(f"{n}.vba  {sec:5.1f} s  {size} B")
    print("artem_90_broken.vba (truncated), artem_91_not_ogg.vba (RIFF garbage)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
