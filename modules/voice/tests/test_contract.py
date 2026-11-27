"""Fails when the tools registered by va-voice diverge from shared/contracts/voice.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import contractlib  # noqa: E402

from va_voice.config import AudioSettings, VoiceConfig, WakeSettings  # noqa: E402
from va_voice.engine import VoiceEngine  # noqa: E402
from va_voice.server import create_app  # noqa: E402


def test_registered_tools_match_contract():
    app = create_app(VoiceEngine(VoiceConfig(audio=AudioSettings(backend="null"), wake=WakeSettings(models=[]))))
    contract = contractlib.load_contract("voice")
    assert contractlib.compare_server("voice", contract, None, contractlib.app_tools(app)) == []
