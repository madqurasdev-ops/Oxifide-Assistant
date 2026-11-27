"""Fails when the tools registered by va-brain diverge from shared/contracts/brain.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import contractlib  # noqa: E402

from va_brain.router import ProviderRouter  # noqa: E402
from va_brain.server import create_app  # noqa: E402


def test_registered_tools_match_contract():
    app = create_app(ProviderRouter({}, [], cooldown_s=1))
    contract = contractlib.load_contract("brain")
    assert contractlib.compare_server("brain", contract, None, contractlib.app_tools(app)) == []
