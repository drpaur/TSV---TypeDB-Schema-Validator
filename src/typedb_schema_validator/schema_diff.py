"""Schema endstate diff and additive-only evolution verifier."""

from __future__ import annotations

from typing import Any

from typedb_schema_validator.models import Finding, LayerResult, TypeSchema, parse_card, parse_range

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


def _effective_card_bounds(card_str: str | None, *, default_max: int | None) -> tuple[int, int | None]:
    """Return ``(min, max)`` applying TypeDB 3 capability defaults when ``card_str`` is ``None``."""
    if card_str is None or not str(card_str).strip():
        return (0, default_max)
    return parse_card(card_str)


def _is_card_relaxed(b_card: str | None, t_card: str | None, *, default_max: int | None) -> bool:
    """Return ``True`` when target ``@card`` accepts every multiplicity accepted by base."""
    b_lo, b_hi = _effective_card_bounds(b_card, default_max=default_max)
    t_lo, t_hi = _effective_card_bounds(t_card, default_max=default_max)
    if t_lo > b_lo:
        return False
    if t_hi is None:
        return True
    if b_hi is None:
        return False
    return t_hi >= b_hi


def _is_values_relaxed(b_vals: list[str] | None, t_vals: list[str] | None) -> bool:
    """Return ``True`` when ``@values`` is removed or widened to a superset."""
    if b_vals is None:
        return t_vals is None
    if t_vals is None:
        return True
    return set(b_vals).issubset(set(t_vals))


def _parse_numeric_range(range_str: str | None) -> tuple[float | None, float | None] | None:
    if range_str is None:
        return None
    lo_s, hi_s = parse_range(range_str)
    try:
        lo_v = float(lo_s) if lo_s is not None else None
        hi_v = float(hi_s) if hi_s is not None else None
    except ValueError:
        return None
    return (lo_v, hi_v)


def _is_range_relaxed(b_range: str | None, t_range: str | None) -> bool:
    """Return ``True`` when ``@range`` is removed or widened on numeric bounds."""
    if b_range is None:
        return t_range is None
    if t_range is None:
        return True
    b_num = _parse_numeric_range(b_range)
    t_num = _parse_numeric_range(t_range)
    if b_num is None or t_num is None:
        return False
    b_lo, b_hi = b_num
    t_lo, t_hi = t_num
    lo_ok = t_lo is None or (b_lo is not None and t_lo <= b_lo)
    hi_ok = t_hi is None or (b_hi is not None and t_hi >= b_hi)
    return lo_ok and hi_ok


def _classify_type_changes(binfo: dict[str, Any], tinfo: dict[str, Any]) -> tuple[list[str], bool]:
    """Return ``(diff_descriptions, is_purely_relaxing)`` for a modified type."""
    diffs: list[str] = []
    all_relaxed = True
    for fld in _TYPE_COMPARE_FIELDS:
        bv = binfo.get(fld)
        tv = tinfo.get(fld)
        if bv == tv:
            continue
        diffs.append(f"{fld}: {bv!r} -> {tv!r}")
        if fld == "values":
            if not _is_values_relaxed(bv, tv):
                all_relaxed = False
        elif fld == "regex":
            # Only removing @regex is guaranteed relaxing; any modified regex fails conservatively.
            if not (bv is not None and tv is None):
                all_relaxed = False
        elif fld == "range_val":
            if not _is_range_relaxed(bv, tv):
                all_relaxed = False
        elif fld == "abstract":
            if not (bv is True and tv is False):
                all_relaxed = False
        else:
            all_relaxed = False
    return diffs, (bool(diffs) and all_relaxed)


