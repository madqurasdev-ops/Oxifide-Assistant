"""Wake-word engines behind one tiny interface (imports are lazy; nothing heavy at module import).

Each spotter takes 80 ms blocks of 16 kHz mono int16 PCM and returns a ``Hit`` when the keyword is heard.
* ``VoskSpotter`` (v1 default): Kaldi small-ru model in grammar mode: keywords + filler words + [unk].
* ``SherpaSpotter``: sherpa-onnx KeywordSpotter (streaming zipformer transducer), lighter in RAM.
* ``OwwSpotter``: openWakeWord (optional, heavy import).
"""
from __future__ import annotations

import contextlib
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import SAMPLE_RATE, VoiceConfig
from .lazy import require

log = logging.getLogger("va_voice.wake")

DATA_DIR = Path(__file__).resolve().parent / "resources"
BUILTIN_GARBAGE = DATA_DIR / "wake_garbage_ru.txt"
DOWNLOAD_HINT = "Run: python modules/voice/tools/download_wake_model.py {engine}  (see modules/voice/docs/WAKE-ARTEM.md)"


class WakeModelMissing(FileNotFoundError):
    """The configured wake-word model is not on disk (models are never committed to the repo)."""


@dataclass
class Hit:
    phrase: str
    score: float
    # Audio after the keyword that was already heard in the same breath ("Артём, который час?"), if any.
    tail: bytes = b""


def read_words(path: Path) -> list[str]:
    words: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        words += line.split("#", 1)[0].split()
    return words


class VoskSpotter:
    """Grammar-mode Vosk. Final results carry per-word confidence (SetWords) compared with ``threshold``."""

    MAX_BUFFER_S = 30.0

    def __init__(self, cfg: VoiceConfig):
        w = cfg.wake
        model_dir = cfg.resolve_model(w.vosk_model)
        if not (model_dir / "am" / "final.mdl").exists():
            raise WakeModelMissing(f"Vosk model not found in {model_dir}. " + DOWNLOAD_HINT.format(engine="vosk"))
        self.vosk = require("vosk", "wake")
        self.vosk.SetLogLevel(-1)
        self.keywords = {k.lower() for k in w.keywords}
        if not self.keywords:
            raise ValueError("wake.keywords is empty: configure at least one keyword (e.g. \"артём\")")
        self.threshold = float(w.threshold)
        self.partial_confirm_bytes = int(w.partial_confirm_ms) * SAMPLE_RATE * 2 // 1000
        garbage: list[str] = []
        if w.vosk_garbage == "builtin":
            garbage = read_words(BUILTIN_GARBAGE)
        elif w.vosk_garbage and w.vosk_garbage != "none":
            garbage = read_words(Path(w.vosk_garbage).expanduser())
        words = list(dict.fromkeys([*sorted(self.keywords), *(g for g in garbage if g not in self.keywords)]))
        self.grammar = json.dumps([*words, "[unk]"], ensure_ascii=False)
        self.model = self.vosk.Model(str(model_dir))
        self._new_recognizer()

    def _new_recognizer(self) -> None:
        self.rec = self.vosk.KaldiRecognizer(self.model, SAMPLE_RATE, self.grammar)
        self.rec.SetWords(True)
        self._fed = 0  # bytes fed to this recognizer
        self._buf = bytearray()  # audio since the last final result
        self._buf_start = 0  # byte offset of _buf in the recognizer timeline
        self._partial_since: int | None = None  # _fed when the keyword first showed up in the current partial

    def process(self, block: bytes) -> Hit | None:
        self._buf += block
        self._fed += len(block)
        if not self.rec.AcceptWaveform(block):
            if self.partial_confirm_bytes and (hit := self._partial_hit()):
                return hit
            if len(self._buf) > self.MAX_BUFFER_S * SAMPLE_RATE * 2:  # never ending "speech": drop old audio
                cut = len(self._buf) - int(self.MAX_BUFFER_S * SAMPLE_RATE * 2)
                del self._buf[:cut]
                self._buf_start += cut
            return None
        return self._final(json.loads(self.rec.Result()))

    def _partial_hit(self) -> Hit | None:
        """Early decision: keyword in the partial for `partial_confirm_ms` -> finalize now, then the normal conf check."""
        words = json.loads(self.rec.PartialResult()).get("partial", "").split()
        if not self.keywords.intersection(words):
            self._partial_since = None
            return None
        if self._partial_since is None:
            self._partial_since = self._fed
        if self._fed - self._partial_since < self.partial_confirm_bytes:
            return None
        return self._final(json.loads(self.rec.FinalResult()))

    def _final(self, result: dict[str, Any]) -> Hit | None:
        hit = None
        for word in result.get("result", []):
            if word.get("word") in self.keywords and float(word.get("conf", 0)) >= self.threshold:
                end = int(float(word.get("end", 0)) * SAMPLE_RATE) * 2 - self._buf_start
                tail = bytes(self._buf[max(0, end):])
                hit = Hit(word["word"], round(float(word["conf"]), 3), tail)
                break
        self._buf = bytearray()
        self._buf_start = self._fed
        self._partial_since = None
        return hit

    def reset(self) -> None:
        self._new_recognizer()


