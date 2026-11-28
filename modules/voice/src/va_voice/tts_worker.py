"""TTS worker process: `python -m va_voice.tts_worker` (engine XTTS-v2 or Piper).

Runs torch + coqui-tts (or onnxruntime + Piper) in its own process so the voice module never imports
them: unloading TTS is killing this process, which returns all RAM/VRAM (CUDA libraries and onnxruntime
arenas cannot be released in-process). Imports only stdlib here and in va_voice.refaudio, so it can run
under another interpreter (tts.xtts.python).

Protocol. Requests: one JSON object per line on stdin.
  {"op": "load", "engine": "xtts", ...} -> {"type": "ready", device, sample_rate, latents, ref_seconds, warnings}
  {"op": "load", "engine": "piper", "model": path} -> {"type": "ready", sample_rate}
  {"op": "synth", "id", "text", "params"} -> {"type": "audio", "id", "n"} + n bytes int16 LE mono (repeated),
                                     then {"type": "done", "id", "status": "ok" | "cancelled"}
  {"op": "cancel", "id"}         (handled while a synth is running)
  {"op": "quit"}
Responses: a JSON header line on the original stdout followed by `n` raw bytes. Failures:
  {"type": "error", "id"?, "code", "message"}. EOF on stdin (parent died) exits the worker.
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, BinaryIO

SAMPLE_RATE = 24000


class Channel:
    def __init__(self, out: BinaryIO):
        self.out = out
        self.lock = threading.Lock()

    def send(self, header: dict[str, Any], payload: bytes = b"") -> None:
        header = {**header, "n": len(payload)}
        with self.lock:
            self.out.write(json.dumps(header, ensure_ascii=False).encode() + b"\n")
            if payload:
                self.out.write(payload)
            self.out.flush()


class Worker:
    def __init__(self, chan: Channel):
        self.chan = chan
        self.model: Any = None
        self.gpt_cond_latent: Any = None
        self.speaker_embedding: Any = None
        self.device = "cpu"
        self.language = "ru"
        self.cancelled: set[str] = set()
        self.engine = "xtts"
        self.piper: Any = None
        self.sample_rate = SAMPLE_RATE

    # ---- load ----
    def load(self, req: dict[str, Any]) -> dict[str, Any]:
        if req.get("engine") == "piper":
            return self.load_piper(req)
        return self.load_xtts(req)

    def load_piper(self, req: dict[str, Any]) -> dict[str, Any]:
        t0 = time.monotonic()
        try:
            import piper
        except ImportError as e:
            return {"type": "error", "code": "piper_missing", "message": str(e)}
        self.engine = "piper"
        self.piper = piper
        self.model = piper.PiperVoice.load(req["model"])
        self.sample_rate = int(self.model.config.sample_rate)
        return {"type": "ready", "engine": "piper", "device": "cpu", "sample_rate": self.sample_rate,
                "total_s": round(time.monotonic() - t0, 2)}

    def load_xtts(self, req: dict[str, Any]) -> dict[str, Any]:
        t0 = time.monotonic()
        import torch
        want = req.get("device", "auto")
        if want in ("auto", "cuda") and not torch.cuda.is_available():
            return {"type": "error", "code": "no_cuda",
                    "message": f"CUDA is not available to torch {torch.__version__} "
                               f"(cuda build: {torch.version.cuda}); XTTS on CPU is too slow for live speech"}
        self.device = "cuda" if want in ("auto", "cuda") else "cpu"
        try:
            from TTS.tts.configs.xtts_config import XttsConfig
            from TTS.tts.models.xtts import Xtts
        except ImportError as e:
            return {"type": "error", "code": "coqui_tts_missing", "message": f"{e}"}

        model_dir = Path(req["model_dir"])
        if not (model_dir / "model.pth").is_file() or not (model_dir / "config.json").is_file():
            return {"type": "error", "code": "xtts_model_missing",
                    "message": f"XTTS-v2 files not found in {model_dir} (need config.json, model.pth, vocab.json). "
                               "Run modules/voice/scripts/fetch_voice_models.py --xtts"}
        cfg = XttsConfig()
        cfg.load_json(str(model_dir / "config.json"))
        model = Xtts(cfg)
        model.load_checkpoint(cfg, checkpoint_dir=str(model_dir), eval=True,
                              use_deepspeed=bool(req.get("use_deepspeed", False)))
        model.to(self.device)
        self.model = model
        self.language = req.get("language", "ru")
        t_model = time.monotonic() - t0

        latents_state, ref_seconds, warnings = self._latents(req)
        return {"type": "ready", "device": self.device, "sample_rate": SAMPLE_RATE, "latents": latents_state,
                "ref_seconds": ref_seconds, "warnings": warnings, "torch": torch.__version__,
                "gpu": torch.cuda.get_device_name(0) if self.device == "cuda" else None,
                "load_s": round(t_model, 1), "total_s": round(time.monotonic() - t0, 1)}

    def _latents(self, req: dict[str, Any]) -> tuple[str, float, list[str]]:
        import torch

        from va_voice.refaudio import preprocess_references
        cache_dir = Path(req["cache_dir"])
        cache_file = cache_dir / f"{req['cache_key']}.pt"
        if cache_file.is_file():
            try:
                d = torch.load(str(cache_file), map_location=self.device, weights_only=True)
                self.gpt_cond_latent = d["gpt_cond_latent"].to(self.device)
                self.speaker_embedding = d["speaker_embedding"].to(self.device)
                return "cached", float(d.get("ref_seconds", 0.0)), []
            except Exception as e:  # corrupt cache: recompute
                print(f"tts_worker: bad latents cache {cache_file}: {e}", file=sys.stderr)

        p = req["cond"]
        prepared, warnings = preprocess_references(req["references"], cache_dir / f"{req['cache_key']}-refs",
                                                   sample_rate=p["load_sr"], top_db=p["trim_db"])
        if not prepared:
            raise RuntimeError("no usable voice reference after preprocessing: " + "; ".join(warnings))
        gpt, spk = self.model.get_conditioning_latents(
            audio_path=[r.path for r in prepared], max_ref_length=p["max_ref_length"],
            gpt_cond_len=p["gpt_cond_len"], gpt_cond_chunk_len=p["gpt_cond_chunk_len"],
            librosa_trim_db=None, sound_norm_refs=False, load_sr=p["load_sr"])
        self.gpt_cond_latent, self.speaker_embedding = gpt, spk
        ref_seconds = round(sum(r.seconds for r in prepared), 2)
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(".tmp")
        torch.save({"gpt_cond_latent": gpt.cpu(), "speaker_embedding": spk.cpu(), "ref_seconds": ref_seconds,
                    "sources": [r.source for r in prepared]}, str(tmp))
        os.replace(tmp, cache_file)
        return "computed", ref_seconds, warnings

    # ---- synth ----
    def synth(self, req: dict[str, Any]) -> None:
        if self.engine == "piper":
            return self.synth_piper(req)
        import numpy as np
        import torch
        uid, text, p = req["id"], req["text"], dict(req.get("params", {}))
        stream = bool(p.pop("stream", True))
        chunk = int(p.pop("stream_chunk_size", 20))
        lang = p.pop("language", self.language)
        if self.model is None:
            self.chan.send({"type": "error", "id": uid, "code": "not_loaded", "message": "load first"})
            return

        def to_pcm(wav: Any) -> bytes:
            a = wav.detach().float().cpu().numpy() if isinstance(wav, torch.Tensor) else np.asarray(wav, np.float32)
            return (np.clip(a.reshape(-1), -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

        with torch.inference_mode():
            if stream:
                for wav in self.model.inference_stream(text, lang, self.gpt_cond_latent, self.speaker_embedding,
                                                       stream_chunk_size=chunk, **p):
                    if uid in self.cancelled:
                        break
                    self.chan.send({"type": "audio", "id": uid}, to_pcm(wav))
            else:
                out = self.model.inference(text, lang, self.gpt_cond_latent, self.speaker_embedding, **p)
                if uid not in self.cancelled:
                    self.chan.send({"type": "audio", "id": uid}, to_pcm(out["wav"]))
        status = "cancelled" if uid in self.cancelled else "ok"
        self.cancelled.discard(uid)
        self.chan.send({"type": "done", "id": uid, "status": status})


    def synth_piper(self, req: dict[str, Any]) -> None:
        uid, text, p = req["id"], req["text"], req.get("params", {})
        length_scale = float(p.get("length_scale", 1.0))
        if hasattr(self.piper, "SynthesisConfig"):  # piper-tts >= 1.3
            syn = self.piper.SynthesisConfig(length_scale=length_scale)
            for c in self.model.synthesize(text, syn_config=syn):
                if uid in self.cancelled:
                    break
                self.chan.send({"type": "audio", "id": uid}, c.audio_int16_bytes)
        else:  # piper-tts 1.2
            self.chan.send({"type": "audio", "id": uid},
                           b"".join(self.model.synthesize_stream_raw(text, length_scale=length_scale)))
        status = "cancelled" if uid in self.cancelled else "ok"
        self.cancelled.discard(uid)
        self.chan.send({"type": "done", "id": uid, "status": status})


def main() -> None:
    proto = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())  # library prints must not corrupt the protocol
    sys.stdout = sys.stderr
    chan = Channel(proto)
    worker = Worker(chan)
    jobs: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def reader() -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except ValueError:
                continue
            if req.get("op") == "cancel":
                worker.cancelled.add(str(req.get("id")))
            else:
                jobs.put(req)
        jobs.put(None)  # EOF: parent closed stdin or died

    threading.Thread(target=reader, daemon=True).start()
    chan.send({"type": "hello", "pid": os.getpid(), "python": sys.version.split()[0]})
    while True:
        req = jobs.get()
        if req is None or req.get("op") == "quit":
            break
        try:
            if req["op"] == "load":
                chan.send(worker.load(req))
            elif req["op"] == "synth":
                worker.synth(req)
        except Exception as e:
            traceback.print_exc()
            oom = "out of memory" in str(e).lower()
            if req.get("op") == "load":
                code = "no_cuda" if "cuda" in str(e).lower() and "not available" in str(e).lower() else (
                    "xtts_load_failed" if worker.engine == "xtts" else "piper_load_failed")
            else:
                code = "cuda_oom" if oom else "xtts_failed" if worker.engine == "xtts" else "exception"
            if oom and req.get("op") == "load":
                code = "xtts_load_failed" if worker.engine == "xtts" else code
            chan.send({"type": "error", "id": req.get("id"), "code": code, "message": f"{type(e).__name__}: {e}"})
    proto.close()
    os._exit(0)  # skip slow torch/CUDA teardown


if __name__ == "__main__":
    main()
