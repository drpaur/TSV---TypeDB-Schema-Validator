"""Tests for Layer 4 DFA regex analysis, sample generation, and schema topology checks."""

from __future__ import annotations

import re
from pathlib import Path

from conftest import build_schema_from_text
from typedb_schema_validator.layer4_dfa_graph import generate_regex_samples, run_layer4_dfa_graph
from typedb_schema_validator.loader import load_schema


def test_layer4_clean_schema(simple_social_dir: Path) -> None:
    schema = load_schema([simple_social_dir])
    res = run_layer4_dfa_graph(schema)
    assert res.error_count == 0
    assert res.warning_count == 0
    assert res.stats["dfa_convertible_regexes"] == 2


def test_layer4_detects_graph_and_enum_and_regex_defects() -> None:
    schema = build_schema_from_text(
        """
define
  attribute bad_enum, value string, @values("Open", "open", "Open", "");
  attribute empty_rx, value string, @regex("a*");
  attribute overlap_rx, value string, @regex("(foo|foo.*)");
  attribute unused_attr, value string;
  entity abs_only @abstract;
  entity holder, owns bad_enum, owns empty_rx, owns overlap_rx;
"""
    )
    res = run_layer4_dfa_graph(schema)
    checks = {f.check for f in res.findings}
    assert "abstract_without_concrete" in checks
    assert "unused_attribute" in checks
    assert "duplicate_enum_value" in checks
    assert "empty_enum_value" in checks
    assert "case_collision_enum" in checks
    assert "regex_matches_empty" in checks
    assert "overlapping_regex_branches" in checks


def test_dfa_sample_generation_handles_anchors_and_anything_else() -> None:
    for pat in (
        r"@[a-z0-9_]{3,16}",
        r"^[A-Z]{2}-\d{3}$",
        r"foo-.+",
        r"[a-z0-9._+-]+@[a-z0-9.-]+\.[a-z]{2,6}",
    ):
        valid_list, invalid_str, _note = generate_regex_samples(pat, count_valid=3)
        assert len(valid_list) >= 1, f"No valid sample for {pat}"
        for v in valid_list:
            assert re.fullmatch(pat, v), f"Generated sample {v!r} does not match {pat!r}"
        assert invalid_str is not None
        assert not re.fullmatch(pat, invalid_str), f"Invalid sample {invalid_str!r} unexpectedly matches {pat!r}"

    # Universal / single-line-universal patterns have no printable invalid sample
    valid_all, invalid_all, note = generate_regex_samples(r".*", count_valid=1)
    assert valid_all
    assert invalid_all is None
    assert note is not None

    valid_univ, invalid_univ, note_univ = generate_regex_samples(r"[\s\S]*", count_valid=1)
    assert valid_univ
    assert invalid_univ is None
    assert note_univ and "all strings" in note_univ

    # Long multi-branch pattern + 300 distinct samples (A* tie-breaker regression)
    long_pat = r"^PREFIX:[0-9]{8}:(alpha|beta):[a-f0-9]{32}$"
    long_samples, long_bad, _ = generate_regex_samples(long_pat, count_valid=300, max_search=12000)
    assert len(long_samples) == 300
    assert len(set(long_samples)) == 300
    assert all(re.fullmatch(long_pat, s) for s in long_samples)
    assert long_bad is not None and not re.fullmatch(long_pat, long_bad)


def test_layer4_values_and_regex_compatibility() -> None:
    # 1. Compatible @values + @regex -> 0 errors, 0 warnings (only INFO)
    ok_schema = build_schema_from_text(
        """
define
  attribute code, value string, @values("AB-01", "CD-02"), @regex("^[A-Z]{2}-[0-9]{2}$");
  entity item, owns code;
"""
    )
    res_ok = run_layer4_dfa_graph(ok_schema)
    assert res_ok.error_count == 0
    assert res_ok.warning_count == 0
    assert res_ok.stats["value_domain_checks"] >= 1
    assert res_ok.stats["unsat_value_domains"] == 0

    # 2. Partial violation: 1 valid enum value + 1 dead enum value -> WARNING only
    partial_schema = build_schema_from_text(
        """
define
  attribute code, value string, @values("AB-01", "bad-val"), @regex("^[A-Z]{2}-[0-9]{2}$");
  entity item, owns code;
"""
    )
    res_part = run_layer4_dfa_graph(partial_schema)
    assert res_part.error_count == 0
    assert any(f.check == "enum_value_violates_regex" and f.severity == "WARNING" for f in res_part.findings)

    # 3. Same-attribute 0 matching values -> ERROR
    dead_same = build_schema_from_text(
        """
define
  attribute code, value string, @values("alpha", "beta"), @regex("^[0-9]{4}$");
  entity item, owns code;
"""
    )
    res_dead = run_layer4_dfa_graph(dead_same)
    assert any(
        f.check == "unsat_values_regex_intersection" and f.severity == "ERROR" and f.target == "code"
        for f in res_dead.findings
    )
    assert res_dead.stats["unsat_value_domains"] >= 1

    # 4. Inherited @regex on parent vs incompatible @values on child attribute -> ERROR
    inherited_schema = build_schema_from_text(
        """
define
  attribute parent_code, value string, @regex("^[A-Z]{2}-[0-9]{2}$");
  attribute child_code sub parent_code, @values("invalid1", "invalid2");
  entity item, owns child_code;
"""
    )
    res_inh = run_layer4_dfa_graph(inherited_schema)
    assert any(
        f.check == "unsat_values_regex_intersection" and f.severity == "ERROR" and f.target == "child_code"
        for f in res_inh.findings
    )

    # 5. owns-level @values incompatible with attribute @regex -> ERROR on "<owner> owns <attr>"
    owns_conflict = build_schema_from_text(
        """
define
  attribute code, value string, @regex("^[A-Z]{2}-[0-9]{2}$");
  entity item, owns code @values("nope", "also-bad");
"""
    )
    res_owns = run_layer4_dfa_graph(owns_conflict)
    assert any(
        f.check == "unsat_values_regex_intersection"
        and f.severity == "ERROR"
        and f.target == "item owns code"
        for f in res_owns.findings
    )


def test_layer4_stacked_regex_and_values_intersections() -> None:
    # 1. Disjoint stacked @regex DFA intersection + compatible refinement + 3 @values cases
    schema = build_schema_from_text(
        """
define
  attribute base_id, value string, @regex("^[A-Z]{2}-[0-9]{3}$");
  attribute disjoint_id sub base_id, @regex("^[0-9]{4}$");
  attribute valid_ab_id sub base_id, @regex("^AB-[0-9]{3}$");
  attribute status, value string, @values("open", "closed");
  entity bad_item, owns disjoint_id, owns status @values("pending");
  entity partial_item, owns status @values("open", "archived");
  entity good_item, owns valid_ab_id, owns status @values("open");
"""
    )
    res = run_layer4_dfa_graph(schema)

    assert any(
        f.check == "unsat_regex_intersection" and f.severity == "ERROR" and f.target == "disjoint_id"
        for f in res.findings
    )
    assert not any(f.target == "valid_ab_id" and f.severity == "ERROR" for f in res.findings)

    assert any(
        f.check == "unsat_values_intersection"
        and f.severity == "ERROR"
        and f.target == "bad_item owns status"
        for f in res.findings
    )
    assert any(
        f.check == "enum_value_excluded_by_ancestor"
        and f.severity == "WARNING"
        and f.target == "partial_item owns status"
        for f in res.findings
    )
    assert not any(f.target == "partial_item owns status" and f.severity == "ERROR" for f in res.findings)
    assert not any(f.target == "good_item owns status" for f in res.findings)
