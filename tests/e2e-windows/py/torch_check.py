"""E01-04: PyTorch в venv voice: версия, cu128, CUDA, RTX 5060 Ti (sm_120). Запускать python из modules/voice/.venv."""
from __future__ import annotations

import sys

from _kit import emit


def main() -> int:
    try:
        import torch
    except ImportError as e:
        emit({"ok": False, "error": f"torch не установлен в этом venv ({e})", "installed": False})
        return 0
    out = {"ok": True, "installed": True, "torch": torch.__version__, "cuda_build": torch.version.cuda,
           "cuda_available": bool(torch.cuda.is_available())}
    if out["cuda_available"]:
        try:
            out["device"] = torch.cuda.get_device_name(0)
            out["capability"] = list(torch.cuda.get_device_capability(0))
            out["arch_list"] = list(torch.cuda.get_arch_list())
            x = torch.ones(256, 256, device="cuda")
            out["matmul_sum"] = float((x @ x).sum().item())
            out["vram_total_mib"] = round(torch.cuda.get_device_properties(0).total_memory / 1048576)
        except Exception as e:
            out["ok"] = False
            out["error"] = f"CUDA есть, но тензор на GPU не посчитался: {type(e).__name__}: {e}"
    emit(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
