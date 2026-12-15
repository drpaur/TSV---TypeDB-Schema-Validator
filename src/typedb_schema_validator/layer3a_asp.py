"""Layer 3a Validator: Generic Closed-World ASP Invariants & MUS Extraction (Clingo + clingexplaid)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import clingo
import yaml
from clingexplaid.preprocessors import AssumptionPreprocessor, FilterSignature
from clingexplaid.unsat import SubsetComputer

from typedb_schema_validator.models import Finding, LayerResult, TypeSchema, parse_card


def _atom(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_asp_facts(schema: TypeSchema) -> str:
    """Translate a ``TypeSchema`` into generic Clingo ASP facts."""
    lines: list[str] = []
    for tname, info in sorted(schema.types.items()):
        kind = info["kind"]
        is_abs = 1 if info.get("abstract", False) else 0
        lines.append(f"type({_atom(tname)}, {kind}, {is_abs}).")
        if info.get("sub"):
            lines.append(f"sub({_atom(tname)}, {_atom(info['sub'])}).")

    for rel, roles in sorted(schema.relates.items()):
        for role, overrides in sorted(roles.items()):
            lines.append(f"relates({_atom(rel)}, {_atom(role)}).")
            if overrides:
                lines.append(f"overrides({_atom(rel)}, {_atom(role)}, {_atom(overrides)}).")

    for rel, role, card_s in schema.role_cards:
        lo, hi = parse_card(card_s)
        hi_term = str(hi) if hi is not None else "inf"
        lines.append(f"role_card({_atom(rel)}, {_atom(role)}, {lo}, {hi_term}).")

    for player, rel, role in schema.plays:
        lines.append(f"plays({_atom(player)}, {_atom(rel)}, {_atom(role)}).")

    for owner, attr, meta in schema.owns:
        lo, hi = parse_card(meta.get("card"))
        hi_term = str(hi) if hi is not None else "inf"
        is_key = 1 if meta.get("key") else 0
        is_uniq = 1 if meta.get("unique") else 0
        lines.append(f"owns({_atom(owner)}, {_atom(attr)}, {lo}, {hi_term}, {is_key}, {is_uniq}).")

    return "\n".join(lines)


CORE_ASP_RULES = r"""
% Transitive inheritance
anc(X, Y) :- sub(X, Y).
anc(X, Z) :- sub(X, Y), anc(Y, Z).
anc_eq(X, X) :- type(X, _, _).
anc_eq(X, Y) :- anc(X, Y).

% Effective roles of a relation (inherited unless overridden by a child role)
overridden_on(Rel, OldRole) :-
    anc_eq(Rel, Mid),
    overrides(Mid, _, OldRole).

eff_role(Rel, Role) :-
    type(Rel, relation, _),
    anc_eq(Rel, Anc),
    relates(Anc, Role),
    not overridden_on(Rel, Role).

% Effective players: subtype inheritance + non-overridden inherited roles
eff_plays(P2, Rel, Role) :-
    plays(P, Rel, Role),
    anc_eq(P2, P).

eff_plays(P2, Rel, Role) :-
    type(Rel, relation, _),
    anc(Rel, Anc),
    eff_role(Anc, Role),
    not overridden_on(Rel, Role),
    plays(P, Anc, Role),
    anc_eq(P2, P).

concrete_player(P, Rel, Role) :-
    eff_plays(P, Rel, Role),
    type(P, _, 0).

has_concrete_player(Rel, Role) :-
    concrete_player(_, Rel, Role).

% --- GENERIC DIAGNOSTIC PREDICATES ---

% 1. Inheritance cycle
err(inheritance_cycle, X, X) :- anc(X, X).

% 2. Unknown parent
err(unknown_parent, X, P) :- sub(X, P), not type(P, _, _).

% 3. Cross-kind inheritance
err(cross_kind_inheritance, X, P) :-
    sub(X, P),
    type(X, K1, _),
    type(P, K2, _),
    K1 != K2.

% 4. Role override points to non-existent ancestor role
has_anc_role(Rel, OldRole) :- anc(Rel, Anc), relates(Anc, OldRole).
err(bad_role_override, Rel, OldRole) :-
    overrides(Rel, _, OldRole),
    not has_anc_role(Rel, OldRole).

% 5. Concrete relation with an effective role that has NO concrete player
err(unplayable_role, Rel, Role) :-
    type(Rel, relation, 0),
    eff_role(Rel, Role),
    not has_concrete_player(Rel, Role).

