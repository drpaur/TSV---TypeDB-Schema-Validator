"""Tests for Layer 5 live verification (offline unit tests + optional live Docker integration)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from conftest import build_schema_from_text
from typedb_schema_validator.layer5_live import (
    _effective_mandatory_plays,
    _effective_plays_max_card,
    _select_relation_role_players,
    build_entity_insert_query,
    build_entity_with_mandatory_plays_query,
    build_native_typedb_args,
    build_relation_insert_query,
    evaluate_negative_probe,
    resolve_native_typedb_server_cmd,
    run_layer5_live,
    strip_query_echo,
    validate_port,
    validate_typedb_version,
)
from typedb_schema_validator.loader import load_schema


def _live_manage_docker() -> bool:
    return os.environ.get("TYPEDB_LIVE_EXTERNAL", "").strip().lower() not in {"1", "true", "yes"}


def _live_port() -> int:
    return int(os.environ.get("TYPEDB_LIVE_PORT", "1799"))


def test_port_guard_forbids_reserved_ports() -> None:
    for bad_port in (1728, 1729, 1730, 1731, 1732, 80, 70000):
        with pytest.raises(ValueError, match="Refusing TypeDB port"):
            validate_port(bad_port)
    validate_port(1799)


def test_typedb_version_requires_3x() -> None:
    assert validate_typedb_version("3.14.1") == "3.14.1"
    with pytest.raises(ValueError, match="TypeDB 3.x"):
        validate_typedb_version("2.28.0")


def test_strip_query_echo_and_evaluate_negative_probe() -> None:
    query = 'insert\n  $x isa person, has handle "BAD";'
    raw_err = (
        '[CNT6] TypeQL Error: Constraint violation on @regex.\n'
        'Near 2:3\n'
        '-----\n'
        '  $x isa person, has handle "BAD";\n'
        '-----\n'
        "Caused: [DVL7] Attribute 'handle' failed regex check."
    )
    cleaned = strip_query_echo(raw_err, query)
    assert "Near 2:3" not in cleaned
    assert "[CNT6]" in cleaned
    assert "[DVL7]" in cleaned

    ok, finding, row = evaluate_negative_probe(
        "bad_handle",
        ("OK", "OK"),
        ("EXCEPTION", raw_err),
        r"(?is)\[CNT6\].*'handle'",
        query=query,
        expected_code="[CNT6]",
    )
    assert ok is True
    assert finding is None
    assert row["has_query_echo"] == "Yes"

    # Rejecting for the wrong reason must be caught
    ok_wrong, finding_wrong, _ = evaluate_negative_probe(
        "wrong_reason",
        ("OK", "OK"),
        ("EXCEPTION", "[INF2] Type label 'bogus' not found."),
        r"(?is)\[CNT6\].*'handle'",
        query=query,
        expected_code="[CNT6]",
    )
    assert ok_wrong is False
    assert finding_wrong is not None
    assert finding_wrong.check == "live_negative_probe_rejected_wrong_reason"


def test_generic_query_builders(simple_social_dir: Path) -> None:
    schema = load_schema([simple_social_dir])
    eq, kinfo = build_entity_insert_query(schema, "person", 1)
    assert "isa person" in eq
    assert "has user_id" in eq
    assert "has created_at 2026-01-01T00:00:01" in eq
    assert kinfo["key_attr"] == "user_id"

    reg = {
        "person": [kinfo],
        "community_group": [build_entity_insert_query(schema, "community_group", 2)[1]],
    }
    built = build_relation_insert_query(schema, "membership", 10, reg)
    assert built is not None
    rq, _ = built
    assert "(member: $p1, group: $p2) isa membership" in rq


def test_mandatory_plays_co_instantiation_abstract_attr_and_shared_role_card() -> None:
    schema = build_schema_from_text(
        """
