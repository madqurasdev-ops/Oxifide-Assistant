"""Shared helpers for MCP contract checks (stdlib only).

Single source of truth: shared/contracts/{common,voice,personality,brain,memory}.json (docs/ARCHITECTURE.md §7).
Derived (generated, never edited by hand): shared/contracts/mcp-contracts.json and
host/src/VoiceAssistant.Core/Contracts/ContractNames.g.cs — see scripts/gen_contracts.py.

Used by scripts/check_contracts.py, scripts/gen_contracts.py and every module's tests/test_contract.py.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS_DIR = ROOT / "shared" / "contracts"
CORE_MODULES = ("voice", "personality", "brain", "memory")  # v1 modules from ARCHITECTURE §7.1–7.4


def discover_modules(root: Path = ROOT) -> tuple[str, ...]:
    """Every shared/contracts/<name>.json with a top-level "module" key is a module contract.

    Adding a module (e.g. music) = add shared/contracts/music.json + host/modules.json entry + modules/music/.
    """
    import json as _json
    found = []
    for path in sorted((root / "shared" / "contracts").glob("*.json")):
        if path.name == "mcp-contracts.json":
            continue
        try:
            data = _json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("module"), str):
            found.append(data["module"])
    core = [m for m in CORE_MODULES if m in found]
    return tuple(core + sorted(m for m in found if m not in CORE_MODULES))


MODULES = discover_modules()
STATUSES = {"implemented", "planned"}
ORIGINS = {"§7", "extension"}
BUNDLE_PATH = CONTRACTS_DIR / "mcp-contracts.json"
CSHARP_PATH = ROOT / "host" / "src" / "VoiceAssistant.Core" / "Contracts" / "ContractNames.g.cs"
EVENT_PREFIX = "notifications/"
# host/tests fixtures/fake_*.py helpers, not part of the contract
TEST_ONLY_FAKE_TOOLS = {"emit", "crash", "freeze", "env"}
FAKE_MODULES = {"brain": "fake_brain.py", "voice": "fake_voice.py", "music": "fake_music.py"}


# ---------------------------------------------------------------- loading
def load_common(root: Path = ROOT) -> dict[str, Any]:
    return json.loads((root / "shared/contracts/common.json").read_text(encoding="utf-8"))


def load_contract(module: str, root: Path = ROOT) -> dict[str, Any]:
    return json.loads((root / f"shared/contracts/{module}.json").read_text(encoding="utf-8"))


def load_all(root: Path = ROOT) -> dict[str, dict[str, Any]]:
    return {m: load_contract(m, root) for m in MODULES}


def tools(contract: dict[str, Any], status: str | None = None) -> dict[str, dict[str, Any]]:
    return {n: t for n, t in contract["tools"].items() if status is None or t.get("status") == status}


def implemented(contract: dict[str, Any]) -> set[str]:
    return set(tools(contract, "implemented"))


def events(contract: dict[str, Any], status: str | None = None) -> dict[str, dict[str, Any]]:
    return {n: e for n, e in contract.get("notifications", {}).items()
            if not n.startswith("$") and (status is None or e.get("status") == status)}


def wire_event_name(method: str) -> str:
    """notifications/voice/wake -> voice/wake (value of data.event in notifications/message)."""
    return method[len(EVENT_PREFIX):] if method.startswith(EVENT_PREFIX) else method


# ---------------------------------------------------------------- static validation of contract files
def _walk_refs(node: Any) -> Iterable[str]:
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str):
                yield v
            else:
                yield from _walk_refs(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_refs(v)


def validate_files(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    common = load_common(root)
    defs = set(common.get("$defs", {}))
    version = common.get("version")
    for m in sorted(set(MODULES) | set(CORE_MODULES), key=lambda x: (x not in CORE_MODULES, x)):
        try:
            c = load_contract(m, root)
        except FileNotFoundError:
            errors.append(f"{m}: shared/contracts/{m}.json is missing")
            continue
        if c.get("module") != m:
            errors.append(f"{m}: 'module' must be '{m}', got {c.get('module')!r}")
        if c.get("version") != version:
            errors.append(f"{m}: version {c.get('version')!r} != common.json version {version!r}")
        if not str(c.get("serverName", "")).startswith("va-"):
            errors.append(f"{m}: serverName must be set (va-*)")
        if "health" not in implemented(c):
            errors.append(f"{m}: common tool 'health' must be implemented (§7)")
        for name, t in c.get("tools", {}).items():
            where = f"{m}.{name}"
            if t.get("status") not in STATUSES:
                errors.append(f"{where}: status must be one of {sorted(STATUSES)}")
            if t.get("origin") not in ORIGINS:
                errors.append(f"{where}: origin must be one of {sorted(ORIGINS)}")
            inp = t.get("input")
            if not isinstance(inp, dict) or inp.get("type") != "object" or not isinstance(inp.get("properties"), dict):
                errors.append(f"{where}: input must be a JSON-schema object with 'properties'")
            else:
                missing = set(inp.get("required", [])) - set(inp["properties"])
                if missing:
                    errors.append(f"{where}: required fields not in properties: {sorted(missing)}")
        for name, e in events(c).items():
            if not name.startswith(f"{EVENT_PREFIX}{m}/"):
                errors.append(f"{m}: notification {name!r} must be named notifications/{m}/<event>")
            if e.get("status") not in STATUSES:
                errors.append(f"{m}: notification {name}: status must be one of {sorted(STATUSES)}")
        for r in _walk_refs(c):
            mm = re.fullmatch(r"common\.json#/\$defs/(\w+)", r)
            if not mm or mm.group(1) not in defs:
                errors.append(f"{m}: unresolved $ref {r!r}")
    for r in _walk_refs(common):
        mm = re.fullmatch(r"#/\$defs/(\w+)|common\.json#/\$defs/(\w+)", r)
        if not mm or (mm.group(1) or mm.group(2)) not in defs:
            errors.append(f"common: unresolved $ref {r!r}")
    return errors


# ---------------------------------------------------------------- ARCHITECTURE.md §7 cross-check
def architecture_tools(root: Path = ROOT) -> dict[str, set[str]]:
    """Tool names listed in docs/ARCHITECTURE.md §7.1–7.4 (+ common `health`)."""
    text = (root / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    sec = re.search(r"^## 7\..*?(?=^## 8\.)", text, re.S | re.M)
    if not sec:
        raise ValueError("docs/ARCHITECTURE.md: section '## 7.' not found")
    body = sec.group(0)
    result: dict[str, set[str]] = {}
    parts = re.split(r"^### 7\.\d+\.?\s*(.*)$", body, flags=re.M)
    for heading, chunk in zip(parts[1::2], parts[2::2], strict=False):
        mod = re.search(r"`modules/(\w+)`", heading)
        if not mod:
            continue
        names = set()
        for line in chunk.splitlines():
            mm = re.match(r"^- `([^`]+)`", line.strip())
            if mm and not mm.group(1).startswith(EVENT_PREFIX) and "://" not in mm.group(1):
                names.add(mm.group(1))
        result[mod.group(1)] = names | {"health"}
    return result


def check_architecture(contracts: dict[str, dict[str, Any]], root: Path = ROOT) -> list[str]:
    errors = []
    arch = architecture_tools(root)
    for m, c in contracts.items():
        in_doc = arch.get(m)
        s7 = {n for n, t in c["tools"].items() if t.get("origin") == "§7"}
        if in_doc is None:
            if m in CORE_MODULES:
                errors.append(f"{m}: no '### 7.x … (`modules/{m}`)' section in docs/ARCHITECTURE.md")
            elif s7 - {"health"}:
                errors.append(f"{m}: not described in ARCHITECTURE §7, so only `health` may have origin=§7 "
                              f"(others: extension): {sorted(s7 - {'health'})}")
            continue
        ext = {n for n, t in c["tools"].items() if t.get("origin") == "extension"}
        if in_doc - s7:
            errors.append(f"{m}: tools from ARCHITECTURE §7 missing in contract (add as implemented or planned): "
                          f"{sorted(in_doc - s7)}")
        if s7 - in_doc:
            errors.append(f"{m}: contract marks origin=§7 but ARCHITECTURE §7 does not list: {sorted(s7 - in_doc)}")
        if ext & in_doc:
            errors.append(f"{m}: tools listed in §7 must have origin=§7, not extension: {sorted(ext & in_doc)}")
    return errors


# ---------------------------------------------------------------- server tools/list comparison
def compare_server(module: str, contract: dict[str, Any], server_name: str | None,
                   server_tools: Iterable[tuple[str, dict[str, Any]]]) -> list[str]:
    """Compare a server's tools/list (name, inputSchema) with the contract: names, properties, required."""
    errors = []
    if server_name is not None and server_name != contract["serverName"]:
        errors.append(f"{module}: serverName {server_name!r} != contract {contract['serverName']!r}")
    got = dict(server_tools)
    impl = tools(contract, "implemented")
    planned = set(tools(contract, "planned"))
    for name in sorted(set(impl) - set(got)):
        errors.append(f"{module}: tool '{name}' is implemented in contract but not registered by server")
    for name in sorted(set(got) - set(impl)):
        why = "status=planned in contract" if name in planned else "not in contract"
        errors.append(f"{module}: server registers '{name}' ({why})")
    for name in sorted(set(impl) & set(got)):
        cin = impl[name]["input"]
        sin = got[name] or {}
        cprops, sprops = set(cin.get("properties", {})), set(sin.get("properties", {}))
        if cprops != sprops:
            errors.append(f"{module}.{name}: input properties differ: contract-only={sorted(cprops - sprops)} "
                          f"server-only={sorted(sprops - cprops)}")
        creq, sreq = set(cin.get("required", [])), set(sin.get("required", []))
        if creq != sreq:
            errors.append(f"{module}.{name}: required differs: contract={sorted(creq)} server={sorted(sreq)}")
    return errors


