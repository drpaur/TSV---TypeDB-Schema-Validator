"""Tests for Policy Bundle compilation, roundtrip, drift check, and CLI emission."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from typedb_schema_validator.cli import main as cli_main
from typedb_schema_validator.loader import load_schema
from typedb_schema_validator.policy_bundle import (
    compile_policy_bundle,
    load_policy_bundle,
    save_policy_bundle,
)


def test_compile_and_roundtrip_policy_bundle(simple_social_dir: Path, tmp_path: Path) -> None:
    schema = load_schema([simple_social_dir])
    bundle = compile_policy_bundle(schema, rbox_path=simple_social_dir / "rbox_rules.yaml")

    # 4-bucket attribute projection keeps unreferenced attributes out of ASP
    proj = bundle.attribute_projection
    assert "account_tier" in proj["categorical"]
    assert "email" in proj["presence_only"]
    assert "endorsement_note" in proj["dropped_for_asp"]
    assert bundle.has_cross_edge_asp_rules is True

    # TypeDB 3 semantics: `relates admin as member` does NOT inherit `plays membership:member`
    admin_players = bundle.effective_roles["admin_membership"]["admin"]["allowed_players"]
    assert admin_players == ["person"]
    assert "organization" not in admin_players

    # JSON roundtrip & schema_hash drift protection
    out = save_policy_bundle(bundle, tmp_path / "policy_bundle.json")
    loaded = load_policy_bundle(out)
    assert loaded.schema_hash == bundle.schema_hash
    loaded.verify_schema_hash(bundle.schema_hash)
    with pytest.raises(ValueError, match="Schema hash mismatch"):
        loaded.verify_schema_hash("deadbeef" * 8)


def test_cli_emit_policy_bundle_success_and_skips_on_tbox_error(
    simple_social_dir: Path, tmp_path: Path
) -> None:
    bundle_ok = tmp_path / "ok_bundle.json"
    rc_ok = cli_main([
        str(simple_social_dir),
        "--rbox-rules", str(simple_social_dir / "rbox_rules.yaml"),
        "--emit-policy-bundle", str(bundle_ok),
        "--quiet",
    ])
    assert rc_ok == 0
    assert bundle_ok.exists()
    loaded = load_policy_bundle(bundle_ok)
    assert loaded.types["person"]["kind"] == "entity"

    bad_tql = tmp_path / "bad.tql"
    bad_tql.write_text("define\n  entity broken sub missing_super;\n", encoding="utf-8")
    bundle_bad = tmp_path / "bad_bundle.json"
    rc_bad = cli_main([
        str(bad_tql),
        "--emit-policy-bundle", str(bundle_bad),
        "--quiet",
    ])
    assert rc_bad == 1
    assert not bundle_bad.exists()


def test_biomedical_clinical_policy_bundle_plays_max_cards_and_unique(tmp_path: Path) -> None:
    bio_dir = Path(__file__).resolve().parents[1] / "examples" / "biomedical_clinical"
    schema = load_schema([bio_dir])
    bundle = compile_policy_bundle(schema, rbox_path=bio_dir / "rbox_rules.yaml")

    assert bundle.effective_plays_max_cards["drug"]["primary_mechanism:agent"] == 1
    assert bundle.effective_owns["drug"]["cas_number"]["unique"] is True
    assert "notes" in bundle.attribute_projection["dropped_for_asp"]
    assert "population" in bundle.attribute_projection["categorical"]
    assert "curator_id" in bundle.attribute_projection["presence_only"]

    out = save_policy_bundle(bundle, tmp_path / "bio_bundle.json")
    loaded = load_policy_bundle(out)
    assert loaded.effective_plays_max_cards == bundle.effective_plays_max_cards


@pytest.mark.live
def test_live_biomedical_clinical_example_passes_tsv_layers_1_to_5(tmp_path: Path) -> None:
    bio_dir = Path(__file__).resolve().parents[1] / "examples" / "biomedical_clinical"
    bundle_out = tmp_path / "bio_bundle.json"
    argv = [
        str(bio_dir),
        "--rbox-rules", str(bio_dir / "rbox_rules.yaml"),
        "--emit-policy-bundle", str(bundle_out),
        "--live",
        "--typedb-version", "3.14.1",
        "--port", os.environ.get("TYPEDB_LIVE_PORT", "1799"),
        "--quiet",
    ]
    if os.environ.get("TYPEDB_LIVE_EXTERNAL", "").strip().lower() in {"1", "true", "yes"}:
        argv.append("--no-docker")
    rc = cli_main(argv)
    assert rc == 0
    assert bundle_out.exists()


def test_finding2_inherited_cardinality_intersection_never_weakens_parent(tmp_path: Path) -> None:
    tql = tmp_path / "f2.tql"
    tql.write_text(
        """define
  attribute id, value string;
  attribute tag, value string;
  attribute opt, value string;
  entity base_e, owns id @key, owns tag @card(1..1), owns opt @card(0..), plays link:end @card(0..1);
  entity wide_e sub base_e, owns tag @card(0..), plays link:end @card(0..5);
  entity narrow_e sub base_e, owns opt @card(1..1);
  relation link, relates end @card(1..1), relates peer @card(0..);
  relation wide_link sub link, relates wide_end as end @card(0..);
  relation narrow_link sub link, relates narrow_peer as peer @card(1..1);
