"""Zero-mock tests for OWL/OBO 6 Import-Trap metadata extraction & policy bundle compilation in TSV."""

from __future__ import annotations

import os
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
    argv = [
        str(SCHEMA_PATH),
        "--rbox-rules",
        str(RBOX_PATH),
        "--live",
        "--typedb-version",
        "3.14.1",
        "--port",
        os.environ.get("TYPEDB_LIVE_PORT", "1799"),
        "--emit-policy-bundle",
        str(bundle_out),
        "--quiet",
    ]
    if os.environ.get("TYPEDB_LIVE_EXTERNAL", "").strip().lower() in {"1", "true", "yes"}:
        argv.append("--no-docker")
    rc = tsv_main(argv)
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
    "has_self_restrictions",
    "complement_of_axioms",
    "union_of_axioms",
    "one_of_axioms",
    "annotated_axioms",
    "subclass_restrictions",
    "equivalent_class_axioms",
    "equivalent_named_class",
    "disjoint_with_axioms",
    "all_disjoint_classes",
    "disjoint_union_of",
    "punned_uris",
    "inverse_of_axioms",
    "transitive_properties",
    "symmetric_properties",
    "asymmetric_properties",
    "reflexive_properties",
    "irreflexive_properties",
    "functional_properties",
    "inverse_functional_properties",
    "property_chain_axioms",
    "property_disjoint_with",
    "negative_property_assertions",
    "has_key",
    "object_inverse_of",
    "unrecognized_owl_elements",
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


def test_all_22_owl_forms_fixture_and_unrecognized_elements(tmp_path: Path) -> None:
    fixture = ROOT / "tests" / "fixtures" / "all_22_owl_forms.owl"
    guards = extract_owl_import_guards([fixture])
    census = guards["owl_axiom_census"]
    assert set(census.keys()) == EXPECTED_CENSUS_KEYS
    assert census["unrecognized_owl_elements"] == 0
    assert guards["owl_axiom_census_unrecognized"] == {}
    assert census["gci_axioms"] == 1
    assert census["nested_anonymous_fillers"] == 1
    assert census["cardinality_restrictions"] == 1
    assert census["has_value_restrictions"] == 1
    assert census["has_self_restrictions"] == 1
    assert census["complement_of_axioms"] == 1
    assert census["union_of_axioms"] == 1
    assert census["one_of_axioms"] == 1
    assert census["annotated_axioms"] == 1
    assert census["subclass_restrictions"] == 4
    assert census["equivalent_class_axioms"] == 1
    assert census["equivalent_named_class"] == 1
    assert census["disjoint_with_axioms"] == 1
    assert census["all_disjoint_classes"] == 1
    assert census["disjoint_union_of"] == 1
    assert census["punned_uris"] == 1
    assert census["inverse_of_axioms"] == 1
    assert census["transitive_properties"] == 1
    assert census["symmetric_properties"] == 1
    assert census["asymmetric_properties"] == 1
    assert census["reflexive_properties"] == 1
    assert census["irreflexive_properties"] == 1
    assert census["functional_properties"] == 1
    assert census["inverse_functional_properties"] == 1
    assert census["property_chain_axioms"] == 1
    assert census["property_disjoint_with"] == 1
    assert census["negative_property_assertions"] == 1
    assert census["has_key"] == 1
    assert census["object_inverse_of"] == 1

    # Unknown OWL element owl:fooBar MUST trigger form 23 unrecognized_owl_elements == 1
    unk_owl = tmp_path / "unknown_elem.owl"
    unk_owl.write_text(
        """<?xml version="1.0"?>
<rdf:RDF xmlns:owl="http://www.w3.org/2002/07/owl#"
         xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <owl:Ontology rdf:about="http://example.org/u"/>
  <owl:Class rdf:about="http://example.org/u#A">
    <owl:fooBar rdf:resource="http://example.org/u#B"/>
  </owl:Class>
  <owl:Restriction><owl:hasSelf rdf:datatype="http://www.w3.org/2001/XMLSchema#boolean">true</owl:hasSelf></owl:Restriction>
</rdf:RDF>
""",
        encoding="utf-8",
    )
    ug = extract_owl_import_guards([unk_owl])
    assert ug["owl_axiom_census"]["has_self_restrictions"] == 1
    assert ug["owl_axiom_census"]["unrecognized_owl_elements"] == 1
    assert ug["owl_axiom_census_unrecognized"] == {"fooBar": 1}


