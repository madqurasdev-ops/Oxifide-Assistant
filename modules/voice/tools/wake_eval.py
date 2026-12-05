#!/usr/bin/env python3
"""Wake-word eval over the acceptance corpus (manifest.json of the test WAV set).

One process per wav (the Vosk recognizer carries state between files inside a process), 80 ms blocks like the mic loop.

  wake_eval.py <voice-module-dir> <models-dir> <manifest.json> "NAME=key=val,key=val" ... [--out table.md]

Variant keys: engine=vosk|sherpa, garb=builtin|none|<words file>, thr=<float>, kw=артём+другое, extra=<w1+w2> (more filler words),
partial_confirm_ms=<int>. Internal worker mode: wake_eval.py --one <module-dir> <models-dir> <wav> <variant>
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BLOCK = 2560  # 80 ms of 16 kHz mono s16


def parse_variant(spec: str) -> dict[str, str]:
    return dict(kv.split("=", 1) for kv in spec.split(",")) if spec else {}


def worker(mod: str, models: str, wav: str, variant: str) -> None:
    sys.path.insert(0, f"{mod}/src")
    os.environ["VA_MODELS_DIR"] = models
    from va_voice import wake_engines as we
    from va_voice.config import load_config

    cfg, v = load_config(), parse_variant(variant)
    if "engine" in v:
        cfg.wake.engine, cfg.wake.threshold = v["engine"], None
        cfg.wake.__post_init__()
    if "garb" in v:
        cfg.wake.vosk_garbage = v["garb"]
    if "thr" in v:
        cfg.wake.threshold = float(v["thr"])
    if "kw" in v:
        cfg.wake.keywords = v["kw"].split("+")
    if "partial_confirm_ms" in v:
        cfg.wake.partial_confirm_ms = int(v["partial_confirm_ms"])
    if "extra" in v:
        orig = we.read_words
        we.read_words = lambda p: [*orig(p), *v["extra"].split("+")]
    with contextlib.redirect_stderr(io.StringIO()):  # vosk warns about words missing from its vocabulary
        spotter = we.build_spotter(cfg)
    ends: list[float] = []
    if hasattr(spotter, "_final"):  # vosk: remember where the keyword ended (latency = hit time - word end)
        final = spotter._final

        def spy(result: dict) -> object:
            ends.extend(x["end"] for x in result.get("result", []) if x.get("word") in spotter.keywords)
            return final(result)

        spotter._final = spy  # type: ignore[method-assign]
    with wave.open(wav) as f:
        data = f.readframes(f.getnframes())
    pos, hit = 0, None
    while hit is None and pos < len(data) + 3 * 32000:  # the file, then 3 s of silence
        hit = spotter.process(data[pos:pos + BLOCK].ljust(BLOCK, b"\0"))
        pos += BLOCK
    out: dict = {"hit": bool(hit)}
    if hit:
        out.update(score=hit.score, hit_at_s=round(pos / 32000, 2), word_end_s=ends[-1] if ends else None)
    print(json.dumps(out))


def run_variant(mod: str, models: str, base: Path, manifest: list[dict], variant: str) -> list[dict]:
    def one(item: dict) -> dict:
        cmd = [f"{mod}/.venv/bin/python", __file__, "--one", mod, models, str(base / item["file_16k"]), variant]
        r = subprocess.run(cmd, capture_output=True, text=True)
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"hit": None, "err": r.stderr[-300:]}

    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(one, manifest))


def table(manifest: list[dict], rows: dict[str, list[dict]]) -> str:
    def short(m: dict) -> str:
        return m["file_16k"].replace("_16k.wav", "")

    lines = ["| variant | found (must) | false (must_not) | missed | false alarms | median latency after the word, s |",
             "|---|---|---|---|---|---|"]
    for name, res in rows.items():
        pairs = list(zip(manifest, res, strict=True))
        must = [(m, r) for m, r in pairs if m["expected_wake"] == "must"]
        neg = [(m, r) for m, r in pairs if m["expected_wake"] != "must"]
        fp = [m for m, r in neg if r.get("hit")]
        lat = sorted(r["hit_at_s"] - r["word_end_s"] for _, r in must if r.get("hit") and r.get("word_end_s") is not None)
        med = f"{lat[len(lat) // 2]:.2f}" if lat else "n/a"
        missed = [short(m) for m, r in must if not r.get("hit")]
        found = len(must) - len(missed)
        lines.append(f"| {name} | {found}/{len(must)} | {len(fp)}/{len(neg)} | {', '.join(missed) or '-'} | "
                     f"{', '.join(short(m) for m in fp) or '-'} | {med} |")
    return "\n".join(lines)


def main() -> None:
    args = sys.argv[1:]
    if args[0] == "--one":
        worker(*args[1:5])
        return
    out = None
    if "--out" in args:
        i = args.index("--out")
        out, args = args[i + 1], args[:i] + args[i + 2:]
    mod, models, manifest_path, *specs = args
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    rows = {}
    for spec in specs:
        name, _, variant = spec.partition("=")
        rows[name] = run_variant(mod, models, Path(manifest_path).parent, manifest, variant)
    text = table(manifest, rows)
    print(text)
    if out:
        Path(out).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
