"""Fails when the tools registered by va-personality diverge from shared/contracts/personality.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import contractlib  # noqa: E402

from va_personality.config import PersonalityConfig  # noqa: E402
from va_personality.server import create_app  # noqa: E402
from va_personality.service import PersonalityService  # noqa: E402


def test_registered_tools_match_contract(tmp_path):
    app = create_app(PersonalityService(PersonalityConfig(data_dir=tmp_path)))
    contract = contractlib.load_contract("personality")
    assert contractlib.compare_server("personality", contract, None, contractlib.app_tools(app)) == []