def _classify_owns_changes(bnorm: dict[str, Any], tnorm: dict[str, Any]) -> tuple[list[str], bool]:
    """Return ``(changed_fields, is_purely_relaxing)`` for a modified ``owns``."""
    changed: list[str] = []
    all_relaxed = True
    key_changed = bnorm["key"] != tnorm["key"]
    default_max = None if tnorm["is_list"] else 1
    for fld in ("card", "unique", "key", "is_list", "values", "regex", "range"):
        bv = bnorm[fld]
        tv = tnorm[fld]
        if bv == tv:
            continue
        changed.append(fld)
        if fld == "key" or fld == "is_list":
            all_relaxed = False
        elif fld == "unique":
            # @key -> @unique with a wider @card must NOT pass as relaxing (identity semantics change).
            if key_changed or not (bv is True and tv is False):
                all_relaxed = False
        elif fld == "card":
            if key_changed or bnorm["key"] or tnorm["key"] or not _is_card_relaxed(bv, tv, default_max=default_max):
                all_relaxed = False
        elif fld == "values":
            if not _is_values_relaxed(bv, tv):
                all_relaxed = False
        elif fld == "regex":
            if not (bv is not None and tv is None):
                all_relaxed = False
        elif fld == "range":
            if not _is_range_relaxed(bv, tv):
                all_relaxed = False
    return changed, (bool(changed) and all_relaxed)


