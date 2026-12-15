"""Tests for Layer 4 DFA regex analysis, sample generation, and networkx topology checks."""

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
    assert res.stats["inheritance_cycles"] == 0
    assert res.stats["dfa_convertible_regexes"] == 2


def test_layer4_detects_graph_and_enum_and_regex_defects() -> None:
    schema = build_schema_from_text(
        """
define
  attribute bad_enum, value string, @values("Open", "open", "Open", "");
  attribute empty_rx, value string, @regex("a*");
  attribute overlap_rx, value string, @regex("(foo|foo.*)");
  attribute unused_attr, value string;
  entity cyc_a sub cyc_b;
  entity cyc_b sub cyc_a;
  entity abs_only @abstract;
  entity holder, owns bad_enum, owns empty_rx, owns overlap_rx;
"""
    )
    res = run_layer4_dfa_graph(schema)
    checks = {f.check for f in res.findings}
    assert "inheritance_cycle" in checks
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