""",
        encoding="utf-8",
    )
    schema = load_schema([tql])
    bundle = compile_policy_bundle(schema)

    assert schema.effective_owns_map("wide_e")["tag"]["card"] == "1..1"
    assert bundle.effective_owns["wide_e"]["tag"]["min_card"] == 1
    assert bundle.effective_owns["wide_e"]["tag"]["max_card"] == 1
    assert bundle.effective_owns["narrow_e"]["opt"]["min_card"] == 1
    assert bundle.effective_owns["narrow_e"]["opt"]["max_card"] == 1
    assert bundle.effective_owns["base_e"]["opt"]["min_card"] == 0
    assert bundle.effective_owns["base_e"]["opt"]["max_card"] is None
    assert bundle.effective_roles["wide_link"]["wide_end"]["min_card"] == 1
    assert bundle.effective_roles["wide_link"]["wide_end"]["max_card"] == 1
    assert bundle.effective_roles["narrow_link"]["narrow_peer"]["min_card"] == 1
    assert bundle.effective_roles["narrow_link"]["narrow_peer"]["max_card"] == 1
    assert bundle.effective_plays_max_cards["wide_e"]["link:end"] == 1


def test_finding3_plays_min_cards_exported_and_intersected(tmp_path: Path) -> None:
    from typedb_schema_validator.policy_bundle import PolicyBundle as TsvPolicyBundle

    tql = tmp_path / "f3.tql"
    tql.write_text(
        """define
  attribute id, value string;
  entity holder, owns id @key, plays link:slot @card(1..2);
  entity wide_holder sub holder, plays link:slot @card(0..5);
  entity strict_holder sub holder, plays link:slot @card(2..2);
  entity opt_holder, owns id @key, plays link:slot @card(0..2);
  relation link, relates slot @card(1..1);
""",
        encoding="utf-8",
    )
    schema = load_schema([tql])
    bundle = compile_policy_bundle(schema)
    assert bundle.effective_plays_min_cards == {
        "holder": {"link:slot": 1},
        "wide_holder": {"link:slot": 1},
        "strict_holder": {"link:slot": 2},
    }
    rt = TsvPolicyBundle.from_dict(bundle.to_dict())
    assert rt.effective_plays_min_cards == bundle.effective_plays_min_cards


def test_deviation1_relates_redeclares_inherited_role_is_error(tmp_path: Path) -> None:
    from typedb_schema_validator.layer1_syntax import run_layer1_syntax

    tql = tmp_path / "dev1_svl7.tql"
    tql.write_text(
        """define
  attribute id, value string;
  entity item, owns id @key, plays parent_link:end, plays spec_link:spec_end;
  relation parent_link, relates end @card(0..);
  relation bad_child sub parent_link, relates end @card(1..1);
  relation spec_link sub parent_link, relates spec_end as end @card(1..1);
