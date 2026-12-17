"""Tests for generic schema diff, additive-only verification, and min=0 new owns enforcement."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from conftest import build_schema_from_text
from typedb_schema_validator.cli import main as cli_main
from typedb_schema_validator.schema_diff import run_schema_diff


def test_schema_diff_additive_owns_min_zero_passes() -> None:
    base = build_schema_from_text(
        """
define
  attribute id, value string;
  attribute batch_id, value string;
  entity node, owns id @key;
""",
        filename="base.tql",
    )
    target = build_schema_from_text(
        """
define
  attribute id, value string;
  attribute batch_id, value string;
  entity node, owns id @key, owns batch_id @card(0..1);
""",
        filename="patch.tql",
    )
    res = run_schema_diff(
        base,
        target,
        require_additive=True,
        require_new_owns_min_zero=True,
    )
    assert res.error_count == 0
    assert res.stats["added_owns_count"] == 1
    assert res.stats["removed_or_modified_count"] == 0
    added = res.extra["added_owns"]
    assert len(added) == 1
    assert added[0]["owner"] == "node"
    assert added[0]["attr"] == "batch_id"
    assert added[0]["card"] == "0..1"


def test_schema_diff_rejects_removed_or_modified_under_require_additive() -> None:
    base = build_schema_from_text(
        """
define
  attribute id, value string;
  attribute tag, value string, @values("a", "b");
  attribute old_only, value string;
  entity node, owns id @key, owns tag @card(0..1);
  relation link, relates end @card(1..1);
"""
    )
    target = build_schema_from_text(
        """
define
  attribute id, value string;
  attribute tag, value string, @values("a");
  entity node, owns id @key;
  relation link, relates end @card(0..1);
"""
    )
    res = run_schema_diff(base, target, require_additive=True)
    checks = {f.check for f in res.findings if f.severity == "ERROR"}
    assert "non_additive_change" in checks
    assert res.stats["removed_or_modified_count"] >= 3


def test_schema_diff_rejects_nonzero_min_card_on_new_owns() -> None:
    base = build_schema_from_text(
        """
define
  attribute id, value string;
  attribute req_note, value string;
  attribute key_code, value string;
  entity node, owns id @key;
"""
    )
    target = build_schema_from_text(
        """
define
  attribute id, value string;
  attribute req_note, value string;
  attribute key_code, value string;
  entity node, owns id @key, owns req_note @card(1..1), owns key_code @key;
"""
    )
    res = run_schema_diff(
        base,
        target,
        require_additive=True,
        require_new_owns_min_zero=True,
    )
    err_checks = [f for f in res.findings if f.check == "new_owns_nonzero_min_card" and f.severity == "ERROR"]
    assert len(err_checks) == 2


def test_cli_diff_base_commit_in_git_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "schema").mkdir(parents=True)
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)

    f1 = repo / "schema" / "01_base.tql"
    f1.write_text(
        'define\n  attribute id, value string;\n  attribute note, value string;\n  entity item, owns id @key;\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "v1"], check=True, capture_output=True)

    f2 = repo / "schema" / "02_patch.tql"
    f2.write_text(
        'define\n  item owns note @card(0..1);\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "v2"], check=True, capture_output=True)

    json_out = tmp_path / "report.json"
    rc = cli_main([
        "--git-repo", str(repo),
        "--commit", "HEAD",
        "--git-path", "schema/",
        "--diff-base-commit", "HEAD~1",
        "--require-additive",
        "--require-new-owns-min-zero",
        "--format", "json",
        "--json-output", str(json_out),
        "--quiet",
    ])
    assert rc == 0
    data = json.loads(json_out.read_text(encoding="utf-8"))
    layer_ids = [layer["id"] for layer in data["layers"]]
    assert "schema_diff" in layer_ids
