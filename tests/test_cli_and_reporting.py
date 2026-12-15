"""Tests for CLI entry point, exit codes, and Markdown/JSON reporting."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from typedb_schema_validator.cli import main


def _make_mock_typeql_check(tmp_path: Path) -> Path:
    wrapper = tmp_path / ("mock_typeql_check.bat" if sys.platform == "win32" else "mock_typeql_check.sh")
    if sys.platform == "win32":
        wrapper.write_text("@echo off\nexit /b 0\n", encoding="utf-8")
    else:
        wrapper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        wrapper.chmod(0o755)
    return wrapper


def test_cli_markdown_and_json_reports_pass(tmp_path: Path, simple_social_dir: Path) -> None:
    md_out = tmp_path / "report.md"
    json_out = tmp_path / "report.json"
    mock_bin = _make_mock_typeql_check(tmp_path)

    rc = main([
        str(simple_social_dir),
        "--typeql-check-bin",
        str(mock_bin),
        "--asp-rules",
        str(simple_social_dir / "custom_asp_rules.yaml"),
        "--format",
        "both",
        "-o",
        str(md_out),
        "--json-output",
        str(json_out),
        "--strict",
        "--quiet",
    ])
    assert rc == 0
    md_text = md_out.read_text(encoding="utf-8")
    assert "# TypeDB 3.x Schema Validation Report (`PASS`)" in md_text
    assert "## Layer Summary" in md_text

    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["summary"]["overall_status"] == "PASS"
    assert data["summary"]["errors"] == 0
    assert data["summary"]["warnings"] == 0
    assert len(data["layers"]) == 6


def test_cli_warns_under_strict_when_typeql_check_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, simple_social_dir: Path
) -> None:
    monkeypatch.delenv("TYPEQL_CHECK_BIN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    json_out = tmp_path / "warn_missing_bin.json"
    rc = main([
        str(simple_social_dir),
        "--format",
        "json",
        "--json-output",
        str(json_out),
        "--strict",
        "--quiet",
    ])
    assert rc == 1
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["summary"]["warnings"] >= 1
    layer1 = next(layer for layer in data["layers"] if layer["id"] == "layer1")
    assert any(f["check"] == "typeql_check_not_found" and f["severity"] == "WARNING" for f in layer1["findings"])


def test_cli_with_bfo_owl_and_anchors(tmp_path: Path, bfo_biomedical_dir: Path) -> None:
    json_out = tmp_path / "bfo.json"
    mock_bin = _make_mock_typeql_check(tmp_path)
    rc = main([
        str(bfo_biomedical_dir / "schema.tql"),
        "--typeql-check-bin",
        str(mock_bin),
        "--owl",
        str(bfo_biomedical_dir / "mini_bfo_ro.owl"),
        "--anchors",
        str(bfo_biomedical_dir / "anchors.yaml"),
        "--format",
        "json",
        "--json-output",
        str(json_out),
        "--strict",
        "--quiet",
    ])
    assert rc == 0
    data = json.loads(json_out.read_text(encoding="utf-8"))
    layer2 = next(layer for layer in data["layers"] if layer["id"] == "layer2")
    assert layer2["skipped"] is False
    assert layer2["status"] == "PASS"


def test_cli_strict_exit_code_and_error_exit_code(tmp_path: Path) -> None:
    warn_file = tmp_path / "warn.tql"
    warn_file.write_text("define\n  attribute label, value string;\n  entity box, owns label;\n", encoding="utf-8")

    assert main([str(warn_file), "--quiet", "-o", str(tmp_path / "w1.md")]) == 0
    assert main([str(warn_file), "--strict", "--quiet", "-o", str(tmp_path / "w2.md")]) == 1

    err_file = tmp_path / "err.tql"
    err_file.write_text("define\n  entity broken sub missing_parent;\n", encoding="utf-8")
    assert main([str(err_file), "--quiet", "-o", str(tmp_path / "e1.md")]) == 1


def test_cli_rejects_invalid_args_and_forbidden_port(simple_social_dir: Path) -> None:
    assert main(["--quiet"]) == 2
    assert main([str(simple_social_dir), "--live", "--port", "1729", "--quiet"]) == 2


def test_cli_git_repo_mode(tmp_path: Path) -> None:
    repo = tmp_path / "git_schema"
    repo.mkdir()
    (repo / "schema.tql").write_text(
        "define\n  attribute uid, value string;\n  entity item, owns uid @key;\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    json_out = tmp_path / "git_report.json"
    mock_bin = _make_mock_typeql_check(tmp_path)
    rc = main([
        "--git-repo",
        str(repo),
        "--commit",
        "HEAD",
        "--typeql-check-bin",
        str(mock_bin),
        "--format",
        "json",
        "--json-output",
        str(json_out),
        "--strict",
        "--quiet",
    ])
    assert rc == 0
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["source"]["git_commit"] is not None
    assert data["summary"]["overall_status"] == "PASS"