""",
        encoding="utf-8",
    )
    schema = load_schema([tql])
    res = run_layer1_syntax(schema)
    errs = [f for f in res.findings if f.severity == "ERROR"]
    assert any(
        f.check == "parser_relates_redeclares_inherited_role" and f.target == "bad_child.relates.end"
        for f in errs
    ), f"Expected parser_relates_redeclares_inherited_role for bad_child.relates.end, got: {errs}"
    assert not any("spec_link" in f.target for f in errs), f"Unexpected error on spec_link: {errs}"


def test_finding4_valid_subtype_narrowing_owns_relates_plays(tmp_path: Path) -> None:
    from typedb_schema_validator.layer1_syntax import run_layer1_syntax
    from typedb_schema_validator.layer3a_asp import run_layer3a_asp
    from typedb_schema_validator.layer3b_smt import run_layer3b_smt
    from typedb_schema_validator.layer4_dfa_graph import run_layer4_dfa_graph

    tql = tmp_path / "f4_narrow.tql"
    tql.write_text(
        """define
  attribute id, value string;
  attribute tag, value string;
  entity parent_e,
    owns id @key,
    owns tag @card(0..),
    plays parent_link:end @card(0..);
  entity child_e sub parent_e,
    owns tag @card(1..1),
    plays parent_link:end @card(1..1);
  entity helper_e,
    owns id @key,
    plays parent_link:end @card(0..),
    plays spec_link:spec_end @card(1..1);
  relation parent_link,
    relates end @card(0..);
  relation spec_link sub parent_link,
    relates spec_end as end @card(1..1);
""",
        encoding="utf-8",
    )
    schema = load_schema([tql])
    for layer_fn in (run_layer1_syntax, run_layer3a_asp, run_layer3b_smt, run_layer4_dfa_graph):
        res = layer_fn(schema)
        errs = [f for f in res.findings if f.severity == "ERROR"]
        assert errs == [], f"{layer_fn.__name__} emitted unexpected errors: {errs}"

    bundle = compile_policy_bundle(schema)
    # owns: parent stays 0.., child narrowed to 1..1
    assert bundle.effective_owns["parent_e"]["tag"]["min_card"] == 0
    assert bundle.effective_owns["parent_e"]["tag"]["max_card"] is None
    assert bundle.effective_owns["child_e"]["tag"]["min_card"] == 1
    assert bundle.effective_owns["child_e"]["tag"]["max_card"] == 1
    # relates (`as` override): parent stays 0.., spec_link:spec_end narrowed to 1..1
    assert bundle.effective_roles["parent_link"]["end"]["min_card"] == 0
    assert bundle.effective_roles["parent_link"]["end"]["max_card"] is None
    assert bundle.effective_roles["spec_link"]["spec_end"]["min_card"] == 1
    assert bundle.effective_roles["spec_link"]["spec_end"]["max_card"] == 1
    # plays (min & max): parent has no bound, child narrowed to 1..1 (and helper on spec_link:spec_end)
    assert "parent_e" not in bundle.effective_plays_max_cards
    assert "parent_e" not in bundle.effective_plays_min_cards
    assert bundle.effective_plays_max_cards["child_e"]["parent_link:end"] == 1
    assert bundle.effective_plays_min_cards["child_e"]["parent_link:end"] == 1
    assert bundle.effective_plays_max_cards["helper_e"]["spec_link:spec_end"] == 1
    assert bundle.effective_plays_min_cards["helper_e"]["spec_link:spec_end"] == 1


def test_deviation2_unannotated_owns_defaults_unordered_0_1_and_ordered_0_inf(tmp_path: Path) -> None:
    tql = tmp_path / "dev2_owns_defaults.tql"
    tql.write_text(
        """define
  attribute id, value string;
  attribute title, value string;
  attribute tag, value string;
  entity item, owns id @key, owns title, owns tag[];
  entity sub_item sub item;
