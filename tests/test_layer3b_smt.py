"""Tests for Layer 3b Z3 SMT cardinality, satisfiability, and grounding validator."""

from __future__ import annotations

from pathlib import Path

from conftest import build_schema_from_text
from typedb_schema_validator.layer3b_smt import run_layer3b_smt
from typedb_schema_validator.loader import load_schema


def test_layer3b_clean_schema_and_reification_grounding(simple_social_dir: Path) -> None:
    schema = load_schema([simple_social_dir])
    res = run_layer3b_smt(schema)
    assert res.error_count == 0
    assert res.warning_count == 0
    assert res.stats["relations_sat"] == res.stats["concrete_relations_checked"]
    assert res.stats["reification_relations_grounded"] >= 1
    assert res.stats["max_grounding_depth"] >= 2
    assert res.stats["mandatory_role_cycles"] == 0


def test_layer3b_catches_unsat_owns_and_relation_and_cycles() -> None:
    schema = build_schema_from_text(
        """
define
  attribute tag, value string;
  entity parent_ent, owns tag @card(2..3);
  entity child_ent sub parent_ent, owns tag @card(0..1);
  relation impossible_rel,
    relates slot @card(1..1);
  relation cycle_a,
    relates to_b @card(1..1),
    plays cycle_b:to_a;
  relation cycle_b,
    relates to_a @card(1..1),
    plays cycle_a:to_b;
"""
    )
    res = run_layer3b_smt(schema)
    checks = {f.check for f in res.findings}
    assert "unsat_inherited_owns_card" in checks
    assert "unsat_relation_instance" in checks
    assert "mandatory_role_cycle_ungroundable" in checks


def test_layer3b_underconstrained_core_roles_and_aux_exemption() -> None:
    schema = build_schema_from_text(
        """
define
  attribute id, value string;
  entity node, owns id @key, plays edge:src, plays edge:dst, plays edge:ctx;
  relation edge,
    owns id @key,
    relates src @card(1..1),
    relates dst @card(1..1),
    relates ctx;
"""
    )
    res_warn = run_layer3b_smt(schema)
    assert any(f.check == "underconstrained_core_roles" and f.severity == "WARNING" for f in res_warn.findings)

    res_ok = run_layer3b_smt(schema, auxiliary_roles=["ctx"])
    assert res_ok.warning_count == 0