% 6. Concrete relation with ZERO effective roles
has_any_role(Rel) :- eff_role(Rel, _).
err(roleless_relation, Rel, none) :-
    type(Rel, relation, 0),
    not has_any_role(Rel).

% 7. plays references unknown relation or unknown role on that relation
err(plays_unknown_relation, P, Rel) :-
    plays(P, Rel, _),
    not type(Rel, relation, _).

err(plays_unknown_role, Rel, Role) :-
    plays(_, Rel, Role),
    type(Rel, relation, _),
    not eff_role(Rel, Role).

% 8. owns references unknown owner or unknown attribute
err(owns_unknown_owner, O, A) :-
    owns(O, A, _, _, _, _),
    not type(O, _, _).

err(owns_unknown_attr, O, A) :-
    owns(O, A, _, _, _, _),
    not type(A, attribute, _).

% 9. Inherited owns shadowing
warn(owns_shadowing, T, Attr) :-
    owns(T, Attr, _, _, _, _),
    anc(T, Anc),
    owns(Anc, Attr, _, _, _, _).

% 10. Concrete entity or relation without any @key or @unique attribute
has_key_or_unique(T) :- anc_eq(T, A), owns(A, _, _, _, 1, _).
has_key_or_unique(T) :- anc_eq(T, A), owns(A, _, _, _, _, 1).
warn(keyless_concrete_type, T, K) :-
    type(T, K, 0),
    K != attribute,
    not has_key_or_unique(T).

