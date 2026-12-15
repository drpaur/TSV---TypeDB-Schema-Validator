"""Tests for Layer 1 syntax, parser cross-check, and optional typeql-check integration."""

from __future__ import annotations

import sys
from pathlib import Path

from conftest import build_schema_from_text
from typedb_schema_validator.layer1_syntax import run_layer1_syntax
from typedb_schema_validator.loader import load_schema


def test_layer1_passes_clean_schema(simple_social_dir: Path) -> None:
    schema = load_schema([simple_social_dir])
    res = run_layer1_syntax(schema)
    assert res.error_count == 0
    assert res.stats["tql_files_scanned"] == 2
    assert res.stats["removed_via_undefine_count"] == 1


def test_layer1_flags_kind_mismatch_and_function_modes() -> None:
    schema = build_schema_from_text(
        """
define
  attribute name, value string;
  entity foo, owns name @key;
  relation foo, relates bar;
  fun helper() -> integer:
    match $x isa foo;
    return count($x);
"""
    )
    res_default = run_layer1_syntax(schema)
    checks = {f.check for f in res_default.findings}
    assert "redeclared_with_different_kind" in checks
    assert "parser_duplicate_conflict_kind" in checks
    assert any(f.check == "schema_function_or_rule_active" and f.severity == "INFO" for f in res_default.findings)

    res_strict_fn = run_layer1_syntax(schema, disallow_functions=True)
    assert any(
        f.check == "schema_function_or_rule_active" and f.severity == "WARNING"
        for f in res_strict_fn.findings
    )


def test_layer1_with_mocked_typeql_check_binary(tmp_path: Path) -> None:
    # Create a tiny cross-platform Python wrapper script or batch file on Windows
    wrapper = tmp_path / ("mock_typeql_check.bat" if sys.platform == "win32" else "mock_typeql_check.sh")
    if sys.platform == "win32":
        wrapper.write_text(
            f'@echo off\n"{sys.executable}" -c "import sys; data=sys.stdin.read(); sys.stderr.write(\'syntax error\') if \'BAD_SYNTAX\' in data else None; sys.exit(1 if \'BAD_SYNTAX\' in data else 0)"\n',
            encoding="utf-8",
        )
    else:
        wrapper.write_text(
            f'#!/bin/sh\n"{sys.executable}" -c "import sys; data=sys.stdin.read(); sys.stderr.write(\'syntax error\') if \'BAD_SYNTAX\' in data else None; sys.exit(1 if \'BAD_SYNTAX\' in data else 0)"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)

    good = build_schema_from_text("define\n  attribute name, value string;\n  entity item, owns name @key;\n")
    res_ok = run_layer1_syntax(good, typeql_check_bin=wrapper)
    assert res_ok.error_count == 0
    assert res_ok.stats["tql_blocks_passed"] == 1
    assert res_ok.stats["tql_blocks_failed"] == 0

    bad = build_schema_from_text("define\n  # BAD_SYNTAX marker\n  attribute name, value string;\n")
    res_bad = run_layer1_syntax(bad, typeql_check_bin=wrapper)
    assert res_bad.error_count == 1
    assert res_bad.findings[0].check == "typeql_check_syntax_error"
