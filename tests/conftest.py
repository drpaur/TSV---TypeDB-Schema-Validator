"""Shared pytest fixtures for typedb-schema-validator."""

from __future__ import annotations

from pathlib import Path

import pytest

from typedb_schema_validator.models import SchemaFile, TypeSchema
from typedb_schema_validator.parser import parse_schema_files
from typedb_schema_validator.loader import load_schema

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "examples"


@pytest.fixture
def simple_social_dir() -> Path:
    return EXAMPLES_DIR / "simple_social"


@pytest.fixture
def bfo_biomedical_dir() -> Path:
    return EXAMPLES_DIR / "bfo_biomedical"


def build_schema_from_text(tql_text: str, filename: str = "inline.tql") -> TypeSchema:
    """Helper to parse an inline TypeQL 3 string into a TypeSchema for tests."""
    sf = SchemaFile(path=filename, content=tql_text)
    sim = parse_schema_files([sf])

    types_dict = {}
    owns_list = []
    plays_list = []
    plays_cards_list = []
    relates_dict = {}
    role_cards_list = []
    relates_locs = {}
    plays_locs = {}

    for name, t in sorted(sim.types.items()):
        rx = t.regex
        if rx and len(rx) >= 2 and rx[0] == rx[-1] and rx[0] in ('"', "'"):
            rx = rx[1:-1]
        types_dict[name] = {
            "kind": t.kind,
            "sub": t.supertype,
            "abstract": bool(t.abstract),
            "independent": bool(t.independent),
            "value_type": t.value_type,
            "regex": rx,
            "values": list(t.values) if t.values is not None else None,
            "range_val": t.range_val,
            "defined_in": t.defined_in,
            "last_changed_in": t.last_changed_in,
        }
        for attr, info in sorted(t.owns.items()):
            entry = {
                "card": info.get("card"),
                "unique": bool(info.get("unique")),
                "key": bool(info.get("key")),
            }
            if info.get("loc"):
                entry["loc"] = info["loc"]
            if "values" in info:
                entry["values"] = list(info["values"])
            if "regex" in info:
                entry["regex"] = info["regex"]
            owns_list.append((name, attr, entry))
        for (rel, role), info in sorted(t.plays.items()):
            plays_list.append((name, rel, role))
            plays_cards_list.append((name, rel, role, info.get("card")))
            if info.get("loc"):
                plays_locs[(name, rel, role)] = str(info["loc"])
        if t.relates:
            rel_map = {}
            for role, info in t.relates.items():
                rel_map[role] = info.get("as")
                if info.get("card") is not None:
                    role_cards_list.append((name, role, str(info["card"])))
                if info.get("loc"):
                    relates_locs[(name, role)] = str(info["loc"])
            relates_dict[name] = rel_map

    return TypeSchema(
        source=filename,
        files=[sf],
        types=types_dict,
        owns=owns_list,
        plays=plays_list,
        plays_cards=plays_cards_list,
        relates=relates_dict,
        role_cards=role_cards_list,
        funs=dict(sim.funs),
        parser_issues=list(sim.issues),
        parser_overwrites=list(sim.overwrites),
        removed_types={k: list(v) for k, v in sim.removed_types.items()},
        relates_locs=relates_locs,
        plays_locs=plays_locs,
    )
