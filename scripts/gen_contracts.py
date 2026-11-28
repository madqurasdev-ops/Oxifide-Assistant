#!/usr/bin/env python3
"""Regenerate derived contract artifacts from shared/contracts/{common,voice,personality,brain,memory}.json.

Writes shared/contracts/mcp-contracts.json (bundle, for tooling) and
host/src/VoiceAssistant.Core/Contracts/ContractNames.g.cs (host constants).
`--check` only verifies they are up to date (used by check_contracts.py / CI).
"""
import sys

from contractlib import BUNDLE_PATH, CSHARP_PATH, ROOT, bundle, csharp, load_all, load_common


def outputs() -> dict:
    contracts, common = load_all(), load_common()
    return {BUNDLE_PATH: bundle(contracts, common), CSHARP_PATH: csharp(contracts, common)}


def main(argv: list[str]) -> int:
    check = "--check" in argv
    stale = []
    for path, text in outputs().items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current != text:
            if check:
                stale.append(str(path.relative_to(ROOT)))
            else:
                path.write_text(text, encoding="utf-8")
                print(f"wrote {path.relative_to(ROOT)}")
    if stale:
        print("stale generated files (run python3 scripts/gen_contracts.py): " + ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
