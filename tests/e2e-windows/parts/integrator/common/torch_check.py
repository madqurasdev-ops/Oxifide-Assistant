#!/usr/bin/env python3
"""torch / CUDA check for the voice venv (E01.04). Run with modules\\voice\\.venv\\Scripts\\python.exe.

  torch_check.py [--want-version 2.8.0] [--want-cuda-tag cu128] [--want-device 5060] [--want-capability 12.0] [--out FILE]

Prints ONE JSON document: versions, cuda availability, device name, capability, a small GPU matmul, failed checks.
Exit code: 0 all checks passed; 1 some check failed; 2 torch cannot be imported.
"""
from __future__ import annotations

import argparse
import json
import sys


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--want-version", default="2.8.0")
    ap.add_argument("--want-cuda-tag", default="cu128")
    ap.add_argument("--want-device", default="5060")
    ap.add_argument("--want-capability", default="12.0")
    ap.add_argument("--out")
    a = ap.parse_args()
    doc: dict = {"python": sys.version.split()[0], "failed": [], "ok": False}
    try:
        import torch
    except Exception as e:  # noqa: BLE001
        doc["error"] = f"import torch: {type(e).__name__}: {e}"
        return _emit(doc, a.out, 2)
    ver = str(torch.__version__)
    doc.update({"torch": ver, "torch_cuda": torch.version.cuda, "cuda_available": bool(torch.cuda.is_available())})
    if a.want_version and not ver.startswith(a.want_version):
        doc["failed"].append(f"torch {ver} != {a.want_version}* (version pin 2.8.0+cu128 not applied)")
    if a.want_cuda_tag and ("+" + a.want_cuda_tag) not in ver:
        doc["failed"].append(f"torch build tag: {ver} does not contain +{a.want_cuda_tag}")
    if not doc["cuda_available"]:
        doc["failed"].append("torch.cuda.is_available() == False")
    else:
        name = torch.cuda.get_device_name(0)
        cap = torch.cuda.get_device_capability(0)
        doc.update({"device": name, "capability": f"{cap[0]}.{cap[1]}"})
        try:
            doc["arch_list"] = list(torch.cuda.get_arch_list())
        except Exception:  # noqa: BLE001
            pass
        if a.want_device and a.want_device not in name:
            doc["failed"].append(f"device {name!r} does not contain {a.want_device!r}")
        if a.want_capability and doc["capability"] != a.want_capability:
            doc["failed"].append(f"capability {doc['capability']} != {a.want_capability}")
        try:
            x = torch.ones(256, 256, device="cuda")
            doc["matmul_sum"] = float((x @ x).sum().item())
            if doc["matmul_sum"] != 256.0 * 256.0 * 256.0:
                doc["failed"].append(f"matmul on GPU gave {doc['matmul_sum']}")
            doc["cuda_mem_allocated_mb"] = round(torch.cuda.memory_allocated() / 1048576, 1)
        except Exception as e:  # noqa: BLE001
            doc["failed"].append(f"tensor on cuda: {type(e).__name__}: {e}")
    doc["ok"] = not doc["failed"]
    return _emit(doc, a.out, 0 if doc["ok"] else 1)


def _emit(doc: dict, out: str | None, rc: int) -> int:
    text = json.dumps(doc, ensure_ascii=True, indent=2)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