def run_schema_diff(
    base_schema: TypeSchema,
    target_schema: TypeSchema,
    *,
    require_additive: bool = False,
    require_new_owns_min_zero: bool = False,
) -> LayerResult:
    """Compare two ``TypeSchema`` endstates and verify additive/relaxing vs. breaking changes.

    Under ``require_new_owns_min_zero=True``, every newly added ``owns``, ``relates``, or
    ``plays`` capability on an **existing** type (present in ``base_schema.types``) must have
    minimum cardinality ``0`` (TypeDB 3 defaults without ``@card`` are ``0..1`` for ``owns``/
    ``relates`` and ``0..`` for ``plays``). Capabilities declared on **newly added** types are
    exempted because no pre-existing instances exist for those types.
    """
    findings: list[Finding] = []

    added_types: list[dict[str, Any]] = []
    removed_types: list[dict[str, Any]] = []
    modified_types: list[dict[str, Any]] = []
    added_owns: list[dict[str, Any]] = []
    removed_owns: list[dict[str, Any]] = []
    modified_owns: list[dict[str, Any]] = []
    added_roles: list[dict[str, Any]] = []
    added_plays: list[dict[str, Any]] = []
    relaxed_changes: list[dict[str, Any]] = []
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

    def _emit_relaxed(kind: str, target: str, detail: str, loc: str) -> None:
        relaxed_changes.append({
            "kind": kind,
            "target": target,
            "detail": detail,
            "loc": loc,
        })
        findings.append(Finding(
            check="relaxed_change",
            severity="INFO",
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
            diffs, is_relaxed = _classify_type_changes(binfo, tinfo)
            if diffs:
                loc = tinfo.get("last_changed_in") or tinfo.get("defined_in", "")
                if is_relaxed:
                    _emit_relaxed(
                        "type",
                        tname,
                        f"Relaxed type '{tname}' ({'; '.join(diffs)}) at {loc or 'target'}.",
                        loc,
                    )
                else:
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
            elif role not in brels:
                if rel in base_schema.types:
                    t_card = target_role_cards.get((rel, role))
                    min_card = _effective_card_bounds(t_card, default_max=1)[0]
                    loc = target_schema.relates_locs.get(
                        (rel, role), target_schema.types.get(rel, {}).get("last_changed_in", "")
                    )
                    added_roles.append({
                        "relation": rel,
                        "role": role,
                        "as": trels[role],
                        "card": t_card,
                        "min_card": min_card,
                        "loc": loc,
                    })
                    if require_new_owns_min_zero and min_card != 0:
                        findings.append(Finding(
                            check="new_role_nonzero_min_card",
                            severity="ERROR",
                            target=f"{rel}:{role}",
                            detail=(
                                f"New role '{rel}:{role}' on existing relation has min cardinality {min_card} != 0 "
                                f"(card={t_card!r}) at {loc or 'target'}."
                            ),
                        ))
            elif brels[role] != trels[role]:
                _emit_non_additive(
                    f"{rel}:{role}",
                    f"Role override changed for '{rel}:{role}': {brels[role]!r} -> {trels[role]!r}.",
                )
            else:
                b_card = base_role_cards.get((rel, role))
                t_card = target_role_cards.get((rel, role))
                if b_card != t_card:
                    loc = target_schema.relates_locs.get(
                        (rel, role), target_schema.types.get(rel, {}).get("last_changed_in", "")
                    )
                    if _is_card_relaxed(b_card, t_card, default_max=1):
                        _emit_relaxed(
                            "relates_card",
                            f"{rel}:{role}",
                            f"Relaxed role cardinality on '{rel}:{role}': {b_card!r} -> {t_card!r}.",
                            loc,
                        )
                    else:
                        _emit_non_additive(
                            f"{rel}:{role}",
                            f"Role cardinality tightened on '{rel}:{role}': {b_card!r} -> {t_card!r}.",
                        )

    # 3. Plays declarations and plays @card
    base_plays = {(p, rl, ro): cs for p, rl, ro, cs in base_schema.plays_cards}
    target_plays = {(p, rl, ro): cs for p, rl, ro, cs in target_schema.plays_cards}
    for key in sorted(set(base_plays) | set(target_plays)):
        p, rl, ro = key
        in_base = key in base_plays
        in_target = key in target_plays
        if in_base and not in_target:
            _emit_non_additive(f"{p} plays {rl}:{ro}", f"Removed plays '{p} plays {rl}:{ro}'.")
        elif in_target and not in_base:
            if p in base_schema.types:
                t_card = target_plays[key]
                min_card = _effective_card_bounds(t_card, default_max=None)[0]
                loc = target_schema.plays_locs.get(
                    key, target_schema.types.get(p, {}).get("last_changed_in", "")
                )
                added_plays.append({
                    "player": p,
                    "relation": rl,
                    "role": ro,
                    "card": t_card,
                    "min_card": min_card,
                    "loc": loc,
                })
                if require_new_owns_min_zero and min_card != 0:
                    findings.append(Finding(
                        check="new_plays_nonzero_min_card",
                        severity="ERROR",
                        target=f"{p} plays {rl}:{ro}",
                        detail=(
                            f"New plays '{p} plays {rl}:{ro}' on existing type has min cardinality {min_card} != 0 "
                            f"(card={t_card!r}) at {loc or 'target'}."
                        ),
                    ))
        elif base_plays[key] != target_plays[key]:
            loc = target_schema.plays_locs.get(
                key, target_schema.types.get(p, {}).get("last_changed_in", "")
            )
            if _is_card_relaxed(base_plays[key], target_plays[key], default_max=None):
                _emit_relaxed(
                    "plays_card",
                    f"{p} plays {rl}:{ro}",
                    f"Relaxed plays cardinality on '{p} plays {rl}:{ro}': {base_plays[key]!r} -> {target_plays[key]!r}.",
                    loc,
                )
            else:
                _emit_non_additive(
                    f"{p} plays {rl}:{ro}",
                    f"Plays cardinality tightened on '{p} plays {rl}:{ro}': {base_plays[key]!r} -> {target_plays[key]!r}.",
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
            if require_new_owns_min_zero and owner in base_schema.types and min_card != 0:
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
                changed_fields, is_relaxed = _classify_owns_changes(bnorm, tnorm)
                if is_relaxed:
                    _emit_relaxed(
                        "owns",
                        f"{owner} owns {attr}",
                        f"Relaxed owns '{owner} owns {attr}' ({', '.join(changed_fields)}: {bnorm} -> {tnorm}) at {loc or 'target'}.",
                        loc,
                    )
                else:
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
        "added_roles_count": len(added_roles),
        "added_plays_count": len(added_plays),
        "relaxed_count": len(relaxed_changes),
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
            "added_roles": added_roles,
            "added_plays": added_plays,
            "relaxed": relaxed_changes,
        },
    )