""",
        encoding="utf-8",
    )
    schema = load_schema([tql])
    bundle = compile_policy_bundle(schema)

    for tname in ("item", "sub_item"):
        eff_map = schema.effective_owns_map(tname)
        assert eff_map["title"]["card"] == "0..1", f"{tname}.title card={eff_map['title']['card']}"
        assert eff_map["tag"]["card"] == "0..", f"{tname}.tag card={eff_map['tag']['card']}"
        assert eff_map["tag"]["is_list"] is True

        b_owns = bundle.effective_owns[tname]
        assert b_owns["title"]["card"] == "0..1"
        assert b_owns["title"]["min_card"] == 0
        assert b_owns["title"]["max_card"] == 1
        assert b_owns["tag"]["card"] == "0.."
        assert b_owns["tag"]["min_card"] == 0
        assert b_owns["tag"]["max_card"] is None
        assert b_owns["tag"]["is_list"] is True


def test_abweichung3_sibling_as_role_groups_exported_in_bundle(tmp_path: Path) -> None:
    from typedb_schema_validator.policy_bundle import PolicyBundle as TsvPolicyBundle

    tql = tmp_path / "abw3_sibling_as.tql"
    tql.write_text(
        """define
  attribute id, value string;
  entity node, owns id @key, plays k:a, plays k:b;
  relation p, relates end @card(1..1);
  relation k sub p, relates a as end, relates b as end;
""",
        encoding="utf-8",
    )
    schema = load_schema([tql])
    bundle = compile_policy_bundle(schema)

    assert "k" in bundle.role_ancestor_groups
    groups = bundle.role_ancestor_groups["k"]
    assert groups == [
        {
            "ancestor_rel": "p",
            "ancestor_role": "end",
            "min_card": 1,
            "max_card": 1,
            "roles": ["a", "b"],
        }
    ]
    rt = TsvPolicyBundle.from_dict(bundle.to_dict())
    assert rt.role_ancestor_groups == bundle.role_ancestor_groups


def test_abweichung6_partial_property_relation_map_emits_warning(tmp_path: Path) -> None:
    tql = tmp_path / "abw6.tql"
    tql.write_text(
        """define
  attribute id, value string;
  entity node, owns id @key, plays rel_a:s, plays rel_a:o, plays rel_b:s, plays rel_b:o;
  relation rel_a, relates s @card(1..1), relates o @card(1..1);
  relation rel_b, relates s @card(1..1), relates o @card(1..1);
""",
        encoding="utf-8",
    )
    schema = load_schema([tql])
    bundle = compile_policy_bundle(
        schema,
        owl_import_guards={
            "inverse_pairs": [["part_of", "has_part"], ["causes", "caused_by"]],
            "transitive_properties": ["part_of", "precedes"],
            "property_relation_map": {
                "part_of": {"relation": "rel_a", "from_role": "s", "to_role": "o"},
                "has_part": {"relation": "rel_b", "from_role": "s", "to_role": "o"},
            },
        },
    )
    joined_warn = "\n".join(bundle.bundle_warnings)
    joined_unres = "\n".join(bundle.owl_import_guards_unresolved)
    assert "causes" in joined_warn and "caused_by" in joined_warn, f"missing partial inverse warning: {bundle.bundle_warnings}"
    assert "causes" in joined_unres and "caused_by" in joined_unres, f"missing partial inverse unresolved: {bundle.owl_import_guards_unresolved}"
    assert "precedes" in joined_warn, f"missing partial transitive warning: {bundle.bundle_warnings}"
    assert "precedes" in joined_unres, f"missing partial transitive unresolved: {bundle.owl_import_guards_unresolved}"