#show err/3.
#show warn/3.
#show info/3.
"""


def load_custom_asp_config(path: str | Path) -> dict[str, Any]:
    """Load optional custom ASP rules, forbidden-player rules, and allowlist from YAML."""
    p = Path(path)
    if not p.exists():
        raise ValueError(f"Custom ASP rules YAML file does not exist: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"Custom ASP rules YAML must be a mapping: {p}")

    compiled_rules: list[str] = []
    rule_messages: dict[str, str] = {}

    for idx, fp in enumerate(raw.get("forbidden_players") or []):
        if not isinstance(fp, dict):
            raise ValueError(f"forbidden_players[{idx}] must be a mapping in {p}")
        name = str(fp.get("name") or f"custom_forbidden_player_{idx}")
        sev = str(fp.get("severity", "ERROR")).upper()
        if sev not in ("ERROR", "WARNING", "INFO"):
            sev = "ERROR"
        pred = "err" if sev == "ERROR" else ("warn" if sev == "WARNING" else "info")
        rel = fp.get("relation")
        player = fp.get("player")
        if not rel or not player:
            raise ValueError(f"forbidden_players[{idx}] requires 'relation' and 'player' in {p}")
        role = fp.get("role")
        include_subtypes = bool(fp.get("include_subtypes", True))
        exclude_roles = [str(r) for r in (fp.get("exclude_roles") or [])]
        if fp.get("message"):
            rule_messages[name] = str(fp["message"])

        rel_match = f"anc_eq(R, {_atom(str(rel))})" if include_subtypes else f"R = {_atom(str(rel))}"
        player_match = f"anc_eq(P, {_atom(str(player))})" if include_subtypes else f"P = {_atom(str(player))}"
        role_clause = f"Role = {_atom(str(role))}," if role else ""
        excl_clauses = " ".join(f"Role != {_atom(er)}," for er in exclude_roles)
        compiled_rules.append(
            f"{pred}({_atom(name)}, P, R) :-\n"
            f"    type(R, relation, 0),\n"
            f"    {rel_match},\n"
            f"    eff_role(R, Role),\n"
            f"    {role_clause}\n"
            f"    {excl_clauses}\n"
            f"    concrete_player(P, R, Role),\n"
            f"    {player_match}."
        )

    raw_asp = str(raw.get("asp_rules") or "").strip()
    if raw_asp:
        compiled_rules.append(raw_asp)

    allowlist: dict[tuple[str, str], str] = {}
    for idx, row in enumerate(raw.get("allowlist") or []):
        if not isinstance(row, dict) or not row.get("check") or not row.get("target"):
            raise ValueError(f"allowlist[{idx}] requires 'check' and 'target' in {p}")
        allowlist[(str(row["check"]), str(row["target"]))] = str(row.get("reason") or "Allowlisted")

    return {
        "compiled_rules": "\n\n".join(compiled_rules),
        "rule_messages": rule_messages,
        "allowlist": allowlist,
    }


def run_layer3a_asp(
    schema: TypeSchema,
    *,
    asp_rules_path: str | Path | None = None,
) -> LayerResult:
    """Run Layer 3a Clingo ASP invariants and clingexplaid MUS extraction."""
    facts = build_asp_facts(schema)
    custom_cfg = (
        load_custom_asp_config(asp_rules_path)
        if asp_rules_path is not None
        else {"compiled_rules": "", "rule_messages": {}, "allowlist": {}}
    )
    full_program = facts + "\n" + CORE_ASP_RULES
    if custom_cfg["compiled_rules"]:
        full_program += "\n" + custom_cfg["compiled_rules"]

    ctl = clingo.Control()
    ctl.add("base", [], full_program)
    ctl.ground([("base", [])])

    findings: list[Finding] = []
    custom_count = 0
    rule_msgs: dict[str, str] = custom_cfg["rule_messages"]
    allowlist: dict[tuple[str, str], str] = custom_cfg["allowlist"]

    with ctl.solve(yield_=True) as handle:
        for model in handle:
            for sym in model.symbols(shown=True):
                name = sym.name
                args = [str(a).strip('"') for a in sym.arguments]
                if len(args) < 3:
                    continue
                check_id, arg1, arg2 = args[0], args[1], args[2]
                tgt = f"{arg1} -> {arg2}" if arg2 != "none" else arg1
                extra_msg = f" ({rule_msgs[check_id]})" if check_id in rule_msgs else ""

                if name == "err":
                    findings.append(Finding(
                        check=check_id,
                        severity="ERROR",
                        target=tgt,
                        detail=f"ASP error: {check_id}({arg1}, {arg2}){extra_msg}",
                    ))
                    if check_id in rule_msgs:
                        custom_count += 1
                elif name == "warn":
                    sev = "WARNING"
                    detail = f"ASP warning: {check_id}({arg1}, {arg2}){extra_msg}"
                    if (check_id, tgt) in allowlist or (check_id, arg1) in allowlist:
                        reason = allowlist.get((check_id, tgt)) or allowlist.get((check_id, arg1), "")
                        sev = "INFO"
                        detail = f"Allowlisted ({reason}): {check_id}({arg1}, {arg2})"
                    findings.append(Finding(
                        check=check_id,
                        severity=sev,
                        target=tgt,
                        detail=detail,
                    ))
                elif name == "info":
                    findings.append(Finding(
                        check=check_id,
                        severity="INFO",
                        target=tgt,
                        detail=f"ASP info: {check_id}({arg1}, {arg2}){extra_msg}",
                    ))
            break

    # Extract Minimal Unsatisfiable Subsets (MUS) when hard constraints fail
    mus_list: list[list[str]] = []
    hard_program = full_program + "\n:- err(C, A, B).\n"
    ap = AssumptionPreprocessor(
        filters={
            FilterSignature("type", 3),
            FilterSignature("relates", 2),
            FilterSignature("plays", 3),
            FilterSignature("sub", 2),
            FilterSignature("overrides", 3),
            FilterSignature("owns", 6),
        }
    )
    ap.process(hard_program)
    ap.control.ground([("base", [])])
    solve_res = ap.control.solve(assumptions=list(ap.assumptions))
    mus_error: str | None = None
    if solve_res.unsatisfiable:
        try:
            sc = SubsetComputer(ap.control, ap.assumptions)
            mus_subset = sc.mus(timeout=10.0)
            atoms = sorted(str(sym) for sym, sign in mus_subset if sign)
            if atoms:
                mus_list.append(atoms)
        except Exception as exc:  # noqa: BLE001 -- preserve findings even if MUS fails
            mus_error = f"{type(exc).__name__}: {exc}"

    stats: dict[str, Any] = {
        "types_encoded": len(schema.types),
        "custom_rules_loaded": bool(custom_cfg["compiled_rules"]),
        "hard_constraints_unsat": bool(solve_res.unsatisfiable),
        "mus_count": len(mus_list),
        "findings_count": len(findings),
    }
    if custom_count:
        stats["custom_rule_errors"] = custom_count
    if mus_error is not None:
        stats["mus_error"] = mus_error

    return LayerResult(
        id="layer3a",
        name="Layer 3a: Closed-World ASP & MUS",
        tool="Clingo + clingexplaid",
        stats=stats,
        findings=findings,
        extra={"mus": mus_list},
    )
