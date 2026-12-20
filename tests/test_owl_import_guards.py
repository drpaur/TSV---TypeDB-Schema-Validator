"""Zero-mock tests for OWL/OBO 6 Import-Trap metadata extraction & policy bundle compilation in TSV."""

from __future__ import annotations

from pathlib import Path

import pytest

from typedb_schema_validator.cli import main as tsv_main
from typedb_schema_validator.layer2_owl import extract_owl_import_guards
from typedb_schema_validator.loader import load_schema
from typedb_schema_validator.policy_bundle import compile_policy_bundle, load_policy_bundle, save_policy_bundle

ROOT = Path(__file__).resolve().parents[1]
TRAP_DIR = ROOT / "examples" / "owl_import_traps"
OWL_PATH = TRAP_DIR / "mini_bio_traps.owl"
SCHEMA_PATH = TRAP_DIR / "01_schema.tql"
RBOX_PATH = TRAP_DIR / "rbox_rules.yaml"


def test_extract_owl_import_guards_all_six_structures() -> None:
    guards = extract_owl_import_guards([OWL_PATH])
    # Trap 1: inverseOf
    assert ["has_part", "part_of"] in guards["inverse_pairs"]
    # Trap 2: OWL 2 punning
    assert guards["punned_uris"] == ["ReactomeReaction_R1"]
    # Trap 4: TransitiveProperty + propertyChainAxiom
    assert "part_of" in guards["transitive_properties"]
    assert {"property": "part_of", "chain": ["part_of", "part_of"]} in guards["property_chains"]
    # Trap 5: owl:disjointWith + AllDisjointClasses
    assert ["OilMolecule", "WaterMolecule"] in guards["disjoint_pairs"]
    assert ["FemaleOrganism", "MaleOrganism"] in guards["disjoint_pairs"]
    assert ["FacialRegion", "NuclearStructure"] in guards["disjoint_pairs"]
    # Trap 6: owl:equivalentClass conjunction
    assert len(guards["equivalent_definitions"]) == 1
    eq = guards["equivalent_definitions"][0]
    assert eq["defined_class"] == "ViralPneumonia"
    assert eq["genus"] == ["Pneumonia"]
    assert eq["restrictions"] == [{"property": "causative_agent", "target": "Virus", "quantifier": "some"}]


def test_compile_policy_bundle_with_owl_guards_roundtrip(tmp_path: Path) -> None:
    schema = load_schema([SCHEMA_PATH])
    bundle = compile_policy_bundle(schema, rbox_path=RBOX_PATH, owl_files=[OWL_PATH])
    assert bundle.has_cross_edge_asp_rules is True
    assert bundle.owl_import_guards["punned_uris"] == ["ReactomeReaction_R1"]
    assert ["OilMolecule", "WaterMolecule"] in bundle.owl_import_guards["disjoint_pairs"]
    assert bundle.owl_import_guards["inverse_relation_pairs"][0]["rel_a"] == "has_part"
    assert "epistemic_level" in bundle.attribute_projection["categorical"]
    assert "quantifier" in bundle.attribute_projection["categorical"]
    assert "polarity" in bundle.attribute_projection["categorical"]

    out_json = save_policy_bundle(bundle, tmp_path / "policy_bundle.json")
    loaded = load_policy_bundle(out_json)
    assert loaded.owl_import_guards == bundle.owl_import_guards
    assert loaded.schema_hash == bundle.schema_hash


@pytest.mark.live
def test_live_owl_import_traps_schema_passes_tsv_layers_1_to_5(tmp_path: Path) -> None:
    bundle_out = tmp_path / "bio_traps_bundle.json"
    rc = tsv_main(
        [
            str(SCHEMA_PATH),
            "--rbox-rules",
            str(RBOX_PATH),
            "--live",
            "--typedb-version",
            "3.14.1",
            "--port",
            "1799",
            "--emit-policy-bundle",
            str(bundle_out),
            "--quiet",
        ]
    )
    assert rc == 0
    assert bundle_out.exists()
    # Confirm full compilation with OWL file extraction works identically
    schema = load_schema([SCHEMA_PATH])
    full_bundle = compile_policy_bundle(schema, rbox_path=RBOX_PATH, owl_files=[OWL_PATH])
    assert full_bundle.owl_import_guards["punned_uris"] == ["ReactomeReaction_R1"]
    assert len(full_bundle.owl_import_guards["equivalent_definitions"]) == 1
