"""Built-in persona defaults (Артём) loaded from markdown, independent of the current working directory.

Lookup order for the defaults directory:
1. ``VA_PERSONALITY_DEFAULTS_DIR`` (tests / custom installs);
2. ``va_personality/defaults`` inside the installed package (wheel: force-included from ``modules/personality/defaults``);
3. ``modules/personality/defaults`` next to ``src/`` (editable install / source checkout).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PERSONA_FILE = "artem.md"
DEFAULT_LORE_FILE = "artem_lore.md"
FALLBACK_NAME = "Артём"
CHARS_PER_TOKEN = 3.0  # rough estimate for Russian text with common LLM tokenizers
PROMPT_TAIL = "Язык ответа: {language}. Стиль: {style}."

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_H1 = re.compile(r"^#\s+(.+?)\s*$", re.M)


def defaults_dir() -> Path | None:
    candidates = []
    if env := os.environ.get("VA_PERSONALITY_DEFAULTS_DIR"):
        candidates.append(Path(env).expanduser())
    here = Path(__file__).resolve().parent
    candidates += [here / "defaults", here.parents[1] / "defaults"]
    return next((c for c in candidates if (c / DEFAULT_PERSONA_FILE).is_file()), None)


@dataclass(frozen=True)
class PersonaDefaults:
    name: str
    system_prompt: str
    source: str  # file path or "builtin"


def parse_persona_markdown(text: str) -> tuple[str | None, str]:
    """(name from the first H1, body without HTML comments and the H1)."""
    text = _COMMENT.sub("", text)
    m = _H1.search(text)
    name = m.group(1).strip() if m else None
    if m:
        text = text[: m.start()] + text[m.end():]
    body = re.sub(r"\n{3,}", "\n\n", text).strip()
    return name, body


BUILTIN_BODY = (
    "Ты — Артём, голосовой компаньон на компьютере пользователя. Говоришь спокойно, коротко и по делу. "
    "Не выдумывай факты о пользователе; если не знаешь — спроси."
)


def load_persona_defaults() -> PersonaDefaults:
    d = defaults_dir()
    if d is None:  # broken install: keep the module usable, still Артём
        return PersonaDefaults(FALLBACK_NAME, f"{BUILTIN_BODY}\n\n{PROMPT_TAIL}", "builtin")
    path = d / DEFAULT_PERSONA_FILE
    name, body = parse_persona_markdown(path.read_text(encoding="utf-8"))
    return PersonaDefaults(name or FALLBACK_NAME, f"{body}\n\n{PROMPT_TAIL}", str(path))


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Cut at a paragraph (or line) boundary so the estimated token count stays within max_tokens."""
    limit = int(max_tokens * CHARS_PER_TOKEN)
    if max_tokens <= 0:
        return ""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("\n\n", "\n", ". "):
        pos = cut.rfind(sep)
        if pos > limit // 2:
            return cut[:pos].rstrip()
    return cut.rstrip()


_WORD = re.compile(r"\w+", re.UNICODE)
_EXAMPLES = re.compile(r"пример|example", re.I)


def _features(text: str) -> dict[str, float]:
    """Self-contained lexical features (words + char trigrams), so lore ranking does not depend on memory code."""
    feats: dict[str, float] = {}
    for w in _WORD.findall(text.lower()):
        feats["w:" + w] = feats.get("w:" + w, 0.0) + 1.0
        padded = f"#{w}#"
        for i in range(len(padded) - 2):
            key = "c:" + padded[i:i + 3]
            feats[key] = feats.get(key, 0.0) + 0.5
    return feats


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    dot = sum(v * b.get(k, 0.0) for k, v in a.items())
    na = sum(v * v for v in a.values()) ** 0.5
    nb = sum(v * v for v in b.values()) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


@dataclass
class LoreChunk:
    order: int
    heading: str  # "## ..." line of the section ("" for the intro)
    text: str
    is_example: bool
    feats: dict[str, float]


