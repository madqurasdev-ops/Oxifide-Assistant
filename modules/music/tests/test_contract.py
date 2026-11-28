"""Fails when the tools registered by va-music diverge from shared/contracts/music.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import contractlib  # noqa: E402

from va_music.config import load_config  # noqa: E402
from va_music.server import create_app  # noqa: E402
from va_music.service import MusicService  # noqa: E402


def test_registered_tools_match_contract():
    app = create_app(MusicService(load_config({"VA_MUSIC_BACKEND": "stub"}), platform="linux"))
    contract = contractlib.load_contract("music")
    assert contractlib.compare_server("music", contract, None, contractlib.app_tools(app)) == []
