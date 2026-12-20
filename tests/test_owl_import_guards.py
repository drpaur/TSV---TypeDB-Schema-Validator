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


EXPECTED_CENSUS_KEYS = {
    "gci_axioms",
    "nested_anonymous_fillers",
    "cardinality_restrictions",
    "has_value_restrictions",
    "complement_of_axioms",
    "union_of_axioms",
    "one_of_axioms",
    "annotated_axioms",
    "punned_uris",
    "inverse_of_axioms",
    "transitive_properties",
    "property_chain_axioms",
    "disjoint_with_axioms",
    "all_disjoint_classes",
    "equivalent_class_axioms",
}


def test_owl_axiom_census_zero_inclusive_and_complex_forms(tmp_path: Path) -> None:
    # 1. Clean ontology: ALL 15 keys must still be present (with 0s for absent forms!)
    base_guards = extract_owl_import_guards([OWL_PATH])
    base_census = base_guards["owl_axiom_census"]
    assert set(base_census.keys()) == EXPECTED_CENSUS_KEYS
    assert base_census["gci_axioms"] == 0
    assert base_census["nested_anonymous_fillers"] == 0
    assert base_census["cardinality_restrictions"] == 0
    assert base_census["has_value_restrictions"] == 0
    assert base_census["complement_of_axioms"] == 0
    assert base_census["union_of_axioms"] == 0
    assert base_census["one_of_axioms"] == 0
    assert base_census["annotated_axioms"] == 0
    assert base_census["punned_uris"] == 1
    assert base_census["inverse_of_axioms"] == 1
    assert base_census["transitive_properties"] == 1
    assert base_census["property_chain_axioms"] == 1
    assert base_census["disjoint_with_axioms"] == 2
    assert base_census["all_disjoint_classes"] == 1
    assert base_census["equivalent_class_axioms"] == 1

    # 2. Complex ontology with GCI, nested anonymous filler, qualified cardinality, hasValue, complementOf, unionOf, Axiom
    complex_owl = tmp_path / "complex_forms.owl"
    complex_owl.write_text(
        """<?xml version="1.0"?>
<rdf:RDF xmlns="http://example.org/cx#"
         xmlns:owl="http://www.w3.org/2002/07/owl#"
         xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#">
  <owl:Ontology rdf:about="http://example.org/cx"/>
  <owl:Class>
    <rdfs:subClassOf rdf:resource="http://example.org/cx#TargetClass"/>
  </owl:Class>
  <owl:Class rdf:about="http://example.org/cx#ComplexA">
    <rdfs:subClassOf>
      <owl:Restriction>
        <owl:onProperty rdf:resource="http://example.org/cx#r"/>
        <owl:someValuesFrom>
          <owl:Class>
            <owl:intersectionOf rdf:parseType="Collection">
              <rdf:Description rdf:about="http://example.org/cx#B"/>
              <owl:Class><owl:complementOf rdf:resource="http://example.org/cx#C"/></owl:Class>
            </owl:intersectionOf>
          </owl:Class>
        </owl:someValuesFrom>
      </owl:Restriction>
    </rdfs:subClassOf>
    <rdfs:subClassOf>
      <owl:Restriction>
        <owl:onProperty rdf:resource="http://example.org/cx#r2"/>
        <owl:minQualifiedCardinality rdf:datatype="http://www.w3.org/2001/XMLSchema#nonNegativeInteger">2</owl:minQualifiedCardinality>
      </owl:Restriction>
    </rdfs:subClassOf>
    <rdfs:subClassOf>
      <owl:Restriction>
        <owl:onProperty rdf:resource="http://example.org/cx#r3"/>
        <owl:hasValue rdf:resource="http://example.org/cx#ind1"/>
      </owl:Restriction>
    </rdfs:subClassOf>
    <rdfs:subClassOf>
      <owl:Class>
        <owl:unionOf rdf:parseType="Collection">
          <rdf:Description rdf:about="http://example.org/cx#X"/>
          <rdf:Description rdf:about="http://example.org/cx#Y"/>
        </owl:unionOf>
      </owl:Class>
    </rdfs:subClassOf>
  </owl:Class>
  <owl:Axiom>
    <owl:annotatedSource rdf:resource="http://example.org/cx#ComplexA"/>
  </owl:Axiom>
</rdf:RDF>
""",
        encoding="utf-8",
    )
    cx_guards = extract_owl_import_guards([complex_owl])
    cx_census = cx_guards["owl_axiom_census"]
    assert set(cx_census.keys()) == EXPECTED_CENSUS_KEYS
    assert cx_census["gci_axioms"] == 1
    assert cx_census["nested_anonymous_fillers"] == 1
    assert cx_census["cardinality_restrictions"] == 1
    assert cx_census["has_value_restrictions"] == 1
    assert cx_census["complement_of_axioms"] == 1
    assert cx_census["union_of_axioms"] == 1
    assert cx_census["one_of_axioms"] == 0
    assert cx_census["annotated_axioms"] == 1

    # Verify census survives PolicyBundle roundtrip
    schema = load_schema([SCHEMA_PATH])
    bundle = compile_policy_bundle(schema, rbox_path=RBOX_PATH, owl_files=[complex_owl])
    assert bundle.owl_import_guards["owl_axiom_census"] == cx_census