define
  attribute base_id @abstract, value string;
  attribute user_id sub base_id;
  entity holder, owns user_id @key, plays owns_link:holder_role;
  entity dependent, owns base_id @key, owns user_id, plays owns_link:dep_role @card(1);
  relation owns_link, relates holder_role @card(1), relates dep_role @card(1);

  entity person, owns user_id @key, plays parentship:parent, plays parentship:child;
  relation family @abstract, relates relative @card(2);
  relation parentship sub family, relates parent as relative, relates child as relative;
"""
    )
    # 1. Abstract base_id resolves to concrete user_id
    eq, kinfo = build_entity_insert_query(schema, "dependent", 1)
    assert "has user_id" in eq
    assert "has base_id" not in eq
    assert kinfo["key_attr"] == "user_id"

    # 2. Atomic co-instantiation for dependent playing owns_link:dep_role @card(1)
    assert _effective_mandatory_plays(schema, "dependent") == [("owns_link", "dep_role", 1)]
    _, hinfo = build_entity_insert_query(schema, "holder", 2)
    co_built = build_entity_with_mandatory_plays_query(schema, "dependent", 3, {"holder": [hinfo]})
    assert co_built is not None
    co_q, _ = co_built
    assert "isa dependent" in co_q
    assert "isa owns_link" in co_q
    assert "holder_role:" in co_q
    assert "dep_role: $e3" in co_q

    # 3. Shared ancestor @card(2) distributes 1+1 across parent + child (not 2+2=4)
    _, pinfo = build_entity_insert_query(schema, "person", 4)
    p_built = build_relation_insert_query(schema, "parentship", 5, {"person": [pinfo]})
    assert p_built is not None
    pq, _ = p_built
    assert pq.count("parent:") == 1
    assert pq.count("child:") == 1


@pytest.mark.live
def test_live_docker_simple_social_and_bfo(simple_social_dir: Path, bfo_biomedical_dir: Path) -> None:
    manage_docker = _live_manage_docker()
    port = _live_port()
    social = load_schema([simple_social_dir])
    res_social = run_layer5_live(
        social,
        typedb_version="3.14.1",
        port=port,
        manage_docker=manage_docker,
        probes_path=simple_social_dir / "negative_probes.yaml",
    )
    assert res_social.error_count == 0, f"Unexpected live errors: {res_social.findings}"
    assert res_social.stats["live_concrete_entities_instantiated"] == "3/3"
    assert res_social.stats["live_concrete_relations_instantiated"] == "4/4"
    assert res_social.stats["live_regex_positives_passed"] == "2/2"
    assert res_social.stats["live_regex_negatives_rejected"] == "2/2"
    assert res_social.stats["live_custom_negative_probes_rejected"] == "3/3"

    bio = load_schema([bfo_biomedical_dir / "schema.tql"])
    res_bio = run_layer5_live(
        bio,
        typedb_version="3.14.1",
        port=port,
        manage_docker=manage_docker,
    )
    assert res_bio.error_count == 0, f"Unexpected live errors: {res_bio.findings}"
    assert res_bio.stats["live_concrete_entities_instantiated"] == "5/5"
    assert res_bio.stats["live_concrete_relations_instantiated"] == "4/4"
    assert res_bio.stats["live_regex_positives_passed"] == "1/1"
    assert res_bio.stats["live_regex_negatives_rejected"] == "1/1"


def test_effective_plays_max_card_and_select_relation_players() -> None:
    schema = build_schema_from_text(
        """
define
  attribute uid, value string;
  entity base_ent @abstract, owns uid @key, plays attach:target @card(0..1);
  entity leaf_ent sub base_ent;
  entity tag_node, owns uid @key, plays attach:label;
  relation attach, relates target @card(1..1), relates label @card(1..1);
  relation sub_attach sub attach, relates sub_target as target;
