"""Tests for generic schema diff, additive-only verification, and min=0 new owns enforcement."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from conftest import build_schema_from_text
from typedb_schema_validator.cli import main as cli_main
from typedb_schema_validator.loader import load_schema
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


_DIFF_BASE_TQL = """
define
  attribute id, value string;
  attribute tag, value string, @values("a", "b");
  attribute note, value string;
  entity node, owns id @key, owns tag @card(0..1), plays link:end;
  entity other, owns id @key;
  relation link, relates end @card(1..1);
"""


def test_schema_diff_r1_values_relax() -> None:
    base = build_schema_from_text(_DIFF_BASE_TQL)
    target = build_schema_from_text(_DIFF_BASE_TQL.replace('@values("a", "b")', '@values("a", "b", "c")'))
    res = run_schema_diff(base, target, require_additive=True, require_new_owns_min_zero=True)
    assert res.error_count == 0
    assert "relaxed" in res.extra and len(res.extra["relaxed"]) >= 1


def test_schema_diff_r2_owns_card_relax() -> None:
    base = build_schema_from_text(_DIFF_BASE_TQL)
    target = build_schema_from_text(_DIFF_BASE_TQL.replace("owns tag @card(0..1)", "owns tag @card(0..3)"))
    res = run_schema_diff(base, target, require_additive=True, require_new_owns_min_zero=True)
    assert res.error_count == 0
    assert "relaxed" in res.extra and len(res.extra["relaxed"]) >= 1


def test_schema_diff_r3_new_role_nonzero_min() -> None:
    base = build_schema_from_text(_DIFF_BASE_TQL)
    target = build_schema_from_text(
        _DIFF_BASE_TQL.replace("relates end @card(1..1);", "relates end @card(1..1), relates src @card(1..1);")
    )
    res = run_schema_diff(base, target, require_additive=True, require_new_owns_min_zero=True)
    errs = [f for f in res.findings if f.check == "new_role_nonzero_min_card" and f.severity == "ERROR"]
    assert len(errs) == 1
    assert res.error_count == 1
    assert "added_roles" in res.extra and len(res.extra["added_roles"]) == 1


def test_schema_diff_r4_new_plays_nonzero_min() -> None:
    base = build_schema_from_text(_DIFF_BASE_TQL)
    target = build_schema_from_text(
        _DIFF_BASE_TQL.replace("entity other, owns id @key;", "entity other, owns id @key, plays link:end @card(1..);")
    )
    res = run_schema_diff(base, target, require_additive=True, require_new_owns_min_zero=True)
    errs = [f for f in res.findings if f.check == "new_plays_nonzero_min_card" and f.severity == "ERROR"]
    assert len(errs) == 1
    assert res.error_count == 1
    assert "added_plays" in res.extra and len(res.extra["added_plays"]) == 1


def test_schema_diff_r5_remove_plays() -> None:
    base = build_schema_from_text(_DIFF_BASE_TQL)
    target = build_schema_from_text(_DIFF_BASE_TQL.replace(", plays link:end", ""))
    res = run_schema_diff(base, target, require_additive=True, require_new_owns_min_zero=True)
    errs = [f for f in res.findings if f.check == "non_additive_change" and f.severity == "ERROR"]
    assert len(errs) == 1
    assert res.error_count == 1


def test_schema_diff_r6_values_tighten() -> None:
    base = build_schema_from_text(_DIFF_BASE_TQL)
    target = build_schema_from_text(_DIFF_BASE_TQL.replace('@values("a", "b")', '@values("a")'))
    res = run_schema_diff(base, target, require_additive=True, require_new_owns_min_zero=True)
    errs = [f for f in res.findings if f.check == "non_additive_change" and f.severity == "ERROR"]
    assert len(errs) == 1
    assert res.error_count == 1


def test_schema_diff_r7_owns_card_tighten() -> None:
    base = build_schema_from_text(_DIFF_BASE_TQL)
    target = build_schema_from_text(_DIFF_BASE_TQL.replace("owns tag @card(0..1)", "owns tag @card(1..1)"))
    res = run_schema_diff(base, target, require_additive=True, require_new_owns_min_zero=True)
    errs = [f for f in res.findings if f.check == "non_additive_change" and f.severity == "ERROR"]
    assert len(errs) == 1
    assert res.error_count == 1


def test_schema_diff_r8_new_role_default_card() -> None:
    base = build_schema_from_text(_DIFF_BASE_TQL)
    target = build_schema_from_text(
        _DIFF_BASE_TQL.replace("relates end @card(1..1);", "relates end @card(1..1), relates src;")
    )
    res = run_schema_diff(base, target, require_additive=True, require_new_owns_min_zero=True)
    assert res.error_count == 0
    assert "added_roles" in res.extra and len(res.extra["added_roles"]) == 1
    assert res.extra["added_roles"][0]["min_card"] == 0


def test_schema_diff_owns_level_values_and_card_relax_tighten() -> None:
    base_v = build_schema_from_text(
        _DIFF_BASE_TQL.replace("entity other, owns id @key;", 'entity other, owns id @key, owns note @values("x", "y");')
    )
    target_v_relax = build_schema_from_text(
        _DIFF_BASE_TQL.replace("entity other, owns id @key;", 'entity other, owns id @key, owns note @values("x", "y", "z");')
    )
    target_v_tight = build_schema_from_text(
        _DIFF_BASE_TQL.replace("entity other, owns id @key;", 'entity other, owns id @key, owns note @values("x");')
    )
    res_vr = run_schema_diff(base_v, target_v_relax, require_additive=True, require_new_owns_min_zero=True)
    assert res_vr.error_count == 0
    assert "relaxed" in res_vr.extra and len(res_vr.extra["relaxed"]) >= 1

    res_vt = run_schema_diff(base_v, target_v_tight, require_additive=True, require_new_owns_min_zero=True)
    assert res_vt.error_count == 1
    assert any(f.check == "non_additive_change" and f.severity == "ERROR" for f in res_vt.findings)

    base_c = build_schema_from_text(
        _DIFF_BASE_TQL.replace("entity other, owns id @key;", "entity other, owns id @key, owns note @card(0..2);")
    )
    target_c_relax = build_schema_from_text(
        _DIFF_BASE_TQL.replace("entity other, owns id @key;", "entity other, owns id @key, owns note @card(0..);")
    )
    target_c_tight = build_schema_from_text(
        _DIFF_BASE_TQL.replace("entity other, owns id @key;", "entity other, owns id @key, owns note @card(1..2);")
    )
    res_cr = run_schema_diff(base_c, target_c_relax, require_additive=True, require_new_owns_min_zero=True)
    assert res_cr.error_count == 0
    assert "relaxed" in res_cr.extra and len(res_cr.extra["relaxed"]) >= 1

    res_ct = run_schema_diff(base_c, target_c_tight, require_additive=True, require_new_owns_min_zero=True)
    assert res_ct.error_count == 1
    assert any(f.check == "non_additive_change" and f.severity == "ERROR" for f in res_ct.findings)


def test_schema_diff_key_to_unique_regex_abstract_and_new_type_exemption() -> None:
    # @key -> @unique + @card(0..1) must be ERROR (identity change)
    b1 = build_schema_from_text("define\n  attribute id, value string;\n  entity node, owns id @key;\n")
    t1 = build_schema_from_text("define\n  attribute id, value string;\n  entity node, owns id @unique @card(0..1);\n")
    r1 = run_schema_diff(b1, t1, require_additive=True, require_new_owns_min_zero=True)
    assert r1.error_count == 1
    assert any(f.check == "non_additive_change" and f.severity == "ERROR" for f in r1.findings)

    # @regex edit is ERROR; @regex removal and @abstract removal are relaxed; new types exempt from min=0
    b2 = build_schema_from_text(
        """
