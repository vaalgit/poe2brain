# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

from poe2brain.config import REPO_ROOT, GameRealm
from poe2brain.setup import doctor, mcp_clients
from poe2brain.setup.uninstall import run_uninstall


def test_distribution_manifests_agree() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert project["scripts"]["poe2brain"] == project["scripts"]["poe2"]
    server = json.loads((REPO_ROOT / "server.json").read_text("utf-8"))
    package = server["packages"][0]
    assert package["version"] == server["version"] == project["version"]
    assert package["runtimeHint"] == "uvx" and package["transport"]["type"] == "stdio"
    assert package["runtimeArguments"] == [
        {"type": "named", "name": "--from", "value": f"poe2brain=={project['version']}"},
        {"type": "positional", "value": "poe2brain-mcp"},
    ]
    scoop = json.loads((REPO_ROOT / "bucket/poe2brain.json").read_text("utf-8"))
    brew = (REPO_ROOT / "Formula/poe2brain.rb").read_text("utf-8")
    # Both package managers follow the last public wheel, even during release preparation.
    assert scoop["url"].endswith(f"/poe2brain-{scoop['version']}-py3-none-any.whl")
    assert scoop["url"].startswith("https://files.pythonhosted.org/packages/")
    assert re.fullmatch("[0-9a-f]{64}", scoop["hash"])
    for key, field in (("url", "url"), ("version", "version"), ("sha256", "hash")):
        assert f'{key} "{scoop[field]}"' in brew
    assert scoop["license"] == project["license"]
    assert scoop["depends"] == "main/uv"


def test_native_client_previews_install_and_remove_only_our_entry(tmp_path: Path) -> None:
    clients = ["claude-desktop", "cursor", "opencode", "codex", "antigravity"]
    preview = mcp_clients.setup_mcp_clients(clients, home=tmp_path, dry_run=True)
    assert not list(tmp_path.iterdir())
    assert Path(preview["clients"]["antigravity"]["path"]) == (
        tmp_path.resolve() / ".gemini/config/mcp_config.json"
    )
    desktop = Path(preview["clients"]["claude-desktop"]["path"])
    assert desktop.name == "claude_desktop_config.json"
    assert desktop.is_relative_to(tmp_path.resolve())
    opencode = tmp_path / ".config/opencode/opencode.json"
    opencode.parent.mkdir(parents=True)
    initial = {"mcp": {"other": {"type": "remote"}}, "theme": "system"}
    opencode.write_text(json.dumps(initial), encoding="utf-8")
    result = mcp_clients.setup_mcp_clients(clients, home=tmp_path)
    for client, info in result["clients"].items():
        content = Path(info["path"]).read_text("utf-8")
        snippet = preview["clients"][client]["snippet"]
        if client == "codex":
            assert tomllib.loads(content) == tomllib.loads(snippet)
        elif client == "opencode":
            server = json.loads(content)["mcp"]["poe2brain"]
            assert server == json.loads(snippet)["mcp"]["poe2brain"]
            entry = result["entry"]
            assert server == {"type": "local", "command": [entry["command"], *entry["args"]]}
        else:
            assert json.loads(content) == json.loads(snippet)
    run_uninstall(home=tmp_path, remove_cache=False)
    assert json.loads(opencode.read_text("utf-8")) == initial
    assert not (tmp_path / ".claude.json").exists()


def test_uvx_preview_does_not_persist_ephemeral_cache(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mcp_clients, "REPO_ROOT", tmp_path)
    monkeypatch.setattr("sys.prefix", str(tmp_path / "custom" / "archive-v0" / "build"))
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path / "empty"))
    report = doctor.run_doctor(repo_dir=tmp_path, home=tmp_path)
    assert report["package_manager"] == "uvx"
    issue = next(i for i in report["issues"] if i["code"] == "pob2_missing")
    assert issue["fix"].startswith("uvx --from poe2brain poe2 bootstrap")
    entry = mcp_clients.build_mcp_server_entry(profile="core")
    assert entry["args"] == [
        "tool",
        "run",
        "--from",
        "poe2brain",
        "poe2brain-mcp",
        "--profile",
        "core",
    ]


@pytest.mark.parametrize("cn", [False, True])
def test_offline_doctor_reports_missing_runtime(monkeypatch, tmp_path: Path, cn: bool) -> None:
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path / "missing"))
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setattr(doctor, "get_game_realm", lambda: GameRealm.CN if cn else None)
    monkeypatch.setattr(doctor, "_probe_url", lambda *_: pytest.fail("offline probe"))
    report = doctor.run_doctor(repo_dir=tmp_path, home=tmp_path)
    issues = {i["code"]: i for i in report["issues"]}
    assert "UV_OFFLINE" in issues["uv_offline"]["fix"]
    assert "LuaJIT" in issues["pob2_missing"]["message"]
    assert issues["pob2_missing"]["fix"] == "poe2brain bootstrap pob2" + (" --cn" if cn else "")


def test_version_reads_tree_outside_cache(monkeypatch, tmp_path: Path) -> None:
    from poe2brain.cli import collect_engine_status

    runtime = tmp_path / "runtime"
    tree = runtime / "PathOfBuilding-PoE2/src/TreeData/1_0"
    tree.mkdir(parents=True)
    (tree / "tree.lua").write_text("return {}", encoding="utf-8")
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(runtime))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    status = collect_engine_status()
    assert status.pob2_tree_version == "1_0"
    assert status.pob2_tree_native_1_0


def test_doctor_tree_mismatch_and_network_fix(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(doctor, "detect_local_pob2_tree_version", lambda: "0_5")
    monkeypatch.setattr(doctor, "_probe_url", lambda *_: {"ok": False, "status": 403})
    update = doctor.get_update_status(cached_only=True)
    monkeypatch.setattr(doctor, "get_update_status", lambda **kw: update)
    report = doctor.run_doctor(home=tmp_path, check_network=True)
    fixes = {i["code"]: i["fix"] for i in report["issues"]}
    assert fixes["pob2_tree_lag"].endswith("--force")
    assert "HTTPS_PROXY" in fixes["github_unreachable"]
    assert "--cn" in fixes["github_unreachable"]