class Lore:
    """artem_lore.md split into ``## `` sections, each split further into paragraphs (in «Примеры»: Q/A pairs).
    ``select(query, max_tokens)`` keeps the intro, then the most relevant chunks within the budget, in the original order."""

    def __init__(self, markdown: str):
        _, body = parse_persona_markdown(markdown)
        self.chunks: list[LoreChunk] = []
        heading, buf = "", []
        for line in body.splitlines():
            if line.startswith("## "):
                self._add(heading, "\n".join(buf))
                heading, buf = line.strip(), []
            else:
                buf.append(line)
        self._add(heading, "\n".join(buf))

    def _add(self, heading: str, text: str) -> None:
        """Every ``## `` section is split into paragraph blocks (for «Примеры» that is one Q/A pair per block),
        so a long section does not crowd out everything else. ``### `` sub-headings are not chunks of their
        own: they only add context (features) to the blocks below them."""
        text = text.strip()
        if not text:
            return
        is_example = bool(heading and _EXAMPLES.search(heading))
        if not heading:  # intro before the first "## " is kept whole
            self._chunk("", text, False)
            return
        sub = ""
        blocks: list[str] = []
        for block in re.split(r"\n\s*\n", text):
            if blocks and blocks[-1].rstrip().endswith(":"):  # "Чего избегать:" + the list below it = one chunk
                blocks[-1] += "\n" + block.strip()
            else:
                blocks.append(block.strip())
        for block in blocks:
            lines = block.strip().splitlines()
            while lines and lines[0].startswith("#"):
                sub = lines.pop(0).lstrip("#").strip()
            if lines:
                self._chunk(heading, "\n".join(lines).strip(), is_example, sub)

    def _chunk(self, heading: str, text: str, is_example: bool, sub: str = "") -> None:
        feats = _features(" ".join((heading.lstrip("# "), sub, text)))
        self.chunks.append(LoreChunk(len(self.chunks), heading, text, is_example, feats))

    def select(self, query: str, max_tokens: int) -> str:
        budget = int(max_tokens * CHARS_PER_TOKEN)
        if budget <= 0 or not self.chunks:
            return ""
        q = _features(query)
        intro = [c for c in self.chunks if not c.heading]
        rest = sorted((c for c in self.chunks if c.heading), key=lambda c: (-_cosine(q, c.feats), c.order))
        picked: list[LoreChunk] = []
        used = 0
        for c in [*intro, *rest]:
            cost = len(c.text) + (len(c.heading) + 2 if c.heading else 0)
            if used + cost > budget:
                continue
            picked.append(c)
            used += cost
        if not picked:  # even the best chunk is too long: truncate it
            best = (intro or rest)[0]
            return truncate_to_tokens(best.text, max_tokens)
        out, last_heading = [], None
        for c in sorted(picked, key=lambda c: c.order):
            if c.heading and c.heading != last_heading:
                out.append(c.heading)
            last_heading = c.heading
            out.append(c.text)
        return "\n\n".join(out)


def lore_path(path: str) -> Path | None:
    if path:
        p = Path(path).expanduser()
    else:
        d = defaults_dir()
        p = d / DEFAULT_LORE_FILE if d else None
    return p if p is not None and p.is_file() else None


def load_lore(path: str, max_tokens: int, query: str | None = None, select: str = "relevant") -> str:
    """Optional world notes (``artem_lore.md``, written separately). Missing file -> empty string.

    select="relevant": intro + sections/examples most similar to ``query`` within ``max_tokens``;
    select="truncate": the beginning of the file cut at a paragraph boundary.
    """
    p = lore_path(path)
    if p is None:
        return ""
    text = p.read_text(encoding="utf-8")
    if select == "relevant" and query is not None:
        return _cached_lore(p, text).select(query, max_tokens)
    _, body = parse_persona_markdown(text)
    return truncate_to_tokens(body, max_tokens)


_LORE_CACHE: dict[Path, tuple[str, Lore]] = {}


def _cached_lore(p: Path, text: str) -> Lore:
    hit = _LORE_CACHE.get(p)
    if hit is None or hit[0] != text:
        hit = (text, Lore(text))
        _LORE_CACHE[p] = hit
    return hit[1]