def app_tools(app: Any) -> list[tuple[str, dict[str, Any]]]:
    """(name, inputSchema) for an in-process MCP server (FastMCP / MCPServer)."""
    import asyncio

    listed = asyncio.run(app.list_tools())
    out = []
    for t in listed:
        schema = getattr(t, "input_schema", None)
        if schema is None:
            schema = getattr(t, "inputSchema", None)
        out.append((t.name, schema or {}))
    return out


# ---------------------------------------------------------------- code scans (host + modules)
CALL_RE = re.compile(r"\bCallAsync\s*(?:<[^()]*?>)?\s*\(")
STRICT_CALL_RE = re.compile(r"\bCallAsync\s*(?:<[^()]*?>)?\s*\(\s*ModuleNames\.(\w+)\s*,\s*(\w+)Tools\.(\w+)")
WAKE_CALL_RE = re.compile(r"\bCallAsync\s*(?:<[^()]*?>)?\s*\(\s*WakeModule\.Name\s*,\s*WakeModule\.(\w+)")
EVENT_REF_RE = re.compile(r"\b(\w+)Events\.(\w+)")
# CallAsync definitions / delegation. ToolBridge.cs executes tools registered elsewhere; its registration sites
# (Tools.Register(ModuleNames.X, XTools.Y, …)) are checked like CallAsync below.
HOST_CALL_EXEMPT = {"ModuleManager.cs", "McpClient.cs", "ToolBridge.cs"}
REGISTER_RE = re.compile(r"\bTools\.Register\s*\(")
STRICT_REGISTER_RE = re.compile(r"\bTools\.Register\s*\(\s*ModuleNames\.(\w+)\s*,\s*(\w+)Tools\.(\w+)")


