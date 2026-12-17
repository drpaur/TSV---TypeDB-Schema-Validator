"""Schema endstate diff and additive-only evolution verifier."""

from __future__ import annotations

from typing import Any

from typedb_schema_validator.models import Finding, LayerResult, TypeSchema, parse_card

_TYPE_COMPARE_FIELDS = (
    "kind",
    "sub",
    "abstract",
    "independent",
    "value_type",
    "regex",
    "values",
    "range_val",
)


def _norm_owns_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Return canonical ``owns`` metadata excluding source location fields."""
    return {
        "card": meta.get("card"),
        "unique": bool(meta.get("unique", False)),
        "key": bool(meta.get("key", False)),
        "is_list": bool(meta.get("is_list", False)),
        "values": list(meta["values"]) if meta.get("values") is not None else None,
        "regex": meta.get("regex"),
        "range": meta.get("range"),
    }


def _owns_min_card(meta: dict[str, Any]) -> int:
    lo, _hi = parse_card(meta.get("card"))
    if meta.get("key"):
        lo = max(lo, 1)
    return lo


def run_schema_diff(
    base_schema: TypeSchema,
    target_schema: TypeSchema,
    *,
    require_additive: bool = False,
    require_new_owns_min_zero: bool = False,
) -> LayerResult:
    """Compare two ``TypeSchema`` endstates and verify additive/cardinality invariants."""
    findings: list[Finding] = []

    added_types: list[dict[str, Any]] = []
    removed_types: list[dict[str, Any]] = []
    modified_types: list[dict[str, Any]] = []
    added_owns: list[dict[str, Any]] = []
    removed_owns: list[dict[str, Any]] = []
    modified_owns: list[dict[str, Any]] = []
    removed_or_modified = 0

    def _emit_non_additive(target: str, detail: str) -> None:
        nonlocal removed_or_modified
        removed_or_modified += 1
        findings.append(Finding(
            check="non_additive_change",
            severity="ERROR" if require_additive else "INFO",
            target=target,
            detail=detail,
        ))

    # 1. Type declarations
    all_types = sorted(set(base_schema.types) | set(target_schema.types))
    for tname in all_types:
        binfo = base_schema.types.get(tname)
        tinfo = target_schema.types.get(tname)
        if binfo is None and tinfo is not None:
            added_types.append({
                "name": tname,
                "kind": tinfo["kind"],
                "loc": tinfo.get("defined_in", ""),
            })
        elif tinfo is None and binfo is not None:
            loc = binfo.get("defined_in", "")
            removed_types.append({"name": tname, "kind": binfo["kind"], "loc": loc})
            _emit_non_additive(tname, f"Type '{tname}' ({binfo['kind']}) removed (was at {loc or 'base'}).")
        elif binfo is not None and tinfo is not None:
            diffs = [
                f"{fld}: {binfo.get(fld)!r} -> {tinfo.get(fld)!r}"
                for fld in _TYPE_COMPARE_FIELDS
                if binfo.get(fld) != tinfo.get(fld)
            ]
            if diffs:
                loc = tinfo.get("last_changed_in") or tinfo.get("defined_in", "")
                modified_types.append({"name": tname, "changes": diffs, "loc": loc})
                _emit_non_additive(
                    tname,
                    f"Type '{tname}' modified ({'; '.join(diffs)}) at {loc or 'target'}.",
                )

    # 2. Relation role declarations and role @card
    base_role_cards = {(rl, ro): str(cs) for rl, ro, cs in base_schema.role_cards}
    target_role_cards = {(rl, ro): str(cs) for rl, ro, cs in target_schema.role_cards}
    for rel in sorted(set(base_schema.relates) | set(target_schema.relates)):
        brels = base_schema.relates.get(rel, {})
        trels = target_schema.relates.get(rel, {})
        for role in sorted(set(brels) | set(trels)):
            if role not in trels:
                _emit_non_additive(f"{rel}:{role}", f"Role '{rel}:{role}' removed.")
            elif role in brels and brels[role] != trels[role]:
                _emit_non_additive(
                    f"{rel}:{role}",
                    f"Role override changed for '{rel}:{role}': {brels[role]!r} -> {trels[role]!r}.",
                )
            elif role in brels:
                b_card = base_role_cards.get((rel, role))
                t_card = target_role_cards.get((rel, role))
                if b_card != t_card:
                    _emit_non_additive(
                        f"{rel}:{role}",
                        f"Role cardinality changed on '{rel}:{role}': {b_card!r} -> {t_card!r}.",
                    )

    # 3. Plays declarations and plays @card
    base_plays = {(p, rl, ro): cs for p, rl, ro, cs in base_schema.plays_cards}
    target_plays = {(p, rl, ro): cs for p, rl, ro, cs in target_schema.plays_cards}
    for key in sorted(base_plays):
        p, rl, ro = key
        if key not in target_plays:
            _emit_non_additive(f"{p} plays {rl}:{ro}", f"Removed plays '{p} plays {rl}:{ro}'.")
        elif base_plays[key] != target_plays[key]:
            _emit_non_additive(
                f"{p} plays {rl}:{ro}",
                f"Plays cardinality changed on '{p} plays {rl}:{ro}': {base_plays[key]!r} -> {target_plays[key]!r}.",
            )

    # 4. Owns declarations and metadata
    base_owns = {(o, a): meta for o, a, meta in base_schema.owns}
    target_owns = {(o, a): meta for o, a, meta in target_schema.owns}
    for key in sorted(set(base_owns) | set(target_owns)):
        owner, attr = key
        bmeta = base_owns.get(key)
        tmeta = target_owns.get(key)
        if bmeta is None and tmeta is not None:
            loc = str(tmeta.get("loc", ""))
            min_card = _owns_min_card(tmeta)
            entry = {
                "owner": owner,
                "attr": attr,
                "card": tmeta.get("card"),
                "min_card": min_card,
                "key": bool(tmeta.get("key", False)),
                "loc": loc,
            }
            added_owns.append(entry)
            if require_new_owns_min_zero and min_card != 0:
                findings.append(Finding(
                    check="new_owns_nonzero_min_card",
                    severity="ERROR",
                    target=f"{owner} owns {attr}",
                    detail=(
                        f"New owns '{owner} owns {attr}' has min cardinality {min_card} != 0 "
                        f"(card={tmeta.get('card')!r}, key={bool(tmeta.get('key'))}) at {loc or 'target'}."
                    ),
                ))
        elif tmeta is None and bmeta is not None:
            loc = str(bmeta.get("loc", ""))
            removed_owns.append({"owner": owner, "attr": attr, "loc": loc})
            _emit_non_additive(
                f"{owner} owns {attr}",
                f"Removed owns '{owner} owns {attr}' (was at {loc or 'base'}).",
            )
        elif bmeta is not None and tmeta is not None:
            bnorm = _norm_owns_meta(bmeta)
            tnorm = _norm_owns_meta(tmeta)
            if bnorm != tnorm:
                loc = str(tmeta.get("loc") or bmeta.get("loc", ""))
                modified_owns.append({
                    "owner": owner,
                    "attr": attr,
                    "before": bnorm,
                    "after": tnorm,
                    "loc": loc,
                })
                _emit_non_additive(
                    f"{owner} owns {attr}",
                    f"Modified owns '{owner} owns {attr}' ({bnorm} -> {tnorm}) at {loc or 'target'}.",
                )

    stats: dict[str, Any] = {
        "base_commit": base_schema.git_commit or "-",
        "target_commit": target_schema.git_commit or "-",
        "base_types": len(base_schema.types),
        "target_types": len(target_schema.types),
        "added_types_count": len(added_types),
        "added_owns_count": len(added_owns),
        "removed_or_modified_count": removed_or_modified,
        "findings_count": len(findings),
    }
    return LayerResult(
        id="schema_diff",
        name="Schema Diff & Evolution",
        tool="Endstate comparator",
        stats=stats,
        findings=findings,
        extra={
            "added_types": added_types,
            "removed_types": removed_types,
            "modified_types": modified_types,
            "added_owns": added_owns,
            "removed_owns": removed_owns,
            "modified_owns": modified_owns,
        },
    )
