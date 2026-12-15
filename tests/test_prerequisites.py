"""Tests for mandatory external prerequisite checks, warnings, and loader file filters."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from typedb_schema_validator import cli
from typedb_schema_validator.layer1_syntax import run_layer1_syntax
from typedb_schema_validator.layer2_owl import run_layer2_owl
from typedb_schema_validator.layer5_live import run_layer5_live
from typedb_schema_validator.loader import load_schema
from typedb_schema_validator.prerequisites import (
    PrerequisiteStatus,
    check_docker,
    check_java,
    check_typeql_check,
    parse_java_major_version,
)
from typedb_schema_validator.reporting import ValidationReport, render_markdown


def test_parse_java_major_version() -> None:
    assert parse_java_major_version('java version "1.8.0_361"') == 8
    assert parse_java_major_version('openjdk version "11.0.28" 2025-07-15') == 11
    assert parse_java_major_version('openjdk version "17.0.9"') == 17
    assert parse_java_major_version('openjdk version "21.0.8"') == 21
    assert parse_java_major_version("not a java version") is None


def test_check_typeql_check_missing_and_present(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("TYPEQL_CHECK_BIN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    st_missing = check_typeql_check()
    assert st_missing.available is False
    assert st_missing.layer == "Layer 1"

    fake_bin = tmp_path / "typeql-check"
    fake_bin.write_text("echo ok", encoding="utf-8")
    st_present = check_typeql_check(fake_bin)
    assert st_present.available is True
    assert st_present.detail == str(fake_bin)


def test_check_java_missing_and_old_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    st_none = check_java(min_major=11)
    assert st_none.available is False
    assert "not found" in st_none.detail

    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/java")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="", stderr='java version "1.8.0_361"'),
    )
    st_old = check_java(min_major=11)
    assert st_old.available is False
    assert "Java 8" in st_old.detail


def test_check_docker_missing_and_daemon_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    st_none = check_docker(check_daemon=True)
    assert st_none.available is False

    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/docker")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout="", stderr="Cannot connect to the Docker daemon"),
    )
    st_down = check_docker(check_daemon=True)
    assert st_down.available is False
    assert "unreachable" in st_down.detail


def test_layer1_warns_when_typeql_check_missing(
    monkeypatch: pytest.MonkeyPatch, simple_social_dir: Path
) -> None:
    monkeypatch.delenv("TYPEQL_CHECK_BIN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    schema = load_schema([simple_social_dir])
    res = run_layer1_syntax(schema)
    assert any(
        f.check == "typeql_check_not_found" and f.severity == "WARNING"
        for f in res.findings
    )


def test_layer2_warns_when_java_missing(
    monkeypatch: pytest.MonkeyPatch, bfo_biomedical_dir: Path
) -> None:
    monkeypatch.setattr(
        "typedb_schema_validator.layer2_owl.check_java",
        lambda min_major=11: PrerequisiteStatus(
            name="java (>=11)",
            layer="Layer 2",
            available=False,
            detail="'java' executable not found on PATH",
            install_hint="Install JRE 11+",
        ),
    )
    schema = load_schema([bfo_biomedical_dir / "schema.tql"])
    res = run_layer2_owl(schema, anchors_path=bfo_biomedical_dir / "anchors.yaml")
    assert res.skipped is True
    assert res.warning_count == 1
    assert res.findings[0].check == "java_prerequisite_missing"

    report = ValidationReport(schema=schema, layers=[res])
    assert report.total_warnings == 1
    md = render_markdown(report)
    assert "java_prerequisite_missing" in md


def test_layer5_warns_when_docker_missing(
    monkeypatch: pytest.MonkeyPatch, simple_social_dir: Path
) -> None:
    monkeypatch.setattr(
        "typedb_schema_validator.layer5_live.check_docker",
        lambda check_daemon=True: PrerequisiteStatus(
            name="docker",
            layer="Layer 5",
            available=False,
            detail="'docker' executable not found on PATH",
            install_hint="Install Docker",
        ),
    )
    schema = load_schema([simple_social_dir])
    res = run_layer5_live(schema, manage_docker=True)
    assert res.skipped is True
    assert res.warning_count == 1
    assert res.findings[0].check == "docker_prerequisite_missing"


def test_cli_check_env_exit_codes(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(
        cli,
        "check_all_prerequisites",
        lambda **_kwargs: [
            PrerequisiteStatus("typeql-check", "Layer 1", True, "/bin/typeql-check", "hint"),
            PrerequisiteStatus("java (>=11)", "Layer 2", True, "Java 17", "hint"),
            PrerequisiteStatus("docker", "Layer 5", True, "Docker 27", "hint"),
        ],
    )
    assert cli.main(["--check-env"]) == 0
    assert "All external prerequisites are available." in capsys.readouterr().out

    monkeypatch.setattr(
        cli,
        "check_all_prerequisites",
        lambda **_kwargs: [
            PrerequisiteStatus("typeql-check", "Layer 1", False, "Not found", "Put on PATH"),
            PrerequisiteStatus("java (>=11)", "Layer 2", True, "Java 17", "hint"),
            PrerequisiteStatus("docker", "Layer 5", True, "Docker 27", "hint"),
        ],
    )
    assert cli.main(["--check-env"]) == 1
    assert "WARNING:" in capsys.readouterr().out


def test_loader_include_and_exclude_patterns(tmp_path: Path) -> None:
    (tmp_path / "01_core.tql").write_text("define\n  attribute uid, value string;\n  entity item, owns uid @key;\n", encoding="utf-8")
    (tmp_path / "99_draft.tql").write_text("define\n  entity ignored_ent;\n", encoding="utf-8")
    schema = load_schema([tmp_path], include_pattern=r"^0\d_.*\.tql$")
    assert "item" in schema.types
    assert "ignored_ent" not in schema.types

    schema_excl = load_schema([tmp_path], exclude_pattern=r"draft")
    assert "item" in schema_excl.types
    assert "ignored_ent" not in schema_excl.types
