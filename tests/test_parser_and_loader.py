"""Tests for TypeQL 3 parser and generic local/git schema loader."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from typedb_schema_validator.loader import load_schema


def test_load_simple_social_directory(simple_social_dir: Path) -> None:
    schema = load_schema([simple_social_dir])
    assert len(schema.files) == 2
    assert schema.files[0].path.endswith("01_attributes.tql")
    assert schema.files[1].path.endswith("02_schema.tql")
    # legacy_tag was undefined in 02_schema.tql
    assert "legacy_tag" not in schema.types
    assert "legacy_tag" in schema.removed_types
    assert "person" in schema.types
    assert "admin_membership" in schema.types
    eff = schema.effective_roles("admin_membership")
    assert list(eff.keys()) == ["admin", "group"]
    assert eff["admin"] == ("admin_membership", "member")
    assert schema.parser_issues == []


def test_parser_kebab_case_single_quotes_redefine_undefine_and_fun(tmp_path: Path) -> None:
    f1 = tmp_path / "01.tql"
    f1.write_text(
        """
define
  attribute item-code, value string, @regex('[A-Z]{2}-[0-9]{2}');
  attribute temp-flag, value boolean;
  entity base-item @abstract,
    owns item-code @key;
  entity sub-item sub base-item,
    owns temp-flag;
  fun count_items() -> integer:
    match $x isa base-item;
    return count($x);
""",
        encoding="utf-8",
    )
    f2 = tmp_path / "02.tql"
    f2.write_text(
        """
redefine
  attribute item-code @regex("[A-Z]{2}-[0-9]{3}");
undefine
  owns temp-flag from sub-item;
  attribute temp-flag;
""",
        encoding="utf-8",
    )
    schema = load_schema([f1, f2])
    assert schema.parser_issues == []
    assert schema.types["item-code"]["regex"] == "[A-Z]{2}-[0-9]{3}"
    assert "temp-flag" not in schema.types
    assert "count_items" in schema.funs


def test_load_owns_level_values_and_list_syntax(tmp_path: Path) -> None:
    f = tmp_path / "schema.tql"
    f.write_text(
        """
define
  attribute tag, value string;
  attribute kind-tag sub tag;
  entity widget,
    owns tag[],
    owns kind-tag @values("alpha", "beta") @card(1..1);
""",
        encoding="utf-8",
    )
    schema = load_schema([f])
    assert schema.parser_issues == []
    owns_map = schema.effective_owns_map("widget")
    assert owns_map["tag"]["is_list"] is True
    assert owns_map["kind-tag"]["values"] == ["alpha", "beta"]


def test_load_from_git_repo_readonly(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "schemas").mkdir(parents=True)
    (repo / "schemas" / "02_rels.tql").write_text(
        "define\n  relation link, relates a @card(1..1), relates b @card(1..1);\n  person plays link:a;\n  person plays link:b;\n",
        encoding="utf-8",
    )
    (repo / "schemas" / "01_ents.tql").write_text(
        "define\n  attribute name, value string;\n  entity person, owns name @key;\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    # Modify working tree to verify git loader ignores uncommitted edits
    (repo / "schemas" / "01_ents.tql").write_text("BROKEN WORKING TREE", encoding="utf-8")

    schema = load_schema(git_repo=repo, commit="HEAD", git_path="schemas")
    assert schema.git_commit is not None
    assert len(schema.files) == 2
    assert schema.files[0].path == "schemas/01_ents.tql"
    assert "person" in schema.types
    assert "link" in schema.types


def test_loader_missing_path_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        load_schema([tmp_path / "nonexistent.tql"])


def test_parser_extends_unannotated_plays_with_card_in_define(tmp_path: Path) -> None:
    f = tmp_path / "plays_ext.tql"
    f.write_text(
        """
define
  attribute id, value string;
  entity item, owns id @key, plays link:part;
  entity holder, owns id @key, plays link:whole;
  relation link, relates part @card(1), relates whole @card(1);
  item plays link:part @card(1);
""",
        encoding="utf-8",
    )
    schema = load_schema([f])
    assert schema.parser_issues == []
    assert ("item", "link", "part", "1") in schema.plays_cards
