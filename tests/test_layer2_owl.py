"""Tests for Layer 2 OWL 2 DL & RO validation (Owlready2 + HermiT)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from conftest import build_schema_from_text
from typedb_schema_validator.layer2_owl import run_layer2_owl
from typedb_schema_validator.loader import load_schema


def test_layer2_skipped_without_anchors(simple_social_dir: Path) -> None:
    schema = load_schema([simple_social_dir])
    res = run_layer2_owl(schema)
    assert res.skipped is True
    assert res.status == "SKIP"


def test_layer2_bfo_biomedical_passes(bfo_biomedical_dir: Path) -> None:
    schema = load_schema([bfo_biomedical_dir / "schema.tql"])
    res = run_layer2_owl(schema, anchors_path=bfo_biomedical_dir / "anchors.yaml")
    assert res.skipped is False
    assert res.error_count == 0
    assert res.stats["ontology_consistent"] is True
    assert res.stats["sibling_disjoint_groups_added"] >= 1
    assert res.stats["symmetric_properties_checked"] == 1
    assert res.stats["transitive_properties_checked"] == 1


def test_layer2_catches_disjoint_bfo_inheritance(tmp_path: Path, bfo_biomedical_dir: Path) -> None:
    owl_copy = tmp_path / "mini_bfo_ro.owl"
    shutil.copy2(bfo_biomedical_dir / "mini_bfo_ro.owl", owl_copy)
    anchors = tmp_path / "anchors.yaml"
    anchors.write_text(
        """
owl_files:
  - mini_bfo_ro.owl
entities:
  continuant_root: BFO_0000002
  impossible_process_child: BFO_0000015
""",
        encoding="utf-8",
    )
    schema = build_schema_from_text(
        """
define
  entity continuant_root @abstract;
  entity impossible_process_child sub continuant_root;
"""
    )
    res = run_layer2_owl(schema, anchors_path=anchors)
    assert res.error_count >= 1
    assert any(f.check == "owl_unsatisfiable_class" and f.target == "impossible_process_child" for f in res.findings)


def test_layer2_catches_ro_domain_range_and_symmetry_violations(tmp_path: Path, bfo_biomedical_dir: Path) -> None:
    owl_copy = tmp_path / "mini_bfo_ro.owl"
    shutil.copy2(bfo_biomedical_dir / "mini_bfo_ro.owl", owl_copy)
    anchors = tmp_path / "anchors.yaml"
    anchors.write_text(
        """
owl_files:
  - mini_bfo_ro.owl
entities:
  organism: BFO_0000040
  proc: BFO_0000015
relations:
  participates_in:
    property: RO_0000056
    domain_role: participant
    range_role: process
  interacts_with:
    property: RO_0002434
    domain_role: side_a
    range_role: side_b
  bad_chain:
    property: BFO_0000050
    domain_role: part
    range_role: whole
""",
        encoding="utf-8",
    )
    schema = build_schema_from_text(
        """
define
  entity organism,
    plays participates_in:participant,
    plays participates_in:process,
    plays interacts_with:side_a,
    plays bad_chain:part;
  entity proc,
    plays interacts_with:side_b,
    plays bad_chain:whole;
  relation participates_in,
    relates participant @card(1..1),
    relates process @card(1..1);
  relation interacts_with,
    relates side_a @card(1..1),
    relates side_b @card(1..1);
  relation bad_chain,
    relates part @card(1..1),
    relates whole @card(1..1);
"""
    )
    res = run_layer2_owl(schema, anchors_path=anchors)
    checks = {f.check for f in res.findings}
    assert "owl_relation_domain_range_unsat" in checks
    assert "owl_symmetric_asymmetric_players" in checks
    assert "owl_transitive_disjoint_ends" in checks
