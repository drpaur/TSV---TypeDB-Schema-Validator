"""Tests for Layer 3a Clingo ASP + clingexplaid MUS validator."""

from __future__ import annotations

from pathlib import Path

from conftest import build_schema_from_text
from typedb_schema_validator.layer3a_asp import run_layer3a_asp
from typedb_schema_validator.loader import load_schema


def test_layer3a_clean_schema_with_custom_rules(simple_social_dir: Path) -> None:
    schema = load_schema([simple_social_dir])
    res = run_layer3a_asp(schema, asp_rules_path=simple_social_dir / "custom_asp_rules.yaml")
    assert res.error_count == 0
    assert res.stats["hard_constraints_unsat"] is False
    assert res.stats["mus_count"] == 0
    assert any(f.check == "reified_relation" and f.severity == "INFO" for f in res.findings)


def test_layer3a_detects_structural_errors_and_extracts_mus() -> None:
    schema = build_schema_from_text(
        """
define
  attribute id, value string;
  entity user, owns id @key, plays broken_rel:left;
  relation broken_rel,
    owns id @key,
    relates left @card(1..1),
    relates nobody_plays @card(1..1);
  relation roleless_rel, owns id @key;
  relation bad_child sub broken_rel,
    relates sub_role as nonexistent_parent_role;
"""
    )
    res = run_layer3a_asp(schema)
    checks = {f.check for f in res.findings}
    assert "unplayable_role" in checks
    assert "roleless_relation" in checks
    assert "bad_role_override" in checks
    assert res.stats["hard_constraints_unsat"] is True
    assert res.stats["mus_count"] >= 1
    assert "mus_error" not in res.stats
    assert len(res.extra["mus"]) >= 1


def test_layer3a_custom_forbidden_players_and_allowlist(tmp_path: Path, simple_social_dir: Path) -> None:
    rules_yaml = tmp_path / "rules.yaml"
    rules_yaml.write_text(
        """
forbidden_players:
  - name: forbid_org_in_partnership
    severity: ERROR
    relation: partnership
    role: partner
    player: organization
    message: "Test forbidden player rule"
allowlist:
  - check: keyless_concrete_type
    target: transient_box -> entity
    reason: "Allowed transient entity"
""",
        encoding="utf-8",
    )
    schema = load_schema([simple_social_dir])
    res = run_layer3a_asp(schema, asp_rules_path=rules_yaml)
    assert any(f.check == "forbid_org_in_partnership" and f.severity == "ERROR" for f in res.findings)

    # Test allowlist downgrading WARNING -> INFO
    s2 = build_schema_from_text("define\n  attribute label, value string;\n  entity transient_box, owns label;\n")
    res2 = run_layer3a_asp(s2, asp_rules_path=rules_yaml)
    assert any(f.check == "keyless_concrete_type" and f.severity == "INFO" for f in res2.findings)