def test_owl_missing_and_non_rdfxml_files_raise_hard_errors(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.owl"
    with pytest.raises(ValueError, match="does not exist"):
        extract_owl_import_guards([missing])

    obo_file = tmp_path / "sample.obo"
    obo_file.write_text("format-version: 1.4\n[Term]\nid: TEST:001\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid RDF/XML"):
        extract_owl_import_guards([obo_file])


def test_bundle_null_census_unresolved_warnings_forbidden_values_and_asp_guard(tmp_path: Path) -> None:
    schema = load_schema([SCHEMA_PATH])
    # Without owl_files -> owl_axiom_census MUST be None (never fake zeros!)
    b_no_owl = compile_policy_bundle(schema, rbox_path=RBOX_PATH)
    assert b_no_owl.owl_import_guards["owl_axiom_census"] is None

    # Unknown top-level key + unresolved guard attr -> warning, and --strict blocks bundle emission!
    bad_rbox = tmp_path / "bad_rbox.yaml"
    bad_rbox.write_text(
        """unknown_top_key: 123
forbidden_values:
  - id: forbid_ui
    owner: has_part
    attr: provenance_op
    values: [ui_nav]
    disposition: REJECT
    message: "ui_nav forbidden"
owl_import_guards:
  epistemic_level_attr: nonexistent_ep_attr
  inverse_relation_pairs:
    - rel_a: has_part
      roles_a: [whole, part]
      rel_b: part_of
      roles_b: [part, whole]
""",
        encoding="utf-8",
    )
    b_warn = compile_policy_bundle(schema, rbox_path=bad_rbox)
    assert "provenance_op" in b_warn.attribute_projection["categorical"]
    assert any("unknown_top_key" in w for w in b_warn.bundle_warnings)
    assert any("nonexistent_ep_attr" in w for w in b_warn.owl_import_guards_unresolved)

    out_b = tmp_path / "should_not_exist.json"
    rc = tsv_main(
        [
            str(SCHEMA_PATH),
            "--rbox-rules",
            str(bad_rbox),
            "--strict",
            "--emit-policy-bundle",
            str(out_b),
            "--quiet",
        ]
    )
    assert rc == 1
    assert not out_b.exists()

    # asp_rules with string literal in integer-interned predicate -> hard ValueError!
    with pytest.raises(ValueError, match="string literal"):
        compile_policy_bundle(
            schema,
            rbox_config={"asp_rules": 'gate_reject(b, "r", R, R) :- b_attr(b, R, "polarity", "negative").'},
        )


def test_owl_property_relation_map_auto_translates_without_spurious_warnings(tmp_path: Path) -> None:
    schema = load_schema([SCHEMA_PATH])
    owl_file = tmp_path / "inv_trans.owl"
    owl_file.write_text(
        """<?xml version="1.0"?>
<rdf:RDF xmlns:owl="http://www.w3.org/2002/07/owl#"
         xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <owl:Ontology rdf:about="http://example.org/m"/>
  <owl:ObjectProperty rdf:about="http://example.org/m#has_part">
    <owl:inverseOf rdf:resource="http://example.org/m#part_of"/>
  </owl:ObjectProperty>
  <owl:ObjectProperty rdf:about="http://example.org/m#part_of">
    <rdf:type rdf:resource="http://www.w3.org/2002/07/owl#TransitiveProperty"/>
  </owl:ObjectProperty>
</rdf:RDF>
""",
        encoding="utf-8",
    )
    mapped_rbox = tmp_path / "mapped.yaml"
    mapped_rbox.write_text(
        """owl_import_guards:
  property_relation_map:
    has_part:
      relation: has_part
      from_role: whole
      to_role: part
    part_of:
      relation: part_of
      from_role: part
      to_role: whole
""",
        encoding="utf-8",
    )
    b_mapped = compile_policy_bundle(schema, rbox_path=mapped_rbox, owl_files=[owl_file])
    assert b_mapped.owl_import_guards["inverse_relation_pairs"] == [
        {"rel_a": "has_part", "rel_b": "part_of", "roles_a": ["whole", "part"], "roles_b": ["part", "whole"]}
    ]
    assert b_mapped.owl_import_guards["transitive_relations"] == ["part_of"]
    assert not b_mapped.owl_import_guards_unresolved
    assert not b_mapped.bundle_warnings

    # Without property_relation_map -> still warns loudly!
    b_unmapped = compile_policy_bundle(schema, owl_files=[owl_file])
    assert any("inverse_pairs" in w for w in b_unmapped.bundle_warnings)
    assert any("transitive_properties" in w for w in b_unmapped.bundle_warnings)


def test_audit_points_5_6_7_manual_census_forbidden_values_and_obo_layer2(tmp_path: Path) -> None:
    schema = load_schema([SCHEMA_PATH])

    # Point 5: manual owl_axiom_census without --owl MUST be ignored (null) + warned!
    b_man = compile_policy_bundle(
        schema,
        owl_import_guards={"owl_axiom_census": {"gci_axioms": 0}},
    )
    assert b_man.owl_import_guards["owl_axiom_census"] is None
    assert any("manual 'owl_axiom_census'" in w for w in b_man.bundle_warnings)

    # Point 6: forbidden_values bad owner / bad attr / empty values MUST warn loudly!
    b_fv = compile_policy_bundle(
        schema,
        rbox_config={
            "forbidden_values": [
                {"id": "bad_owner", "owner": "no_such_type", "attr": "provenance_op", "values": ["x"]},
                {"id": "bad_attr", "owner": "has_part", "attr": "no_such_attr", "values": ["x"]},
                {"id": "empty_vals", "owner": "has_part", "attr": "provenance_op", "values": []},
            ]
        },
    )
    assert any("bad_owner" in w and "unknown owner" in w for w in b_fv.bundle_warnings)
    assert any("bad_attr" in w and "unknown attribute" in w for w in b_fv.bundle_warnings)
    assert any("empty_vals" in w and "non-empty list" in w for w in b_fv.bundle_warnings)

    # Point 7: OBO file passed to Layer 2 CLI MUST exit 2 with clean 'not valid RDF/XML' (no traceback!)
    obo = tmp_path / "bad.obo"
    obo.write_text("format-version: 1.4\n[Term]\nid: T:001\n", encoding="utf-8")
    anchors = tmp_path / "anchors.yaml"
    anchors.write_text("entities:\n  ontology_concept: T_001\n", encoding="utf-8")
    import io
    from contextlib import redirect_stderr
    err_buf = io.StringIO()
    with redirect_stderr(err_buf):
        rc = tsv_main([str(SCHEMA_PATH), "--owl", str(obo), "--anchors", str(anchors), "--quiet"])
    assert rc == 2
    assert "not valid RDF/XML" in err_buf.getvalue()
    assert "Traceback" not in err_buf.getvalue()
