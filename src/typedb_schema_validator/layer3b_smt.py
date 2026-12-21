"""Layer 3b Validator: Z3 SMT Cardinality, Satisfiability & Grounding Proof."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from z3 import Int, Solver, sat

from typedb_schema_validator.models import Finding, LayerResult, TypeSchema, parse_card


def run_layer3b_smt(
    schema: TypeSchema,
    *,
    auxiliary_roles: Iterable[str] | None = None,
) -> LayerResult:
    """Run Layer 3b Z3 SMT cardinality, relation satisfiability, and grounding checks."""
    aux_roles = frozenset(auxiliary_roles or ())
    findings: list[Finding] = []

    role_card_map: dict[tuple[str, str], tuple[int, int | None]] = {}
    for rel, role, card_s in schema.role_cards:
        lo, hi = parse_card(card_s)
        role_card_map[(rel, role)] = (lo, hi)
        if hi is not None and lo > hi:
            findings.append(Finding(
                check="invalid_role_card_bounds",
                severity="ERROR",
                target=f"{rel}:{role}",
                detail=f"Invalid role cardinality bounds: min={lo} > max={hi} ({card_s}).",
            ))

    for p, rel, role, card_s in schema.plays_cards:
        lo, hi = parse_card(card_s)
        if hi is not None and lo > hi:
            findings.append(Finding(
                check="invalid_plays_card_bounds",
                severity="ERROR",
                target=f"{p} plays {rel}:{role}",
                detail=f"Invalid plays cardinality bounds: min={lo} > max={hi} ({card_s}).",
            ))

    direct_owns: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for owner, attr, meta in schema.owns:
        direct_owns[owner].append((attr, meta))
        lo, hi = parse_card(meta.get("card"))
        if hi is not None and lo > hi:
            findings.append(Finding(
                check="invalid_owns_card_bounds",
                severity="ERROR",
                target=f"{owner} owns {attr}",
                detail=f"Invalid owns cardinality bounds: min={lo} > max={hi} ({meta.get('card')}).",
            ))

    # Check inherited owns cardinality compatibility via Z3
    checked_owns = 0
    for tname, tinfo in sorted(schema.types.items()):
        if tinfo.get("abstract", False):
            continue
        ancs = schema.ancestors(tname)
        attr_constraints: dict[str, list[tuple[str, int, int | None, bool]]] = defaultdict(list)
        for a in ancs:
            for attr, meta in direct_owns.get(a, []):
                lo, hi = parse_card(meta.get("card"))
                is_key = bool(meta.get("key"))
                if is_key:
                    lo = max(lo, 1)
                    hi = 1 if hi is None else min(hi, 1)
                attr_constraints[attr].append((a, lo, hi, is_key))

        for attr, clist in sorted(attr_constraints.items()):
            if len(clist) <= 1:
                continue
            checked_owns += 1
            solver = Solver()
            solver.set(unsat_core=True)
            k = Int("k")
            solver.assert_and_track(k >= 0, "non_negative")
            for idx, (src, lo, hi, _is_key) in enumerate(clist):
                solver.assert_and_track(k >= lo, f"lo_{idx}_{src}_{lo}")
                if hi is not None:
                    solver.assert_and_track(k <= hi, f"hi_{idx}_{src}_{hi}")
            if solver.check() != sat:
                core = [str(c) for c in solver.unsat_core()]
                findings.append(Finding(
                    check="unsat_inherited_owns_card",
                    severity="ERROR",
                    target=f"{tname} owns {attr}",
                    detail=f"Conflicting inherited owns cardinalities; Z3 unsat core: {core}",
                ))

    # Build direct plays lookup
    decl_players: dict[tuple[str, str], set[str]] = defaultdict(set)
    for p, rel, role in schema.plays:
        decl_players[(rel, role)].add(p)

    concrete_rels = sorted(
        r for r, info in schema.types.items()
        if info["kind"] == "relation" and not info.get("abstract", False)
    )

    sat_rels = 0
    unsat_rels = 0
    underconstrained_rels = 0
    underconstrained_roles_total = 0
    underconstrained_samples: list[str] = []
    mandatory_role_cards_min1 = 0
    rel_role_req_players: dict[str, dict[str, tuple[int, set[str]]]] = {}

    for rel in concrete_rels:
        eff = schema.effective_roles(rel)
        solver = Solver()
        solver.set(unsat_core=True)

        total_role_slots = []
        c_vars: dict[str, Any] = {}
        ancestor_groups: dict[tuple[str, str], tuple[int, int | None, list[str]]] = {}
        missing_min_roles: list[str] = []
        rel_role_req_players[rel] = {}

        for role, (decl_rel, ov) in eff.items():
            lo, hi = schema.effective_role_card(rel, role)
            if lo >= 1:
                mandatory_role_cards_min1 += 1
            if lo == 0 and role not in aux_roles:
                missing_min_roles.append(role)

            p_roots: set[str] = set()
            for anc in schema.ancestors(rel):
                p_roots |= decl_players.get((anc, role), set())
                if anc == decl_rel and ov is not None:
                    break
            concrete_p: set[str] = set()
            for pr in p_roots:
                concrete_p |= schema.concrete_subtypes_of(pr)
            rel_role_req_players[rel][role] = (lo, concrete_p)

            c_var = Int(f"count_{role}")
            c_vars[role] = c_var
            solver.assert_and_track(c_var >= 0, f"nonneg_{role}")

            chain = schema.ancestor_role_card_chain(rel, role, include_defaults=True)
            for anc_rel, anc_role, anc_lo, anc_hi in chain:
                if anc_rel == decl_rel and anc_role == role:
                    solver.assert_and_track(c_var >= anc_lo, f"role_min_{role}_{anc_lo}")
                    if anc_hi is not None:
                        solver.assert_and_track(c_var <= anc_hi, f"role_max_{role}_{anc_hi}")
                else:
                    key = (anc_rel, anc_role)
                    if key not in ancestor_groups:
                        ancestor_groups[key] = (anc_lo, anc_hi, [])
                    ancestor_groups[key][2].append(role)

            if not concrete_p:
                solver.assert_and_track(c_var == 0, f"no_concrete_player_{role}")

            total_role_slots.append(c_var)

        for (anc_rel, anc_role), (anc_lo, anc_hi, grouped_roles) in sorted(ancestor_groups.items()):
            group_sum = sum(c_vars[r] for r in grouped_roles)
            solver.assert_and_track(group_sum >= anc_lo, f"ancestor_role_min_{anc_rel}:{anc_role}_{anc_lo}")
            if anc_hi is not None:
                solver.assert_and_track(group_sum <= anc_hi, f"ancestor_role_max_{anc_rel}:{anc_role}_{anc_hi}")

        if missing_min_roles:
            underconstrained_rels += 1
            underconstrained_roles_total += len(missing_min_roles)
            if len(underconstrained_samples) < 5:
                underconstrained_samples.append(f"{rel}({', '.join(missing_min_roles)})")

        if total_role_slots:
            solver.assert_and_track(sum(total_role_slots) >= 1, "at_least_one_player_in_relation")
        else:
            solver.assert_and_track(False, "no_roles_defined")

        if solver.check() == sat:
            sat_rels += 1
        else:
            unsat_rels += 1
            core = [str(c) for c in solver.unsat_core()]
            findings.append(Finding(
                check="unsat_relation_instance",
                severity="ERROR",
                target=rel,
                detail=f"Relation has no satisfiable finite instantiation; Z3 unsat core: {core}",
            ))

    if underconstrained_rels:
        sample_str = ", ".join(underconstrained_samples)
        if underconstrained_rels > len(underconstrained_samples):
            sample_str += ", ..."
        findings.append(Finding(
            check="underconstrained_core_roles",
            severity="WARNING",
            target=f"{underconstrained_rels} relations / {underconstrained_roles_total} core roles (min == 0)",
            detail=(
                f"{underconstrained_rels} concrete relation(s) declare {underconstrained_roles_total} non-auxiliary role(s) "
                f"without @card(1..) (default min=0; e.g. {sample_str})."
            ),
        ))

    # Multi-level well-founded grounding check (entities depth 0, relations depth 1+, catches mandatory-role cycles)
    ground_depth: dict[str, int] = {
        t: 0
        for t, info in schema.types.items()
        if info["kind"] == "entity" and not info.get("abstract", False)
    }
    changed = True
    while changed:
        changed = False
        for rel in concrete_rels:
            if rel in ground_depth:
                continue
            roles_map = rel_role_req_players.get(rel, {})
            if not roles_map:
                continue
            mand_roles = [(r, pls) for r, (lo, pls) in roles_map.items() if lo >= 1]
            if mand_roles:
                depths = [
                    min((ground_depth[p] for p in pls if p in ground_depth), default=None)
                    for _r, pls in mand_roles
                ]
                if all(d is not None for d in depths):
                    ground_depth[rel] = 1 + max(d for d in depths if d is not None)
                    changed = True
            else:
                opt_depths = [
                    ground_depth[p]
                    for _r, (_lo, pls) in roles_map.items()
                    for p in pls
                    if p in ground_depth
                ]
                if opt_depths:
                    ground_depth[rel] = 1 + min(opt_depths)
                    changed = True

    ungroundable_rels = sorted(r for r in concrete_rels if r not in ground_depth)
    for rel in ungroundable_rels:
        roles_map = rel_role_req_players.get(rel, {})
        blocked_roles = sorted(
            r for r, (lo, pls) in roles_map.items()
            if lo >= 1 and not any(p in ground_depth for p in pls)
        )
        findings.append(Finding(
            check="mandatory_role_cycle_ungroundable",
            severity="ERROR",
            target=rel,
            detail=(
                f"Relation '{rel}' has no well-founded finite instantiation (mandatory-role cycle or "
                f"ungrounded mandatory roles: {blocked_roles or sorted(roles_map)})."
            ),
        ))

    reification_relations_grounded = sum(1 for r in concrete_rels if ground_depth.get(r, 0) >= 2)
    max_grounding_depth = max((ground_depth[r] for r in concrete_rels if r in ground_depth), default=0)

    stats: dict[str, Any] = {
        "concrete_relations_checked": len(concrete_rels),
        "relations_sat": sat_rels,
        "relations_unsat": unsat_rels,
        "inherited_owns_pairs_checked": checked_owns,
        "mandatory_role_cards_min1": mandatory_role_cards_min1,
        "reification_relations_grounded": reification_relations_grounded,
        "max_grounding_depth": max_grounding_depth,
        "mandatory_role_cycles": len(ungroundable_rels),
        "underconstrained_relations_min0": underconstrained_rels,
        "underconstrained_core_roles_min0": underconstrained_roles_total,
        "findings_count": len(findings),
    }

    return LayerResult(
        id="layer3b",
        name="Layer 3b: SMT Cardinalities & Grounding",
        tool="Z3 SMT (unsat_core)",
        stats=stats,
        findings=findings,
        extra={"ground_depth": {r: ground_depth[r] for r in concrete_rels if r in ground_depth}},
    )
