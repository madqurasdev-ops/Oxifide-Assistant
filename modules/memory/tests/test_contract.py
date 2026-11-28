"""Fails when the tools registered by va-memory diverge from shared/contracts/memory.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import contractlib  # noqa: E402

from va_memory.config import MemoryConfig  # noqa: E402
from va_memory.embeddings import build_embedder  # noqa: E402
from va_memory.server import create_app  # noqa: E402
from va_memory.service import MemoryService  # noqa: E402
from va_memory.store import MemoryStore  # noqa: E402


def test_registered_tools_match_contract(tmp_path):
    cfg = MemoryConfig(data_dir=tmp_path)
    app = create_app(MemoryService(cfg, MemoryStore(":memory:"), build_embedder(cfg.embedding)))
    contract = contractlib.load_contract("memory")
    assert contractlib.compare_server("memory", contract, None, contractlib.app_tools(app)) == []
