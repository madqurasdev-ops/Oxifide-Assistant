#!/usr/bin/env python3
"""E08: Brain MCP checks — local skills, no-keys reply, optional per-key and Ollama.

Python 3.11. Talks to va_brain over MCP stdio (coder/common/mcp_stdio.py).
Does not print API key values. Exit 1 if any check is FAIL; 0 if only PASS and/or SKIP.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
COMMON = HERE.parent / "common"
if str(COMMON) not in sys.path:
    sys.path.insert(0, str(COMMON))

from mcp_stdio import McpError, McpServer, Report  # noqa: E402

CLOUD = (
    ("nvidia", "NVIDIA_API_KEY"),
    ("gemini", "GEMINI_API_KEY"),
    ("openrouter", "OPENROUTER_API_KEY"),
)
KEY_ENVS = [e for _, e in CLOUD] + ["OLLAMA_API_KEY"]
STRIP_ENV = KEY_ENVS + [
    "BRAIN_CONFIG", "BRAIN_PROVIDER_ORDER", "BRAIN_OLLAMA", "BRAIN_LOCAL_SKILLS",
    "OLLAMA_BASE_URL", "OLLAMA_MODEL",
]
HHMM = re.compile(r"\b(\d{1,2}):(\d{2})\b")
SECRETISH = re.compile(
    r"(?i)(bearer\s+\S+|key=\S+|sk-[A-Za-z0-9_-]{8,}|nvapi-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,})"
)


def find_repo(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if not (p / "modules" / "brain").is_dir():
            raise SystemExit(f"--repo is not an Oxifide repo (no modules/brain): {p}")
        return p
    env = os.environ.get("VA_REPO") or os.environ.get("OXIFIDE_REPO")
    if env:
        return find_repo(env)
    here = Path.cwd().resolve()
    for p in [here, *here.parents]:
        if (p / "modules" / "brain").is_dir() and (p / "host").is_dir():
            return p
    raise SystemExit("Repo not found. Pass --repo or set VA_REPO.")


def venv_python(repo: Path) -> Path:
    root = repo / "modules" / "brain" / ".venv"
    for rel in (("Scripts", "python.exe"), ("bin", "python")):
        p = root.joinpath(*rel)
        if p.is_file():
            return p
    raise SystemExit(f"Brain venv not found: {root}. Run scripts/setup_dev.sh (or setup_dev.ps1) first.")


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: "" for k in STRIP_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if extra:
        env.update(extra)
    return env


def secrets_present() -> list[str]:
    out = []
    for name in KEY_ENVS:
        v = os.environ.get(name, "").strip()
        if v:
            out.append(v)
    return out


def leak(obj: Any, secrets: list[str]) -> str | None:
    """Return a short reason if a secret or key-shaped token appears in obj (values never returned)."""
    blob = obj if isinstance(obj, str) else _flatten(obj)
    for s in secrets:
        if len(s) >= 8 and s in blob:
            return "response contains an API key value"
    if SECRETISH.search(blob):
        return "response contains a key-shaped token"
    return None


def _flatten(obj: Any) -> str:
    if obj is None or isinstance(obj, (int, float, bool)):
        return str(obj)
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return " ".join(_flatten(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return " ".join(_flatten(v) for v in obj)
    return ""


def payload_ok(body: dict[str, Any]) -> str | None:
    """None if the tool returned a normal dict; otherwise a failure reason."""
    if not isinstance(body, dict) or "text" not in body:
        return f"unexpected result: {type(body).__name__}"
    return None


def complete(mcp: McpServer, text: str, **extra: Any) -> dict[str, Any]:
    args: dict[str, Any] = {"messages": [{"role": "user", "content": text}]}
    args.update({k: v for k, v in extra.items() if v is not None})
    return mcp.call("complete", args, timeout=90)


def start_brain(python: str, repo: Path, env: dict[str, str], log: Path) -> McpServer:
    cwd = str(repo / "modules" / "brain")
    return McpServer(python, "va_brain", env, log, cwd=cwd)


def time_close(display: str, now: datetime, slack_min: int = 2) -> bool:
    m = HHMM.search(display or "")
    if not m:
        return False
    h, mi = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return False
    shown = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    return abs((shown - now.replace(second=0, microsecond=0)).total_seconds()) <= slack_min * 60


def run_skills_and_nokeys(mcp: McpServer, report: Report) -> None:
    now = datetime.now().astimezone()

    r = complete(mcp, "Который час?")
    err = payload_ok(r)
    skill = (r.get("skill") or {}) if isinstance(r, dict) else {}
    ok = (not err and r.get("provider") == "local" and r.get("model") == "skill:time"
          and skill.get("name") == "time" and time_close(skill.get("display") or "", now))
    report.add("E08-02", "PASS" if ok else "FAIL",
               "Навык «Который час?»: provider=local, время совпадает с часами ОС (±2 мин)",
               provider=r.get("provider") if isinstance(r, dict) else None,
               model=r.get("model") if isinstance(r, dict) else None,
               display=skill.get("display"), os_time=now.strftime("%H:%M"),
               error=err)

    r = complete(mcp, "Какое сегодня число?")
    skill = (r.get("skill") or {}) if isinstance(r, dict) else {}
    disp = skill.get("display") or ""
    ok = (isinstance(r, dict) and r.get("provider") == "local" and skill.get("name") == "date"
          and str(now.day) in disp and now.strftime("%Y") in disp)
    report.add("E08-03", "PASS" if ok else "FAIL",
               "Навык «Какое сегодня число?»: дата совпадает с календарём ОС",
               display=disp, os_date=now.strftime("%d.%m.%Y"))

    r = complete(mcp, "Поставь таймер на 5 минут")
    skill = (r.get("skill") or {}) if isinstance(r, dict) else {}
    actions = skill.get("actions") or []
    a0 = actions[0] if actions else {}
    ok = (isinstance(r, dict) and r.get("provider") == "local" and skill.get("name") == "timer"
          and a0.get("type") == "timer.start" and a0.get("seconds") == 300 and a0.get("fire_text"))
    report.add("E08-04", "PASS" if ok else "FAIL",
               "Навык «Поставь таймер на 5 минут»: action timer.start, 300 с (сам таймер живёт в хосте)",
               skill=skill.get("name"), action=a0.get("type"), seconds=a0.get("seconds"))

    r = complete(mcp, "Сколько будет 2 плюс 2?")
    skill = (r.get("skill") or {}) if isinstance(r, dict) else {}
    text = (r.get("text") or "") if isinstance(r, dict) else ""
    disp = skill.get("display") or ""
    ok = (isinstance(r, dict) and r.get("provider") == "local" and skill.get("name") == "calc"
          and ("четыре" in text.lower() or "= 4" in disp))
    report.add("E08-05", "PASS" if ok else "FAIL",
               "Навык «Сколько будет 2 плюс 2?»: ответ «четыре» / = 4",
               display=disp, spoken_has_digits=any(ch.isdigit() for ch in text))

    r = complete(mcp, "Расскажи про себя")
    skill = (r.get("skill") or {}) if isinstance(r, dict) else {}
    text = (r.get("text") or "") if isinstance(r, dict) else ""
    leaked = leak(r, secrets_present()) if isinstance(r, dict) else "bad result"
    ok = (isinstance(r, dict) and r.get("provider") == "none" and r.get("finish_reason") == "no_provider"
          and skill.get("name") == "brain_not_configured" and "мозги" in text.lower()
          and "ключ" in text.lower() and leaked is None
          and "AllProvidersFailed" not in text and "Traceback" not in text)
    report.add("E08-06", "PASS" if ok else "FAIL",
               "Без ключей «Расскажи про себя»: finish_reason=no_provider, фраза в характере, без сырой ошибки",
               provider=r.get("provider") if isinstance(r, dict) else None,
               finish_reason=r.get("finish_reason") if isinstance(r, dict) else None,
               skill=skill.get("name"), has_hint=bool(skill.get("display") and ".env" in (skill.get("display") or "")),
               leak=leaked)


def run_one_key(python: str, repo: Path, report: Report, out: Path,
                name: str, env_name: str) -> None:
    cid = {"nvidia": "E08-07", "gemini": "E08-08", "openrouter": "E08-09"}[name]
    value = os.environ.get(env_name, "").strip()
    title = f"Ключ {env_name} задан: providers.status.has_key, complete без утечки секрета"
    if not value:
        report.add(cid, "SKIP", title, reason=f"{env_name} не задан")
        return
    log = out / f"brain-{name}.stderr.log"
    mcp = start_brain(python, repo, child_env({env_name: value}), log)
    try:
        tools = [t["name"] for t in mcp.request("tools/list")["tools"]]
        if "providers.status" not in tools:
            report.add(cid, "FAIL", title, error="no providers.status")
            return
        st = mcp.call("providers.status", {}, timeout=30)
        flagged = {p["name"]: bool(p.get("has_key")) for p in st.get("providers", [])}
        has = flagged.get(name) is True
        others_cloud = [n for n, e in CLOUD if n != name and flagged.get(n)]
        r = complete(mcp, "Скажи одно короткое слово.", preferred_provider=name)
        leaked = leak(r, [value])
        # Valid key → LLM text; bad/offline key → honest no_provider. Both OK if no leak.
        useful = isinstance(r, dict) and "text" in r and leaked is None
        honest = useful and r.get("finish_reason") == "no_provider"
        answered = useful and r.get("provider") == name and (r.get("text") or "").strip()
        ok = has and not others_cloud and (honest or answered)
        report.add(cid, "PASS" if ok else "FAIL", title,
                   has_key=has, other_cloud_keys=others_cloud,
                   provider=r.get("provider") if isinstance(r, dict) else None,
                   finish_reason=r.get("finish_reason") if isinstance(r, dict) else None,
                   answered=bool(answered), honest_unavailable=bool(honest), leak=leaked)
    except McpError as e:
        report.add(cid, "FAIL", title, error=type(e).__name__)  # no exception text: may contain secrets
    finally:
        mcp.close()


def run_ollama(python: str, repo: Path, report: Report, out: Path) -> None:
    title = "Ollama (OLLAMA_BASE_URL задан): complete через локальный провайдер или честный no_provider"
    url = os.environ.get("OLLAMA_BASE_URL", "").strip()
    if not url:
        report.add("E08-10", "SKIP", title, reason="OLLAMA_BASE_URL не задан")
        return
    extra = {"BRAIN_OLLAMA": "1", "OLLAMA_BASE_URL": url}
    model = os.environ.get("OLLAMA_MODEL", "").strip()
    if model:
        extra["OLLAMA_MODEL"] = model
    mcp = start_brain(python, repo, child_env(extra), out / "brain-ollama.stderr.log")
    try:
        st = mcp.call("providers.status", {}, timeout=15)
        names = [p.get("name") for p in st.get("providers", [])]
        r = complete(mcp, "Скажи одно короткое слово.")
        leaked = leak(r, secrets_present())
        useful = isinstance(r, dict) and "text" in r and leaked is None
        answered = useful and r.get("provider") == "ollama" and (r.get("text") or "").strip()
        honest = useful and r.get("finish_reason") == "no_provider" and (
            (r.get("skill") or {}).get("name") == "brain_unavailable"
        )
        ok = "ollama" in names and (answered or honest)
        report.add("E08-10", "PASS" if ok else "FAIL", title,
                   ollama_listed="ollama" in names, reachable=bool(answered),
                   finish_reason=r.get("finish_reason") if isinstance(r, dict) else None,
                   leak=leaked, note=("answered" if answered else "unreachable, honest reply" if honest else "bad reply"))
    except McpError as e:
        report.add("E08-10", "FAIL", title, error=type(e).__name__)
    finally:
        mcp.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="E08 Brain e2e checks (MCP stdio)")
    ap.add_argument("--repo", help="Path to Oxifide-Assistant (or $VA_REPO)")
    ap.add_argument("--python", help="Python of modules/brain/.venv (default: that venv)")
    ap.add_argument("--out", help="Directory for the report (default: ./results next to this script)")
    args = ap.parse_args()

    repo = find_repo(args.repo)
    python = str(Path(args.python).expanduser()) if args.python else str(venv_python(repo))
    out = Path(args.out).expanduser().resolve() if args.out else HERE / "results"
    out.mkdir(parents=True, exist_ok=True)

    report = Report("E08-brain", out)
    report.meta["repo"] = str(repo)
    report.meta["python"] = python
    report.meta["keys_set"] = [e for _, e in CLOUD if os.environ.get(e, "").strip()] + (
        ["OLLAMA_BASE_URL"] if os.environ.get("OLLAMA_BASE_URL", "").strip() else []
    )

    mcp = None
    try:
        mcp = start_brain(python, repo, child_env(), out / "brain-nokeys.stderr.log")
        names = sorted(t["name"] for t in mcp.request("tools/list")["tools"])
        need = {"complete", "providers.status"}
        ok = need <= set(names)
        report.add("E08-01", "PASS" if ok else "FAIL",
                   "tools/list: есть complete и providers.status", tools=names)
        if ok:
            run_skills_and_nokeys(mcp, report)
        else:
            for cid, title in (
                ("E08-02", "Навык «Который час?»"),
                ("E08-03", "Навык «Какое сегодня число?»"),
                ("E08-04", "Навык таймера"),
                ("E08-05", "Навык калькулятора"),
                ("E08-06", "Без ключей no_provider"),
            ):
                report.add(cid, "FAIL", title, error="brain tools missing")
    except Exception as e:
        report.add("E08-01", "FAIL", "Старт va_brain / tools/list", error=f"{type(e).__name__}: {e}")
    finally:
        if mcp is not None:
            mcp.close()

    for name, env_name in CLOUD:
        run_one_key(python, repo, report, out, name, env_name)
    run_ollama(python, repo, report, out)

    jp, tp = report.write()
    print(f"overall={report.overall()}  report={tp}", flush=True)
    return 1 if any(c["status"] == "FAIL" for c in report.checks) else 0


if __name__ == "__main__":
    sys.exit(main())