def pascal(name: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[._/\-]", name) if p)


def check_host_calls(contracts: dict[str, dict[str, Any]], root: Path = ROOT) -> list[str]:
    errors = []
    by_class = {pascal(m): (m, {pascal(n): n for n in implemented(c)}) for m, c in contracts.items()}
    ev_class = {pascal(m): {pascal(wire_event_name(n).split("/", 1)[1]) for n in events(c, "implemented")}
                for m, c in contracts.items()}
    for path in sorted((root / "host" / "src").rglob("*.cs")):
        if path.name.endswith(".g.cs"):
            continue
        rel = path.relative_to(root)
        text = path.read_text(encoding="utf-8")
        sites = [(mm, STRICT_CALL_RE, "CallAsync must be CallAsync(ModuleNames.X, XTools.Y, …) — no string tool names")
                 for mm in CALL_RE.finditer(text)]
        sites += [(mm, STRICT_REGISTER_RE, "Tools.Register must be Tools.Register(ModuleNames.X, XTools.Y, …)")
                  for mm in REGISTER_RE.finditer(text)]
        for mm, strict_re, message in sites:
            line = text.count("\n", 0, mm.start()) + 1
            if path.name in HOST_CALL_EXEMPT:
                continue
            if strict_re is STRICT_CALL_RE:
                wake = WAKE_CALL_RE.match(text, mm.start())
                if wake:
                    errors.extend(f"{rel}:{line}: {e}" for e in
                                  check_wake_const(wake.group(1), contracts, root))
                    continue
            strict = strict_re.match(text, mm.start())
            if not strict:
                errors.append(f"{rel}:{line}: {message}")
                continue
            module_const, tools_class, tool_const = strict.groups()
            if module_const != tools_class:
                errors.append(f"{rel}:{line}: ModuleNames.{module_const} called with {tools_class}Tools.{tool_const}")
                continue
            if tools_class not in by_class:
                errors.append(f"{rel}:{line}: unknown module {tools_class}")
            elif tool_const not in by_class[tools_class][1]:
                errors.append(f"{rel}:{line}: {tools_class}Tools.{tool_const} is not an implemented tool of the contract")
        for mm in EVENT_REF_RE.finditer(text):
            cls, const = mm.groups()
            if cls in ev_class and const not in ev_class[cls]:
                line = text.count("\n", 0, mm.start()) + 1
                errors.append(f"{rel}:{line}: {cls}Events.{const} is not an implemented notification")
    return errors


def secondary_processes(contracts: dict[str, dict[str, Any]] | None = None) -> set[str]:
    """Process names listed in contracts besides the module itself (e.g. voice-wake beside voice)."""
    names: set[str] = set()
    for module, c in (contracts or load_all()).items():
        for p in c.get("processes") or []:
            if p and p != module:
                names.add(p)
    return names


def check_wake_const(const: str, contracts: dict[str, dict[str, Any]], root: Path = ROOT) -> list[str]:
    """WakeModule.X must be a const string whose value is a voice-wake tool (planned or implemented)."""
    pat = re.compile(rf'const\s+string\s+{re.escape(const)}\s*=\s*"([^"]+)"')
    tool = None
    for path in (root / "host" / "src").rglob("*.cs"):
        if path.name.endswith(".g.cs"):
            continue
        m = pat.search(path.read_text(encoding="utf-8"))
        if m:
            tool = m.group(1)
            break
    if tool is None:
        return [f"WakeModule.{const} constant not found under host/src"]
    voice = contracts.get("voice") or {}
    tools = voice.get("tools") or {}
    if tool not in tools:
        return [f"WakeModule.{const} = {tool!r} is not a tool of voice.json"]
    if tools[tool].get("process") != "voice-wake":
        return [f"WakeModule.{const} = {tool!r} is not a voice-wake process tool"]
    return []


def check_module_registry(root: Path = ROOT) -> list[str]:
    raw = (root / "host" / "modules.json").read_text(encoding="utf-8")
    raw = re.sub(r"^\s*//.*$", "", raw, flags=re.M)
    names = {m["name"] for m in json.loads(raw)["modules"]}
    allowed = set(MODULES) | secondary_processes()
    errors = []
    missing = set(MODULES) - names
    extra = names - allowed
    if missing or extra:
        errors.append(
            f"host/modules.json modules {sorted(names)} must cover contract modules {sorted(MODULES)}"
            f" (secondary processes allowed: {sorted(allowed - set(MODULES))})"
            + (f"; missing {sorted(missing)}" if missing else "")
            + (f"; unknown {sorted(extra)}" if extra else "")
        )
    return errors


EMIT_RE = re.compile(r"""\bemit\(\s*["']([^"']+)["']""")
IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+(va_\w+)", re.M)


def check_module_sources(contracts: dict[str, dict[str, Any]], root: Path = ROOT) -> list[str]:
    errors = []
    packages = {m: f"va_{m}" for m in MODULES}
    for m in MODULES:
        allowed_events = {wire_event_name(n) for n in events(contracts[m], "implemented")}
        for path in sorted((root / "modules" / m / "src").rglob("*.py")):
            rel = path.relative_to(root)
            text = path.read_text(encoding="utf-8")
            for mm in IMPORT_RE.finditer(text):
                if mm.group(1) != packages[m] and mm.group(1) in packages.values():
                    errors.append(f"{rel}: imports another module ({mm.group(1)}) — modules talk only via the host (MCP)")
            for mm in EMIT_RE.finditer(text):
                if mm.group(1) not in allowed_events:
                    errors.append(f"{rel}: emits event {mm.group(1)!r} not implemented in {m}.json notifications")
    return errors


FAKE_TOOL_RE = re.compile(r"@mcp\.tool\((?:name\s*=\s*[\"']([^\"']+)[\"'])?\)\s*\n\s*(?:async\s+)?def\s+(\w+)")


def check_fake_brain(contracts: dict[str, dict[str, Any]], root: Path = ROOT) -> list[str]:
    """Host test fakes (fixtures/fake_<module>.py) may only expose implemented tools of their module's contract."""
    errors = []
    for module, file in FAKE_MODULES.items():
        path = root / "host/tests/VoiceAssistant.Core.Tests/fixtures" / file
        if not path.exists() or module not in contracts:
            continue
        names = {a or b for a, b in FAKE_TOOL_RE.findall(path.read_text(encoding="utf-8"))}
        bad = names - implemented(contracts[module]) - TEST_ONLY_FAKE_TOOLS
        if bad:
            errors.append(f"{path.relative_to(root)}: tools not in {module} contract: {sorted(bad)}")
    return errors


# ---------------------------------------------------------------- generation
def bundle(contracts: dict[str, dict[str, Any]], common: dict[str, Any]) -> str:
    data = {
        "$comment": "GENERATED by scripts/gen_contracts.py from shared/contracts/{common,voice,personality,brain,memory}.json. "
                    "DO NOT EDIT — edit the per-module files and re-run the generator.",
        "contractVersion": common["version"],
        "common": common,
        "modules": contracts,
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def csharp(contracts: dict[str, dict[str, Any]], common: dict[str, Any]) -> str:
    out = [
        "// <auto-generated>",
        "// Generated by scripts/gen_contracts.py from shared/contracts/*.json (docs/ARCHITECTURE.md §7).",
        "// DO NOT EDIT: change the contract JSON and run `python3 scripts/gen_contracts.py`.",
        "// Only status=implemented tools/notifications get constants, so the host cannot call a planned tool.",
        "// </auto-generated>",
        "namespace VoiceAssistant.Core.Contracts;",
        "",
        "public static class ContractInfo",
        "{",
        f"    public const string Version = \"{common['version']}\";",
        "}",
        "",
        "public static class ModuleNames",
        "{",
    ]
    out += [f"    public const string {pascal(m)} = \"{m}\";" for m in contracts]
    out += [f"    public static readonly string[] All = [{', '.join(pascal(m) for m in contracts)}];", "}", "",
            "public static class ServerNames", "{"]
    out += [f"    public const string {pascal(m)} = \"{c['serverName']}\";" for m, c in contracts.items()]
    out.append("}")
    for m, c in contracts.items():
        names = sorted(implemented(c))
        out += ["", f"public static class {pascal(m)}Tools", "{"]
        out += [f"    public const string {pascal(n)} = \"{n}\";" for n in names]
        out += [f"    public static readonly string[] All = [{', '.join(pascal(n) for n in names)}];", "}"]
        evs = sorted(wire_event_name(n) for n in events(c, "implemented"))
        if evs:
            out += ["", f"/// <summary>Values of data.event in notifications/message from {m} "
                        f"(§7 notifications/{m}/*).</summary>",
                    f"public static class {pascal(m)}Events", "{"]
            out += [f"    public const string {pascal(e.split('/', 1)[1])} = \"{e}\";" for e in evs]
            out.append("}")
    return "\n".join(out) + "\n"