def tokenize_keywords(phrases: list[str], model_dir: Path) -> list[str]:
    """Plain phrases -> sherpa keyword lines (``▁а р т ём @артём``) with the model's bpe.model."""
    bpe = model_dir / "bpe.model"
    if not bpe.exists():
        raise WakeModelMissing(f"{bpe} not found: set wake.keywords_file with pre-tokenized keywords")
    sp = require("sentencepiece", "wake-sherpa").SentencePieceProcessor(model_file=str(bpe))
    lines = []
    for phrase in phrases:
        text = " ".join(phrase.lower().split())
        if text:
            lines.append(" ".join(sp.encode(text, out_type=str)) + f" @{text.replace(' ', '_')}")
    return lines


def check_tokens(lines: list[str], model_dir: Path) -> None:
    vocab = {ln.split()[0] for ln in (model_dir / "tokens.txt").read_text(encoding="utf-8").splitlines() if ln.strip()}
    for line in lines:
        missing = [t for t in line.split() if not t.startswith(("@", ":", "#")) and t not in vocab]
        if missing:
            raise ValueError(f"Keyword {line!r} has tokens not in {model_dir / 'tokens.txt'}: {missing}")


def _pick(model_dir: Path, prefix: str) -> Path:
    found = sorted(model_dir.glob(f"{prefix}*.onnx"))
    if not found:
        raise WakeModelMissing(f"No {prefix}*.onnx in {model_dir}")
    return ([p for p in found if ".int8." in p.name] or found)[0]


class SherpaSpotter:
    def __init__(self, cfg: VoiceConfig):
        w = cfg.wake
        if not w.keywords and not w.keywords_file:
            raise ValueError("wake.keywords is empty: configure at least one keyword (e.g. \"артём\")")
        model_dir = cfg.resolve_model(w.sherpa_model)
        if not (model_dir / "tokens.txt").exists():
            raise WakeModelMissing(f"sherpa-onnx model not found in {model_dir}. " + DOWNLOAD_HINT.format(engine="sherpa"))
        sherpa = require("sherpa_onnx", "wake-sherpa")
        self.np = require("numpy", "wake-sherpa")
        if w.keywords_file:
            kw_path = cfg.resolve_model(w.keywords_file)
            if not kw_path.exists():
                raise WakeModelMissing(f"wake.keywords_file not found: {kw_path}")
            lines = [ln.strip() for ln in kw_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        else:
            lines = tokenize_keywords(w.keywords, model_dir)
        check_tokens(lines, model_dir)
        kw_file = cfg.models_dir / "kws-cache" / "keywords.txt"  # sherpa wants a file; generated, not in git
        kw_file.parent.mkdir(parents=True, exist_ok=True)
        kw_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.spotter = sherpa.KeywordSpotter(
            tokens=str(model_dir / "tokens.txt"), encoder=str(_pick(model_dir, "encoder")),
            decoder=str(_pick(model_dir, "decoder")), joiner=str(_pick(model_dir, "joiner")),
            keywords_file=str(kw_file), num_threads=w.num_threads, keywords_score=w.boost,
            keywords_threshold=float(w.threshold), provider="cpu")
        self.stream = self.spotter.create_stream()

    def process(self, block: bytes) -> Hit | None:
        samples = self.np.frombuffer(block, dtype=self.np.int16).astype(self.np.float32) / 32768.0
        self.stream.accept_waveform(SAMPLE_RATE, samples)
        while self.spotter.is_ready(self.stream):
            self.spotter.decode_stream(self.stream)
            keyword = self.spotter.get_result(self.stream)
            if keyword:
                self.spotter.reset_stream(self.stream)
                return Hit(keyword, 1.0)  # no score exposed; threshold is applied inside the decoder
        return None

    def reset(self) -> None:
        self.stream = self.spotter.create_stream()


class OwwSpotter:
    def __init__(self, cfg: VoiceConfig):
        self.cfg = cfg
        if not cfg.wake.models:
            raise ValueError("wake.models is empty: configure at least one openWakeWord model")
        oww_model = require("openwakeword.model", "wake-oww")
        self.np = require("numpy", "audio")
        refs = [str(cfg.resolve_model(m)) if m.endswith((".onnx", ".tflite")) else m for m in cfg.wake.models]
        kwargs = dict(wakeword_models=refs, inference_framework=cfg.wake.inference_framework)
        try:
            self.model = oww_model.Model(**kwargs)
        except Exception as e:  # pretrained files are not downloaded on install; fetch once, then retry
            pretrained = [m for m in cfg.wake.models if not m.endswith((".onnx", ".tflite"))]
            if not pretrained:
                raise
            log.info("downloading openWakeWord models %s (%s)", pretrained, e)
            with contextlib.redirect_stdout(sys.stderr):  # stdout is the MCP channel
                require("openwakeword.utils", "wake-oww").download_models(model_names=pretrained)
            self.model = oww_model.Model(**kwargs)

    def process(self, block: bytes) -> Hit | None:
        scores: dict[str, float] = self.model.predict(self.np.frombuffer(block, dtype=self.np.int16))
        if not scores:
            return None
        name, score = max(scores.items(), key=lambda kv: kv[1])
        return Hit(name, float(score)) if score >= float(self.cfg.wake.threshold) else None

    def reset(self) -> None:
        self.model.reset()


ENGINES = {"vosk": VoskSpotter, "sherpa": SherpaSpotter, "openwakeword": OwwSpotter}


def build_spotter(cfg: VoiceConfig) -> Any:
    return ENGINES[cfg.wake.engine](cfg)