"""
    )
    assert _effective_plays_max_card(schema, "leaf_ent", "attach", "target") == 1
    assert _effective_plays_max_card(schema, "leaf_ent", "sub_attach", "sub_target") == 1
    assert _effective_plays_max_card(schema, "tag_node", "attach", "label") is None

    _, leaf_info = build_entity_insert_query(schema, "leaf_ent", 1)
    _, tag_info = build_entity_insert_query(schema, "tag_node", 2)
    reg = {"leaf_ent": [leaf_info], "tag_node": [tag_info]}
    chosen = _select_relation_role_players(schema, "attach", reg)
    assert chosen == [("target", leaf_info), ("label", tag_info)]


@pytest.mark.live
def test_live_docker_new_owns_relation_with_plays_card_0_1() -> None:
    schema = build_schema_from_text(
        """
define
  attribute uid, value string;
  attribute note, value string;
  attribute tag, value string;
  entity base_node @abstract, owns uid @key, plays attach:target @card(0..1);
  entity leaf_node sub base_node;
  entity marker, owns uid @key, plays attach:label;
  relation attach, relates target @card(1..1), relates label @card(1..1), owns note @card(0..1), owns tag @card(0..1);
"""
    )
    res = run_layer5_live(
        schema,
        typedb_version="3.14.1",
        port=_live_port(),
        manage_docker=_live_manage_docker(),
        new_owns_pairs=[("attach", "note"), ("attach", "tag")],
    )
    assert res.error_count == 0, f"Unexpected live errors: {res.findings}"
    assert res.stats["live_new_owns_tested"] == "2/2"
    assert res.stats["live_new_owns_with_value_passed"] == "2/2"
    assert res.stats["live_new_owns_without_value_passed"] == "2/2"


def test_native_typedb_server_cmd_and_low_ram_args(tmp_path: Path) -> None:
    dist_dir = tmp_path / "typedb_dist"
    server_dir = dist_dir / "server"
    server_dir.mkdir(parents=True)
    server_exe = server_dir / "typedb_server_bin.exe"
    server_exe.write_bytes(b"")
    wrapper_bat = dist_dir / "typedb.bat"
    wrapper_bat.write_text("@echo off\n", encoding="utf-8")

    # Direct executable, distribution directory, and wrapper preferring sibling binary
    assert resolve_native_typedb_server_cmd(server_exe) == [str(server_exe)]
    assert resolve_native_typedb_server_cmd(dist_dir) == [str(server_exe)]
    assert resolve_native_typedb_server_cmd(wrapper_bat) == [str(server_exe)]

    # Standalone wrapper without sibling server binary falls back to [<wrapper>, "server"]
    solo_dir = tmp_path / "solo"
    solo_dir.mkdir()
    solo_wrapper = solo_dir / "typedb"
    solo_wrapper.write_text("#!/bin/sh\n", encoding="utf-8")
    assert resolve_native_typedb_server_cmd(solo_wrapper) == [str(solo_wrapper), "server"]

    with pytest.raises(FileNotFoundError):
        resolve_native_typedb_server_cmd(tmp_path / "does_not_exist")

    data_dir = tmp_path / "data"
    log_dir = tmp_path / "logs"
    args = build_native_typedb_args(dist_dir, host="127.0.0.1", port=1799, data_dir=data_dir, log_dir=log_dir)
    assert args[0] == str(server_exe)
    assert "--server.listen-address=127.0.0.1:1799" in args
    assert "--server.http.enabled=false" in args
    assert "--server.admin.enabled=false" in args
    assert "--diagnostics.monitoring.enabled=false" in args
    assert "--diagnostics.reporting.metrics=false" in args
    assert "--diagnostics.reporting.errors=false" in args
    assert f"--storage.data-directory={data_dir}" in args
    assert f"--logging.directory={log_dir}" in args
    assert "--storage.rocksdb.cache-size=64mb" in args
    assert "--storage.rocksdb.write-buffers-limit=32mb" in args

    with pytest.raises(ValueError, match="Refusing TypeDB port"):
        build_native_typedb_args(dist_dir, port=1729, data_dir=data_dir, log_dir=log_dir)
