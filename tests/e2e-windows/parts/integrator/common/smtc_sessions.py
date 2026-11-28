#!/usr/bin/env python3
"""List / watch Windows SMTC media sessions (GlobalSystemMediaTransportControlsSessionManager) for the integrator e2e kit.

Run with the python of modules\\music\\.venv (it has PyWinRT: winrt-Windows.Media.Control) or any python with those packages.

  smtc_sessions.py [--list]                                  one snapshot (default)
  smtc_sessions.py --wait-for dotify --wait-seconds 120      poll until a session whose app id contains the text appears
  smtc_sessions.py --watch 60 --interval 0.5 [--app dotify]  timeline of PlaybackStatus (for "music pauses during the reply")

Output: ONE JSON document (stdout or --out): {"supported", "error?", "sessions":[{"app_id","status","title","artist"}], "timeline":[...]}
status: playing | paused | stopped | unknown (same mapping as modules/music backends/smtc.py).
The SourceAppUserModelId printed here is the value to put into VA_MUSIC_DOTYFI_APP_IDS (a lower-case substring is enough).
Exit code: 0 ok / found; 1 not found within the wait; 2 SMTC unavailable (not Windows / no PyWinRT).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from typing import Any

_STATUS = {0: "stopped", 1: "stopped", 2: "unknown", 3: "stopped", 4: "playing", 5: "paused"}


def _manager_cls() -> Any:
    if sys.platform != "win32":
        raise RuntimeError("SMTC is available on Windows only")
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as cls
        return cls
    except ImportError:
        try:
            from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as cls
            return cls
        except ImportError as e:
            raise RuntimeError(f"PyWinRT is not installed (winrt-Windows.Media.Control): {e}") from e


async def snapshot(mgr: Any, with_props: bool = True) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for s in list(mgr.get_sessions() or []):
        rec: dict[str, Any] = {"app_id": str(getattr(s, "source_app_user_model_id", "") or "")}
        try:
            raw = s.get_playback_info().playback_status
            rec["status"] = _STATUS.get(int(raw), "unknown")
        except Exception as e:  # noqa: BLE001
            rec["status"] = "unknown"
            rec["status_error"] = f"{type(e).__name__}: {e}"
        if with_props:
            try:
                p = await asyncio.wait_for(s.try_get_media_properties_async(), 3.0)
                rec["title"] = str(p.title or "")
                rec["artist"] = str(p.artist or "")
            except Exception:  # noqa: BLE001
                rec["title"] = rec["artist"] = None
        out.append(rec)
    return out


async def amain(a: argparse.Namespace) -> tuple[dict[str, Any], int]:
    doc: dict[str, Any] = {"supported": False, "sessions": [], "timeline": [], "taken_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        mgr = await asyncio.wait_for(_manager_cls().request_async(), 10.0)
    except Exception as e:  # noqa: BLE001
        doc["error"] = f"{type(e).__name__}: {e}"
        return doc, 2
    doc["supported"] = True
    needle = (a.app or a.wait_for or "").lower()
    if a.watch > 0:
        t0 = time.monotonic()
        last: Any = None
        while time.monotonic() - t0 < a.watch:
            snap = [s for s in await snapshot(mgr, with_props=False) if not needle or needle in s["app_id"].lower()]
            key = json.dumps([(s["app_id"], s["status"]) for s in snap])
            if key != last:
                doc["timeline"].append({"t": round(time.monotonic() - t0, 2), "wall": time.strftime("%H:%M:%S"),
                                        "sessions": [{"app_id": s["app_id"], "status": s["status"]} for s in snap]})
                last = key
            await asyncio.sleep(a.interval)
        doc["sessions"] = await snapshot(mgr)
        return doc, 0
    deadline = time.monotonic() + max(0.0, a.wait_seconds if a.wait_for else 0.0)
    while True:
        doc["sessions"] = await snapshot(mgr)
        if not a.wait_for:
            return doc, 0
        hit = [s for s in doc["sessions"] if needle in s["app_id"].lower()]
        if hit:
            doc["matched"] = hit
            return doc, 0
        if time.monotonic() >= deadline:
            return doc, 1
        await asyncio.sleep(1.0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--app", help="substring of the app id to keep in --watch")
    ap.add_argument("--wait-for", help="substring of the app id to wait for")
    ap.add_argument("--wait-seconds", type=float, default=60)
    ap.add_argument("--watch", type=float, default=0, help="seconds to record PlaybackStatus changes")
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--out")
    a = ap.parse_args()
    doc, rc = asyncio.run(amain(a))
    text = json.dumps(doc, ensure_ascii=True, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
