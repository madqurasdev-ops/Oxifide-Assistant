"""Общее для python-помощников набора: путь к mcp_stdio (часть кодера, без изменений) и вывод JSON."""
from __future__ import annotations

import json
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "parts" / "coder" / "common"))

from mcp_stdio import McpError, McpServer  # noqa: E402,F401


def emit(obj: dict) -> None:
    """Последняя строка stdout — JSON-объект (его читает Get-LastJsonLine в PowerShell)."""
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def load_jsonc(path: Path) -> dict:
    """host/modules.json допускает // комментарии."""
    out = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        s = line.lstrip()
        if s.startswith("//"):
            continue
        out.append(line)
    return json.loads("\n".join(out))
