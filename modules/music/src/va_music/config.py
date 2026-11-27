"""Music module settings, from environment variables (the host passes ../.env through)."""
from __future__ import annotations

import os
from dataclasses import dataclass

BACKENDS = ("auto", "dotyfi", "smtc", "keys", "stub")
ALIASES = {"dotify": "dotyfi", "doty": "dotyfi", "media_keys": "keys", "mediakeys": "keys", "none": "stub"}


@dataclass(frozen=True)
class MusicConfig:
    backend: str = "auto"
    # Substrings (case-insensitive) of the SMTC SourceAppUserModelId that identify DotyFi/Dotify.
    dotyfi_app_ids: tuple[str, ...] = ("dotify", "dotyfi")
    # smtc backend: prefer a session whose app id matches this; empty = Windows "current" session.
    smtc_app: str = ""
    # keys backend: which SMTC-less fallback to use for "pause" (toggle is the only thing a key can do).
    timeout_s: float = 5.0


def normalize_backend(name: str | None) -> str:
    n = (name or "auto").strip().lower()
    n = ALIASES.get(n, n)
    if n not in BACKENDS:
        raise ValueError(f"unknown VA_MUSIC_BACKEND={name!r}; expected one of {', '.join(BACKENDS)}")
    return n


def load_config(env: dict[str, str] | None = None) -> MusicConfig:
    env = os.environ if env is None else env
    ids = tuple(s.strip().lower() for s in env.get("VA_MUSIC_DOTYFI_APP_IDS", "dotify,dotyfi").split(",") if s.strip())
    return MusicConfig(
        backend=normalize_backend(env.get("VA_MUSIC_BACKEND")),
        dotyfi_app_ids=ids or ("dotify",),
        smtc_app=env.get("VA_MUSIC_SMTC_APP", "").strip().lower(),
        timeout_s=float(env.get("VA_MUSIC_TIMEOUT_S", "5")),
    )
