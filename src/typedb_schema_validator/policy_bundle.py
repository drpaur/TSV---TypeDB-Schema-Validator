"""Compiled, schema_hash-pinned Policy Bundle for Layer 6 (decouples TBox from runtime ingestion)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import yaml

from typedb_schema_validator.layer2_owl import extract_owl_import_guards
from typedb_schema_validator.models import TypeSchema, parse_card

DEFAULT_SCHEMA_GAP_POLICY: dict[str, bool] = {
    "classify_unknown_enum_as_gap": True,
    "classify_missing_owns_as_gap": True,
    "classify_missing_plays_as_gap": True,
    "classify_card_upper_as_gap": True,
    "classify_unknown_type_as_gap": False,
    "classify_unknown_attr_as_gap": False,
}

_ASP_ATTR_VAL_RE = re.compile(r'b_attr\(\s*[^,]+,\s*[^,]+,\s*"([^"]+)"')
_ASP_HAS_ATTR_RE = re.compile(r'b_has_attr\(\s*[^,]+,\s*[^,]+,\s*"([^"]+)"')
_ASP_ATTR_COUNT_RE = re.compile(r'b_attr_count\(\s*[^,]+,\s*[^,]+,\s*"([^"]+)"')
_ASP_INTERNED_STR_RE = re.compile(r'\b(?:b_attr|b_has_attr|b_attr_count|b_inst|b_plays|type_anc)\s*\([^)]*"[^"]*"')

_KNOWN_RBOX_KEYS: frozenset[str] = frozenset(
    {
        "conditional_owns",
        "irreflexive_relations",
        "asymmetric_relations",
        "acyclic_relations",
        "mutually_exclusive_relations",
        "numeric_comparisons",
        "forbidden_values",
        "asp_rules",
        "owl_import_guards",
        "schema_gap_policy",
    }
)


def validate_asp_rules_no_string_literals(asp_text: str) -> None:
    """Reject user ``asp_rules`` that pass string literals to integer-interned predicates."""
    m = _ASP_INTERNED_STR_RE.search(asp_text or "")
    if m:
        raise ValueError(
            f"Invalid asp_rules: string literal used in integer-interned predicate ({m.group(0)!r}). "
            "Use declarative rules (conditional_owns, forbidden_values, mutually_exclusive_relations, etc.) instead."
        )


def compute_schema_hash(schema: TypeSchema) -> str:
    """Compute a deterministic SHA-256 fingerprint over the resolved ``TypeSchema`` endstate."""
    canonical = {
        "types": {
            tname: {
                "kind": info.get("kind"),
                "abstract": bool(info.get("abstract", False)),
                "sub": info.get("sub"),
                "value_type": info.get("value_type"),
                "regex": info.get("regex"),
                "values": sorted(info["values"]) if info.get("values") else None,
                "range": info.get("range"),
            }
            for tname, info in sorted(schema.types.items())
        },
        "owns": sorted(
            [
                owner,
                attr,
                {
                    "card": meta.get("card"),
                    "key": bool(meta.get("key", False)),
                    "unique": bool(meta.get("unique", False)),
                    "values": sorted(meta["values"]) if meta.get("values") else None,
                    "regex": meta.get("regex"),
                    "range": meta.get("range"),
                },
            ]
            for owner, attr, meta in schema.owns
        ),
        "relates": {
            rel: {role: ov for role, ov in sorted(roles.items())}
            for rel, roles in sorted(schema.relates.items())
        },
        "role_cards": sorted([rel, role, card] for rel, role, card in schema.role_cards),
        "plays": sorted([p, rel, role] for p, rel, role in schema.plays),
        "plays_cards": sorted([p, rel, role, card] for p, rel, role, card in schema.plays_cards),
    }
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _parse_owns_card_default(card_str: str | None, *, is_list: bool = False) -> tuple[int, int | None]:
    """TypeDB 3 default cardinality: ``0..1`` for unordered ``owns``, ``0..`` for ordered ``owns attr[]``."""
    if card_str is None or not str(card_str).strip():
        return (0, None) if is_list else (0, 1)
    return parse_card(card_str)


def _parse_role_card_default(card_str: str | None, *, is_override: bool) -> tuple[int, int | None]:
    """TypeDB 3 default cardinality for unannotated root ``relates`` is ``0..1``."""
    if card_str is None or not str(card_str).strip():
        return (0, None) if is_override else (0, 1)
    return parse_card(card_str)


def _load_rbox_yaml(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise ValueError(f"RBox rules YAML file does not exist: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"RBox rules YAML must be a top-level mapping: {p}")
    return raw


@dataclass
class PolicyBundle:
    """Versioned, compiled TBox + RBox verification bundle consumed by ``DeltaGate``."""

    bundle_version: str
    schema_hash: str
    types: dict[str, dict[str, Any]]
    effective_owns: dict[str, dict[str, dict[str, Any]]]
    effective_roles: dict[str, dict[str, dict[str, Any]]]
    role_ancestors: dict[str, dict[str, list[str]]]
    key_attrs: dict[str, list[str]]
    rbox_rules: dict[str, Any] = field(default_factory=dict)
    attribute_projection: dict[str, list[str]] = field(default_factory=dict)
    schema_gap_policy: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_SCHEMA_GAP_POLICY))
    effective_plays_max_cards: dict[str, dict[str, int]] = field(default_factory=dict)
    effective_plays_min_cards: dict[str, dict[str, int]] = field(default_factory=dict)
    role_ancestor_groups: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    owl_import_guards: dict[str, Any] = field(default_factory=dict)
    owl_import_guards_unresolved: list[str] = field(default_factory=list)
    bundle_warnings: list[str] = field(default_factory=list)

    @property
    def has_cross_edge_asp_rules(self) -> bool:
        """True if Tier 2 Multi-Shot Clingo solving is required for any configured RBox rule."""
        og = self.owl_import_guards or {}
        return bool(
            self.rbox_rules.get("asymmetric_relations")
            or self.rbox_rules.get("mutually_exclusive_relations")
            or (self.rbox_rules.get("asp_rules") or "").strip()
            or og.get("inverse_relation_pairs")
            or og.get("quantified_relations")
            or og.get("property_chains")
            or og.get("disjoint_pairs")
            or og.get("never_in_taxon_relation")
            or og.get("equivalent_definitions")
        )

    def verify_schema_hash(self, other_hash: str) -> None:
        """Raise ``ValueError`` if runtime schema fingerprint drifts from this bundle."""
        if other_hash != self.schema_hash:
            raise ValueError(
                f"Schema hash mismatch: policy bundle targets {self.schema_hash[:12]}, "
                f"but schema/database reports {other_hash[:12]}. Recompile the policy bundle."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_version": self.bundle_version,
            "schema_hash": self.schema_hash,
            "types": self.types,
            "effective_owns": self.effective_owns,
            "effective_roles": self.effective_roles,
            "role_ancestors": self.role_ancestors,
            "key_attrs": self.key_attrs,
            "rbox_rules": self.rbox_rules,
            "attribute_projection": self.attribute_projection,
            "schema_gap_policy": self.schema_gap_policy,
            "effective_plays_max_cards": self.effective_plays_max_cards,
            "effective_plays_min_cards": self.effective_plays_min_cards,
            "role_ancestor_groups": self.role_ancestor_groups,
            "owl_import_guards": self.owl_import_guards,
            "owl_import_guards_unresolved": self.owl_import_guards_unresolved,
            "bundle_warnings": self.bundle_warnings,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PolicyBundle:
        if not isinstance(data, dict) or "schema_hash" not in data:
            raise ValueError("Invalid PolicyBundle payload: missing 'schema_hash'.")
        policy = dict(DEFAULT_SCHEMA_GAP_POLICY)
        policy.update({k: bool(v) for k, v in (data.get("schema_gap_policy") or {}).items()})
        raw_pmc = data.get("effective_plays_max_cards") or {}
        plays_max_cards: dict[str, dict[str, int]] = {
            str(pt): {str(rr): int(hi) for rr, hi in (rr_map or {}).items()}
            for pt, rr_map in raw_pmc.items()
        }
        raw_pmin = data.get("effective_plays_min_cards") or {}
        plays_min_cards: dict[str, dict[str, int]] = {
            str(pt): {str(rr): int(lo) for rr, lo in (rr_map or {}).items()}
            for pt, rr_map in raw_pmin.items()
        }
        raw_rag = data.get("role_ancestor_groups") or {}
        role_ancestor_groups: dict[str, list[dict[str, Any]]] = {
            str(rel_k): [
                {
                    "ancestor_rel": str(g["ancestor_rel"]),
                    "ancestor_role": str(g["ancestor_role"]),
                    "min_card": int(g.get("min_card", 0)),
                    "max_card": int(g["max_card"]) if g.get("max_card") is not None else None,
                    "roles": sorted(str(r) for r in (g.get("roles") or [])),
                }
                for g in (glist or [])
                if isinstance(g, dict)
            ]
            for rel_k, glist in raw_rag.items()
        }
        return cls(
            bundle_version=str(data.get("bundle_version", "1.0")),
            schema_hash=str(data["schema_hash"]),
            types=dict(data.get("types") or {}),
            effective_owns=dict(data.get("effective_owns") or {}),
            effective_roles=dict(data.get("effective_roles") or {}),
            role_ancestors=dict(data.get("role_ancestors") or {}),
            key_attrs=dict(data.get("key_attrs") or {}),
            rbox_rules=dict(data.get("rbox_rules") or {}),
            attribute_projection=dict(data.get("attribute_projection") or {}),
            schema_gap_policy=policy,
            effective_plays_max_cards=plays_max_cards,
            effective_plays_min_cards=plays_min_cards,
            role_ancestor_groups=role_ancestor_groups,
            owl_import_guards=dict(data.get("owl_import_guards") or {}),
            owl_import_guards_unresolved=list(data.get("owl_import_guards_unresolved") or []),
            bundle_warnings=list(data.get("bundle_warnings") or []),
        )


def _merge_owl_import_guards(*sources: dict[str, Any] | None) -> dict[str, Any]:
    """Merge extracted OWL guard metadata with RBox YAML / explicit overrides cleanly."""
    merged: dict[str, Any] = {}
    str_list_keys = {
        "punned_uris",
        "transitive_properties",
        "transitive_relations",
        "instance_only_relations",
        "negative_relations",
        "ui_only_relations",
        "allow_reflexive_relations",
        "allowed_owl_forms",
    }
    pair_list_keys = {"inverse_pairs", "disjoint_pairs"}
    dict_list_keys = {"property_chains", "equivalent_definitions", "inverse_relation_pairs", "quantified_relations"}

    for src in sources:
        if not src:
            continue
        for k, v in src.items():
            if v is None:
                continue
            if k == "owl_axiom_census" and isinstance(v, dict):
                census_out = dict(merged.get("owl_axiom_census") or {})
                for ck, cv in v.items():
                    census_out[str(ck)] = int(cv)
                merged["owl_axiom_census"] = census_out
            elif k == "owl_axiom_census_unrecognized" and isinstance(v, dict):
                unrec_out = dict(merged.get("owl_axiom_census_unrecognized") or {})
                for uk, uv in v.items():
                    unrec_out[str(uk)] = int(uv)
                merged["owl_axiom_census_unrecognized"] = unrec_out
            elif k in str_list_keys:
                existing = set(merged.get(k) or [])
                existing.update(str(x) for x in v)
                merged[k] = sorted(existing)
            elif k in pair_list_keys:
                existing_p = {tuple(sorted((str(p[0]), str(p[1])))) for p in (merged.get(k) or []) if len(p) >= 2}
                for p in v:
                    if len(p) >= 2:
                        existing_p.add(tuple(sorted((str(p[0]), str(p[1])))))
                merged[k] = [list(p) for p in sorted(existing_p)]
            elif k in dict_list_keys:
                existing_d = list(merged.get(k) or [])
                seen = {json.dumps(item, sort_keys=True) for item in existing_d}
                for item in v:
                    sig = json.dumps(item, sort_keys=True)
                    if sig not in seen:
                        seen.add(sig)
                        existing_d.append(item)
                merged[k] = existing_d
            else:
                merged[k] = v
    return merged


def _compute_attribute_projection(
    schema: TypeSchema,
    rbox_rules: dict[str, Any],
    owl_import_guards: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    """Classify schema attributes into 4 buckets to keep ASP grounding tiny."""
    all_attrs = sorted(t for t, info in schema.types.items() if info.get("kind") == "attribute")
    categorical: set[str] = set()
    presence_only: set[str] = set()
    numeric: set[str] = set()

    if owl_import_guards:
        for attr_key, default_name in (
            ("epistemic_level_attr", "epistemic_level"),
            ("quantifier_attr", "quantifier"),
            ("provenance_op_attr", "provenance_op"),
            ("ontological_kind_attr", "ontological_kind"),
            ("polarity_attr", "polarity"),
            ("definition_kind_attr", "definition_kind"),
        ):
            aname = str(owl_import_guards.get(attr_key) or default_name)
            if aname in all_attrs:
                categorical.add(aname)
        for attr_key in ("uri_attr", "axiom_form_attr"):
            extra_a = owl_import_guards.get(attr_key)
            if extra_a and str(extra_a) in all_attrs:
                categorical.add(str(extra_a))

    for rule in rbox_rules.get("conditional_owns") or []:
        if rule.get("when_attr"):
            categorical.add(str(rule["when_attr"]))
        for req in rule.get("require_attrs") or []:
            presence_only.add(str(req))

    for rule in rbox_rules.get("mutually_exclusive_relations") or []:
        for attr in rule.get("context_attrs") or []:
            categorical.add(str(attr))

    for rule in rbox_rules.get("numeric_comparisons") or []:
        if rule.get("attr_lo"):
            numeric.add(str(rule["attr_lo"]))
        if rule.get("attr_hi"):
            numeric.add(str(rule["attr_hi"]))

    for rule in rbox_rules.get("forbidden_values") or []:
        if rule.get("attr"):
            categorical.add(str(rule["attr"]))

    asp_text = str(rbox_rules.get("asp_rules") or "")
    for m in _ASP_ATTR_VAL_RE.finditer(asp_text):
        categorical.add(m.group(1))
    for m in _ASP_HAS_ATTR_RE.finditer(asp_text):
        presence_only.add(m.group(1))
    for m in _ASP_ATTR_COUNT_RE.finditer(asp_text):
        presence_only.add(m.group(1))

    # Categorical wins over presence_only if an attribute is used in both roles.
    presence_only -= categorical
    dropped = [a for a in all_attrs if a not in categorical and a not in presence_only and a not in numeric]

    return {
        "categorical": sorted(categorical),
        "presence_only": sorted(presence_only),
        "numeric": sorted(numeric),
        "dropped_for_asp": dropped,
    }


def _normalize_rbox_rules(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "conditional_owns": list(raw.get("conditional_owns") or []),
        "irreflexive_relations": list(raw.get("irreflexive_relations") or []),
        "asymmetric_relations": list(raw.get("asymmetric_relations") or []),
        "acyclic_relations": list(raw.get("acyclic_relations") or []),
        "mutually_exclusive_relations": list(raw.get("mutually_exclusive_relations") or []),
        "numeric_comparisons": list(raw.get("numeric_comparisons") or []),
        "forbidden_values": list(raw.get("forbidden_values") or []),
        "asp_rules": str(raw.get("asp_rules") or ""),
    }


def compile_policy_bundle(
    schema: TypeSchema,
    *,
    rbox_path: str | Path | None = None,
    rbox_config: dict[str, Any] | None = None,
    owl_files: Sequence[str | Path] | None = None,
    owl_import_guards: dict[str, Any] | None = None,
) -> PolicyBundle:
    """Compile a verified ``TypeSchema`` and optional RBox YAML / OWL guard rules into a ``PolicyBundle``."""
    if rbox_path is not None and rbox_config is not None:
        raise ValueError("Pass either 'rbox_path' or 'rbox_config', not both.")
    raw_rbox = _load_rbox_yaml(rbox_path) if rbox_path is not None else dict(rbox_config or {})
    rbox_rules = _normalize_rbox_rules(raw_rbox)
    validate_asp_rules_no_string_literals(rbox_rules["asp_rules"])

    bundle_warnings: list[str] = []
    unresolved_guards: list[str] = []

    unknown_top = sorted(k for k in raw_rbox.keys() if k not in _KNOWN_RBOX_KEYS)
    for uk in unknown_top:
        bundle_warnings.append(f"Unknown top-level key in rbox_rules ignored: '{uk}'.")

    extracted_owl = extract_owl_import_guards(owl_files) if owl_files else None
    merged_owl_guards = _merge_owl_import_guards(
        extracted_owl,
        raw_rbox.get("owl_import_guards"),
        owl_import_guards,
    )

    # Without --owl, never accept an unmeasured manual owl_axiom_census (always record null!)
    if extracted_owl is None:
        if merged_owl_guards.get("owl_axiom_census") is not None:
            msg = (
                "owl_import_guards: manual 'owl_axiom_census' supplied without --owl ignored; "
                "setting owl_axiom_census=null."
            )
            bundle_warnings.append(msg)
        merged_owl_guards["owl_axiom_census"] = None

    # Validate forbidden_values rules eagerly (never silently no-op on typos/empty values!)
    for idx_fv, fv_rule in enumerate(rbox_rules.get("forbidden_values") or []):
        if not isinstance(fv_rule, dict):
            bundle_warnings.append(f"forbidden_values[{idx_fv}]: rule must be a mapping.")
            continue
        fv_id = str(fv_rule.get("id") or f"forbidden_values[{idx_fv}]")
        fv_owner = str(fv_rule.get("owner") or "")
        fv_attr = str(fv_rule.get("attr") or "")
        fv_vals = fv_rule.get("values")
        if not fv_owner or fv_owner not in schema.types or schema.types[fv_owner].get("kind") not in ("entity", "relation"):
            bundle_warnings.append(f"forbidden_values '{fv_id}': unknown owner '{fv_owner}'.")
        elif not fv_attr or fv_attr not in schema.types or schema.types[fv_attr].get("kind") != "attribute":
            bundle_warnings.append(f"forbidden_values '{fv_id}': unknown attribute '{fv_attr}'.")
        else:
            subtypes = schema.subtypes_of(fv_owner, include_self=True)
            concrete_subs = [st for st in subtypes if not schema.types[st].get("abstract", False)] or list(subtypes)
            if not any(fv_attr in schema.effective_owns_map(st) for st in concrete_subs):
                bundle_warnings.append(
                    f"forbidden_values '{fv_id}': attribute '{fv_attr}' is not owned by '{fv_owner}' or any concrete subtype."
                )
        if not isinstance(fv_vals, list) or len(fv_vals) == 0:
            bundle_warnings.append(f"forbidden_values '{fv_id}': 'values' must be a non-empty list.")

    # Auto-translate OWL-extracted inverse_pairs / transitive_properties via property_relation_map
    prop_map_raw = merged_owl_guards.get("property_relation_map") or {}
    prop_map: dict[str, dict[str, str]] = {}
    if isinstance(prop_map_raw, dict):
        for pk, pv in prop_map_raw.items():
            if isinstance(pv, dict) and pv.get("relation"):
                prop_map[str(pk)] = {
                    "relation": str(pv["relation"]),
                    "from_role": str(pv.get("from_role") or "subject"),
                    "to_role": str(pv.get("to_role") or "object"),
                }

    def _lookup_prop(prop_name: str) -> dict[str, str] | None:
        if prop_name in prop_map:
            return prop_map[prop_name]
        local = prop_name.rsplit("#", 1)[-1].rsplit("/", 1)[-1]
        return prop_map.get(local)

    unmapped_inv_pairs: list[list[str]] = []
    if merged_owl_guards.get("inverse_pairs") and prop_map:
        inv_rel_list = list(merged_owl_guards.get("inverse_relation_pairs") or [])
        seen_inv = {
            (str(it.get("rel_a") or ""), str(it.get("rel_b") or ""))
            for it in inv_rel_list
            if isinstance(it, dict)
        }
        seen_inv.update((rb, ra) for ra, rb in list(seen_inv))
        for pair in merged_owl_guards["inverse_pairs"]:
            if len(pair) < 2:
                continue
            pa, pb = str(pair[0]), str(pair[1])
            ma, mb = _lookup_prop(pa), _lookup_prop(pb)
            if ma and mb:
                ra, rb = ma["relation"], mb["relation"]
                if (ra, rb) not in seen_inv:
                    inv_rel_list.append(
                        {
                            "rel_a": ra,
                            "rel_b": rb,
                            "roles_a": [ma["from_role"], ma["to_role"]],
                            "roles_b": [mb["from_role"], mb["to_role"]],
                        }
                    )
                    seen_inv.add((ra, rb))
                    seen_inv.add((rb, ra))
            else:
                unmapped_inv_pairs.append([pa, pb])
        if inv_rel_list:
            merged_owl_guards["inverse_relation_pairs"] = inv_rel_list
    elif merged_owl_guards.get("inverse_pairs"):
        unmapped_inv_pairs = [list(map(str, p[:2])) for p in merged_owl_guards["inverse_pairs"] if len(p) >= 2]

    unmapped_trans_props: list[str] = []
    if merged_owl_guards.get("transitive_properties") and prop_map:
        trans_rels = {str(r) for r in (merged_owl_guards.get("transitive_relations") or ())}
        for prop_name in merged_owl_guards["transitive_properties"]:
            mp = _lookup_prop(str(prop_name))
            if mp:
                trans_rels.add(mp["relation"])
            else:
                unmapped_trans_props.append(str(prop_name))
        if trans_rels:
            merged_owl_guards["transitive_relations"] = sorted(trans_rels)
    elif merged_owl_guards.get("transitive_properties"):
        unmapped_trans_props = [str(x) for x in merged_owl_guards["transitive_properties"]]

    # Warn when any OWL-extracted entries remain unmapped (including partial property_relation_map coverage)
    if unmapped_inv_pairs and (prop_map or not merged_owl_guards.get("inverse_relation_pairs")):
        unmapped_inv_txt = ", ".join(f"{a}<->{b}" for a, b in unmapped_inv_pairs)
        msg = (
            f"owl_import_guards: unmapped 'inverse_pairs' ({unmapped_inv_txt}); "
            "TGV Trap 1 cross-edge check will not fire for those pairs until mapped in "
            "'property_relation_map' or 'inverse_relation_pairs'."
        )
        unresolved_guards.append(msg)
        bundle_warnings.append(msg)
    if unmapped_trans_props and (prop_map or not merged_owl_guards.get("transitive_relations")):
        unmapped_tr_txt = ", ".join(unmapped_trans_props)
        msg = (
            f"owl_import_guards: unmapped 'transitive_properties' ({unmapped_tr_txt}); "
            "TGV Trap 4 guard will not fire for those properties until mapped in "
            "'property_relation_map' or 'transitive_relations'."
        )
        unresolved_guards.append(msg)
        bundle_warnings.append(msg)

    # Check unresolved OWL guard attributes against schema (explicitly configured or required by active traps)
    def _is_attr(name: str) -> bool:
        ti = schema.types.get(name)
        return bool(ti is not None and ti.get("kind") == "attribute")

    if raw_rbox.get("owl_import_guards") or owl_import_guards:
        for attr_key, default_name, active_when in (
            ("epistemic_level_attr", "epistemic_level", bool(merged_owl_guards.get("inverse_relation_pairs")) and not merged_owl_guards.get("default_epistemic_level")),
            ("ontological_kind_attr", "ontological_kind", bool(merged_owl_guards.get("punned_uris"))),
            ("quantifier_attr", "quantifier", bool(merged_owl_guards.get("quantified_relations")) and not merged_owl_guards.get("default_quantifier")),
            ("provenance_op_attr", "provenance_op", bool(merged_owl_guards.get("transitive_relations"))),
            ("polarity_attr", "polarity", bool(merged_owl_guards.get("negative_relations"))),
            ("definition_kind_attr", "definition_kind", bool(merged_owl_guards.get("equivalent_definitions")) and bool(merged_owl_guards.get("require_nary_equivalence", True)) and bool(merged_owl_guards.get("is_a_relation"))),
        ):
            explicit = merged_owl_guards.get(attr_key)
            aname = str(explicit or default_name)
            if (explicit is not None or active_when) and not _is_attr(aname):
                msg = f"owl_import_guards: guard attribute '{attr_key}={aname}' is not defined as an attribute in schema."
                unresolved_guards.append(msg)
                bundle_warnings.append(msg)
        for attr_key in ("uri_attr", "axiom_form_attr"):
            explicit = merged_owl_guards.get(attr_key)
            if explicit is not None and not _is_attr(str(explicit)):
                msg = f"owl_import_guards: guard attribute '{attr_key}={explicit}' is not defined as an attribute in schema."
                unresolved_guards.append(msg)
                bundle_warnings.append(msg)

    gap_policy = dict(DEFAULT_SCHEMA_GAP_POLICY)
    for k, v in (raw_rbox.get("schema_gap_policy") or {}).items():
        gap_policy[str(k)] = bool(v)

    types_table: dict[str, dict[str, Any]] = {}
    for tname, info in sorted(schema.types.items()):
        types_table[tname] = {
            "kind": info["kind"],
            "abstract": bool(info.get("abstract", False)),
            "sub": info.get("sub"),
            "value_type": info.get("value_type"),
            "regex": info.get("regex"),
            "values": sorted(info["values"]) if info.get("values") else None,
            "range": info.get("range"),
            "ancestors": schema.ancestors(tname),
        }

    eff_owns_table: dict[str, dict[str, dict[str, Any]]] = {}
    key_attrs_table: dict[str, list[str]] = {}
    for tname, info in sorted(schema.types.items()):
        if info["kind"] not in ("entity", "relation"):
            continue
        eff_map = schema.effective_owns_map(tname)
        owns_entries: dict[str, dict[str, Any]] = {}
        keys: list[str] = []
        for attr, meta in sorted(eff_map.items()):
            is_list = bool(meta.get("is_list", False))
            lo, hi = _parse_owns_card_default(meta.get("card"), is_list=is_list)
            if bool(meta.get("key")):
                lo = max(lo, 1)
                hi = 1 if hi is None else hi
                keys.append(attr)
            attr_info = schema.types.get(attr, {})
            # Resolve effective @values / @regex / @range combining attribute hierarchy + owns override
            eff_values = sorted(meta["values"]) if meta.get("values") else None
            if eff_values is None:
                for anc_a in schema.ancestors(attr):
                    av = schema.types.get(anc_a, {}).get("values")
                    if av:
                        eff_values = sorted(av)
                        break
            eff_regex = meta.get("regex")
            if eff_regex is None:
                for anc_a in schema.ancestors(attr):
                    ar = schema.types.get(anc_a, {}).get("regex")
                    if ar:
                        eff_regex = ar
                        break
            eff_range = meta.get("range")
            if eff_range is None:
                for anc_a in schema.ancestors(attr):
                    ag = schema.types.get(anc_a, {}).get("range")
                    if ag:
                        eff_range = ag
                        break
            eff_vtype = attr_info.get("value_type")
            if eff_vtype is None:
                for anc_a in schema.ancestors(attr):
                    vt = schema.types.get(anc_a, {}).get("value_type")
                    if vt:
                        eff_vtype = vt
                        break
            owns_entries[attr] = {
                "card": meta.get("card") or ("0.." if is_list else "0..1"),
                "min_card": lo,
                "max_card": hi,
                "key": bool(meta.get("key", False)),
                "unique": bool(meta.get("unique", False)),
                "is_list": is_list,
                "values": eff_values,
                "regex": eff_regex,
                "range": eff_range,
                "value_type": eff_vtype,
            }
        eff_owns_table[tname] = owns_entries
        if keys:
            key_attrs_table[tname] = sorted(keys)

    decl_players: dict[tuple[str, str], set[str]] = {}
    for player, rel, role in schema.plays:
        decl_players.setdefault((rel, role), set()).add(player)

    role_card_map = {(rl, ro): cs for rl, ro, cs in schema.role_cards}
    eff_roles_table: dict[str, dict[str, dict[str, Any]]] = {}
    role_anc_table: dict[str, dict[str, list[str]]] = {}
    role_anc_groups_table: dict[str, list[dict[str, Any]]] = {}

    for tname, info in sorted(schema.types.items()):
        if info["kind"] != "relation":
            continue
        eff_roles = schema.effective_roles(tname)
        # Count how many effective roles on `tname` share each ancestor (anc_rel, anc_role)
        # so sibling `as` splits do not force an ancestor's sum lower bound onto each sibling.
        anc_role_share: dict[tuple[str, str], int] = {}
        anc_group_members: dict[tuple[str, str], tuple[int, int | None, list[str]]] = {}
        chains_by_role: dict[str, list[tuple[str, str, int, int | None]]] = {}
        for role in eff_roles:
            ch = schema.ancestor_role_card_chain(tname, role, include_defaults=True)
            chains_by_role[role] = ch
            for anc_rel, anc_role, alo, ahi in ch:
                if (anc_rel, anc_role) != (tname, role):
                    key = (anc_rel, anc_role)
                    anc_role_share[key] = anc_role_share.get(key, 0) + 1
                    if key not in anc_group_members:
                        anc_group_members[key] = (alo, ahi, [role])
                    elif role not in anc_group_members[key][2]:
                        anc_group_members[key][2].append(role)
        sibling_groups: list[dict[str, Any]] = []
        for (anc_rel, anc_role), (alo, ahi, members) in sorted(anc_group_members.items()):
            if len(members) >= 2:
                sibling_groups.append(
                    {
                        "ancestor_rel": anc_rel,
                        "ancestor_role": anc_role,
                        "min_card": int(alo),
                        "max_card": int(ahi) if ahi is not None else None,
                        "roles": sorted(members),
                    }
                )
        if sibling_groups:
            role_anc_groups_table[tname] = sibling_groups
        r_entries: dict[str, dict[str, Any]] = {}
        r_ancs: dict[str, list[str]] = {}
        for role, (decl_rel, ov) in sorted(eff_roles.items()):
            chain = chains_by_role[role]
            if chain:
                lo_cands: list[int] = []
                hi_cands: list[int] = []
                for anc_rel, anc_role, alo, ahi in chain:
                    if (anc_rel, anc_role) == (tname, role) or anc_role_share.get((anc_rel, anc_role), 0) <= 1:
                        lo_cands.append(alo)
                    if ahi is not None:
                        hi_cands.append(ahi)
                lo = max(lo_cands) if lo_cands else 0
                hi = min(hi_cands) if hi_cands else None
            elif (tname, role) in role_card_map:
                lo, hi = parse_card(role_card_map[(tname, role)])
            else:
                lo, hi = _parse_role_card_default(None, is_override=bool(ov))

            # Walk override chain for role_ancestors (for RBox rule matching)
            anc_roles: list[str] = []
            cur_role: str | None = role
            visited_r: set[tuple[str, str]] = set()
            for anc in schema.ancestors(tname):
                if cur_role is None or (anc, cur_role) in visited_r:
                    break
                visited_r.add((anc, cur_role))
                if cur_role not in anc_roles:
                    anc_roles.append(cur_role)
                rel_r = schema.relates.get(anc, {})
                if cur_role in rel_r and rel_r[cur_role]:
                    cur_role = rel_r[cur_role]

            # In TypeDB 3, `relates sub as parent` does NOT inherit `plays rel:parent`.
            allowed_roots: set[str] = set()
            for anc in schema.ancestors(tname):
                allowed_roots |= decl_players.get((anc, role), set())
                if anc == decl_rel:
                    break

            all_allowed: set[str] = set()
            for root_p in allowed_roots:
                all_allowed |= schema.subtypes_of(root_p, include_self=True)

            r_entries[role] = {
                "declaring_rel": decl_rel,
                "overrides": ov,
                "min_card": lo,
                "max_card": hi,
                "allowed_players": sorted(all_allowed),
            }
            r_ancs[role] = anc_roles
        eff_roles_table[tname] = r_entries
        role_anc_table[tname] = r_ancs

    # Pre-compute strictest finite upper `plays @card(..hi)` and lower `plays @card(lo..)` bounds
    plays_max_cards: dict[str, dict[str, int]] = {}
    plays_min_cards: dict[str, dict[str, int]] = {}
    for rel_name, r_entries in sorted(eff_roles_table.items()):
        if types_table.get(rel_name, {}).get("abstract", False):
            continue
        for role_name, rmeta in sorted(r_entries.items()):
            # Collect (anc_rel, anc_role) pairs along override chain
            role_chain: set[tuple[str, str]] = set()
            cur_role: str | None = role_name
            visited_rc: set[tuple[str, str]] = set()
            for anc_rel in schema.ancestors(rel_name):
                if cur_role is None or (anc_rel, cur_role) in visited_rc:
                    break
                visited_rc.add((anc_rel, cur_role))
                role_chain.add((anc_rel, cur_role))
                rel_r = schema.relates.get(anc_rel, {})
                if cur_role in rel_r and rel_r[cur_role]:
                    cur_role = rel_r[cur_role]
            for ptype in rmeta.get("allowed_players") or []:
                if types_table.get(ptype, {}).get("abstract", False):
                    continue
                p_ancs = set(schema.ancestors(ptype))
                finite_his: list[int] = []
                pos_los: list[int] = []
                for p_decl, rl_decl, ro_decl, card_s in schema.plays_cards:
                    if p_decl in p_ancs and (rl_decl, ro_decl) in role_chain:
                        lo, hi = parse_card(card_s)
                        if hi is not None:
                            finite_his.append(hi)
                        if lo >= 1:
                            pos_los.append(lo)
                if finite_his:
                    plays_max_cards.setdefault(ptype, {})[f"{rel_name}:{role_name}"] = min(finite_his)
                if pos_los:
                    plays_min_cards.setdefault(ptype, {})[f"{rel_name}:{role_name}"] = max(pos_los)

    projection = _compute_attribute_projection(schema, rbox_rules, merged_owl_guards)
    return PolicyBundle(
        bundle_version="1.0",
        schema_hash=compute_schema_hash(schema),
        types=types_table,
        effective_owns=eff_owns_table,
        effective_roles=eff_roles_table,
        role_ancestors=role_anc_table,
        key_attrs=key_attrs_table,
        rbox_rules=rbox_rules,
        attribute_projection=projection,
        schema_gap_policy=gap_policy,
        effective_plays_max_cards=plays_max_cards,
        effective_plays_min_cards=plays_min_cards,
        role_ancestor_groups=role_anc_groups_table,
        owl_import_guards=merged_owl_guards,
        owl_import_guards_unresolved=unresolved_guards,
        bundle_warnings=bundle_warnings,
    )


def save_policy_bundle(bundle: PolicyBundle, path: str | Path) -> Path:
    """Serialize a ``PolicyBundle`` to JSON."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(bundle.to_dict(), indent=2, sort_keys=False), encoding="utf-8")
    return p


def load_policy_bundle(path: str | Path) -> PolicyBundle:
    """Load a ``PolicyBundle`` from JSON."""
    p = Path(path)
    if not p.exists():
        raise ValueError(f"Policy bundle file does not exist: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    return PolicyBundle.from_dict(data)
