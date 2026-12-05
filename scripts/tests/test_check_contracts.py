"""Negative tests: the contract checker must catch divergences (stdlib + pytest only)."""
import copy
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import contractlib as cl  # noqa: E402


def server_from_contract(contract):
    return [(n, t["input"]) for n, t in cl.tools(contract, "implemented").items()]


def test_repo_contracts_are_consistent():
    contracts = cl.load_all()
    assert cl.validate_files() == []
    assert cl.check_architecture(contracts) == []
    assert cl.check_host_calls(contracts) == []
    assert cl.check_module_sources(contracts) == []
    assert cl.check_module_registry() == []


def test_compare_server_detects_name_and_schema_drift():
    c = cl.load_contract("brain")
    good = server_from_contract(c)
    assert cl.compare_server("brain", c, "va-brain", good) == []
    renamed = [("chat" if n == "complete" else n, s) for n, s in good]
    errs = cl.compare_server("brain", c, "va-brain", renamed)
    assert any("'complete' is implemented" in e for e in errs) and any("'chat' (not in contract)" in e for e in errs)
    drift = [(n, {**s, "properties": {**s["properties"], "bogus": {}}}) if n == "complete" else (n, s) for n, s in good]
    assert any("input properties differ" in e for e in cl.compare_server("brain", c, None, drift))
    req = [(n, {**s, "required": []}) if n == "complete" else (n, s) for n, s in good]
    assert any("required differs" in e for e in cl.compare_server("brain", c, None, req))
    planned = good + [("wake.status", {"type": "object", "properties": {}})]
    assert any("status=planned" in e for e in cl.compare_server("voice", cl.load_contract("voice"), None, planned))
    assert any("serverName" in e for e in cl.compare_server("brain", c, "va-other", good))


def test_architecture_cross_check_detects_missing_tool():
    contracts = copy.deepcopy(cl.load_all())
    del contracts["memory"]["tools"]["export_notes"]
    assert any("missing in contract" in e for e in cl.check_architecture(contracts))


def test_host_scan_detects_wrong_module_and_literal(tmp_path):
    root = tmp_path
    shutil.copytree(cl.ROOT / "docs", root / "docs")
    src = root / "host" / "src" / "X"
    src.mkdir(parents=True)
    (src / "Bad.cs").write_text(
        'await m.CallAsync<CompleteResult>(ModuleNames.Memory, BrainTools.Complete, null, t);\n'
        'await m.CallAsync(ModuleNames.Brain, "chat", null, t);\n'
        'await m.CallAsync(ModuleNames.Voice, VoiceTools.WakeStatus, null, t);\n', encoding="utf-8")
    errs = cl.check_host_calls(cl.load_all(), root)
    assert len(errs) == 3, errs


def test_host_scan_checks_tool_bridge_registrations(tmp_path):
    """Function-calling tools are registered with generated constants, like CallAsync."""
    root = tmp_path
    shutil.copytree(cl.ROOT / "docs", root / "docs")
    src = root / "host" / "src" / "X"
    src.mkdir(parents=True)
    (src / "Tools.cs").write_text(
        'pipeline.Tools.Register(ModuleNames.Memory, MemoryTools.Remember, "ok");\n'
        'pipeline.Tools.Register(ModuleNames.Memory, "remember", "literal");\n'
        'pipeline.Tools.Register(ModuleNames.Brain, MemoryTools.Remember, "wrong module");\n', encoding="utf-8")
    errs = cl.check_host_calls(cl.load_all(), root)
    assert len(errs) == 2, errs


def test_new_module_is_discovered_from_its_contract_file(tmp_path):
    """Adding e.g. modules/music = drop shared/contracts/music.json (+ host/modules.json entry)."""
    shutil.copytree(cl.ROOT / "shared", tmp_path / "shared")
    shutil.copytree(cl.ROOT / "docs", tmp_path / "docs")
    music = {"module": "music", "serverName": "va-music", "version": cl.load_common()["version"], "tools": {
        "health": {"origin": "§7", "status": "implemented", "input": {"type": "object", "properties": {}}},
        "play": {"origin": "extension", "status": "implemented",
                 "input": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}}
    import json
    (tmp_path / "shared/contracts/music.json").write_text(json.dumps(music), encoding="utf-8")
    assert cl.discover_modules(tmp_path)[-1] == "music"
    contracts = {**cl.load_all(), "music": music}
    assert cl.check_architecture(contracts) == []  # not in §7 -> only extension tools (+ health) allowed
    assert 'public const string Play = "play";' in cl.csharp(contracts, cl.load_common())
    music["tools"]["play"]["origin"] = "§7"
    assert any("not described in ARCHITECTURE" in e for e in cl.check_architecture(contracts))


def test_secondary_process_is_allowed_in_the_registry(tmp_path):
    """voice-wake is a process of voice.json, not a new contract module — the registry may list it."""
    def write(names):
        (tmp_path / "host").mkdir(exist_ok=True)
        (tmp_path / "host" / "modules.json").write_text(
            json.dumps({"modules": [{"name": n, "command": ["x"]} for n in names]}), encoding="utf-8")

    write(list(cl.MODULES) + ["voice-wake"])
    assert cl.check_module_registry(tmp_path) == []
    write(list(cl.MODULES) + ["unknown-wake"])
    errs = cl.check_module_registry(tmp_path)
    assert any("unknown-wake" in e for e in errs), errs