define
  attribute a_rx, value string, @regex("^[a-z]+$");
  attribute b_rx, value string, @regex("^[a-z]+$");
  entity abs_ent @abstract, owns a_rx, owns b_rx;
"""
    )
    t2 = build_schema_from_text(
        """
define
  attribute a_rx, value string;
  attribute b_rx, value string, @regex("^[a-z0-9]+$");
  attribute new_id, value string;
  entity abs_ent, owns a_rx, owns b_rx;
  entity fresh_ent, owns new_id @key, plays fresh_rel:slot @card(1..);
  relation fresh_rel, relates slot @card(1..1);
"""
    )
    r2 = run_schema_diff(b2, t2, require_additive=True, require_new_owns_min_zero=True)
    assert r2.error_count == 1
    r2_errs = [f for f in r2.findings if f.severity == "ERROR"]
    assert len(r2_errs) == 1
    assert r2_errs[0].check == "non_additive_change"
    assert r2_errs[0].target == "b_rx"
    relaxed_targets = {item["target"] for item in r2.extra["relaxed"]}
    assert {"a_rx", "abs_ent"}.issubset(relaxed_targets)
    assert r2.extra["added_roles"] == []
    assert r2.extra["added_plays"] == []


def test_schema_diff_loader_path_r1_and_r3(tmp_path: Path) -> None:
    repo = tmp_path / "loader_diff_repo"
    (repo / "schema").mkdir(parents=True)
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)

    f1 = repo / "schema" / "01_base.tql"
    f1.write_text(_DIFF_BASE_TQL.lstrip(), encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "base"], check=True, capture_output=True)
    c_base = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    # Commit 2: R1 relaxation via loader.load_schema (@values widened + @values on new owns relaxed)
    f2 = repo / "schema" / "02_r1_relax.tql"
    f2.write_text(
        'redefine\n  attribute tag @values("a", "b", "c");\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "r1_relax"], check=True, capture_output=True)
    c_r1 = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    s_base = load_schema(git_repo=repo, commit=c_base, git_path="schema/")
    s_r1 = load_schema(git_repo=repo, commit=c_r1, git_path="schema/")
    diff_r1 = run_schema_diff(s_base, s_r1, require_additive=True, require_new_owns_min_zero=True)
    assert diff_r1.error_count == 0
    assert any(item["target"] == "tag" and "02_r1_relax.tql" in item["loc"] for item in diff_r1.extra["relaxed"])

    # Commit 3: R3 new role @card(1..1) on existing relation via loader.load_schema
    f3 = repo / "schema" / "03_r3_role.tql"
    f3.write_text(
        "define\n  relation link, relates src @card(1..1);\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "r3_role"], check=True, capture_output=True)
    c_r3 = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    s_r3 = load_schema(git_repo=repo, commit=c_r3, git_path="schema/")
    diff_r3 = run_schema_diff(s_r1, s_r3, require_additive=True, require_new_owns_min_zero=True)
    errs = [f for f in diff_r3.findings if f.check == "new_role_nonzero_min_card" and f.severity == "ERROR"]
    assert len(errs) == 1
    assert diff_r3.error_count == 1
    assert len(diff_r3.extra["added_roles"]) == 1
    assert diff_r3.extra["added_roles"][0]["role"] == "src"
    assert diff_r3.extra["added_roles"][0]["min_card"] == 1
    assert "03_r3_role.tql:" in diff_r3.extra["added_roles"][0]["loc"]
