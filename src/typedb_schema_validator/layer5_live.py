"""Layer 5 Validator (Optional Live): Disposable TypeDB 3.x Verification (Docker / Native / External)."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

import yaml

from typedb_schema_validator.layer1_syntax import split_tql_blocks
from typedb_schema_validator.layer4_dfa_graph import generate_regex_samples
from typedb_schema_validator.models import Finding, LayerResult, TypeSchema, parse_card, parse_range
from typedb_schema_validator.prerequisites import check_docker

FORBIDDEN_PORTS = frozenset({1728, 1729, 1730, 1731, 1732})
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 1799
DEFAULT_TYPEDB_VERSION = "3.14.1"
TEMP_DB_NAME = "typeql_val_tmp"

ERROR_CODE_RE = re.compile(r"\[[A-Z]{2,5}\d+\]")
DIAGNOSTIC_LINE_RE = re.compile(r"^\s*(\[[A-Z]{2,5}\d+\]|Caused:\s*\[[A-Z]{2,5}\d+\]|-\s+[a-zA-Z0-9_-]+:\s*\[)")


def validate_port(port: int) -> None:
    """Validate that ``port`` is an allowed non-reserved TCP port (forbidding 1728-1732)."""
    if port in FORBIDDEN_PORTS or not (1024 <= port <= 65535):
        raise ValueError(
            f"Refusing TypeDB port {port}: ports 1728-1732 are reserved and forbidden, "
            f"and port must be in range 1024..65535."
        )


def validate_typedb_version(version: str) -> str:
    """Validate that ``version`` targets TypeDB 3.x."""
    v = version.strip()
    if not v or not v.startswith("3."):
        raise ValueError(f"Unsupported TypeDB version {version!r}: only TypeDB 3.x versions (3.*) are supported.")
    return v


def extract_error_codes(text: str) -> list[str]:
    """Return unique TypeDB error codes such as ``[INF11]`` in appearance order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for code in ERROR_CODE_RE.findall(text):
        if code not in seen:
            seen.add(code)
            ordered.append(code)
    return ordered


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def strip_query_echo(message: str, query: str) -> str:
    """Remove echoed query lines and ``Near L:C ----- ... -----`` blocks from TypeDB errors."""
    if not message:
        return ""

    echo_fragments: set[str] = set()
    for raw_ln in query.splitlines():
        nln = _norm_ws(raw_ln)
        if len(nln) >= 6 and nln not in ("insert", "match"):
            echo_fragments.add(nln)
        for part in re.split(r"[,;]", nln):
            np = _norm_ws(part)
            if len(np) >= 8:
                echo_fragments.add(np)

    text = re.sub(
        r"(?:\|\s*)?Near\s+\d+:\d+\s*\|\s*-{3,}.*?-{3,}",
        "",
        message,
        flags=re.DOTALL,
    )

    kept_lines: list[str] = []
    in_near_box = False

    for raw_line in text.splitlines():
        st = raw_line.strip()
        if re.match(r"^Near\s+\d+:\d+$", st):
            continue
        if st == "-----":
            in_near_box = not in_near_box
            continue
        if in_near_box:
            continue
        if DIAGNOSTIC_LINE_RE.match(raw_line):
            kept_lines.append(raw_line)
            continue
        if st.startswith("-->") or re.fullmatch(r"\^+", st):
            continue
        norm_line = _norm_ws(st)
        if norm_line and (
            norm_line in echo_fragments
            or any(len(frag) >= 12 and frag in norm_line for frag in echo_fragments)
        ):
            continue
        kept_lines.append(raw_line)

    return "\n".join(ln for ln in kept_lines if ln.strip()).strip()


def _format_tql_literal(val: Any, value_type: str | None = None) -> str:
    vt = (value_type or "").lower()
    if isinstance(val, bool) or vt == "boolean":
        if isinstance(val, bool):
            return "true" if val else "false"
        return "true" if str(val).lower() == "true" else "false"
    if vt == "decimal":
        s = str(val)
        return s if s.endswith("dec") else f"{s}dec"
    if vt in ("date", "datetime", "datetime-tz", "duration"):
        return str(val)
    if isinstance(val, (int, float)) or vt in ("integer", "long", "double"):
        return str(val)
    esc = str(val).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{esc}"'


def _pick_attr_value(
    schema: TypeSchema,
    attr: str,
    idx: int,
    *,
    owns_meta: dict[str, Any] | None = None,
    is_key_or_unique: bool = False,
    regex_pool_cache: dict[str, list[str]] | None = None,
    used_unique_values: dict[str, set[str]] | None = None,
) -> Any:
    info = schema.types.get(attr, {})
    vt = (info.get("value_type") or "string").lower()
    meta = owns_meta or {}

    vals = meta.get("values") or info.get("values")
    if vals:
        return vals[idx % len(vals)]

    rx = meta.get("regex") or info.get("regex")
    if rx:
        rx_str = str(rx)
        want = 300 if is_key_or_unique else 1
        if regex_pool_cache is not None and rx_str in regex_pool_cache and len(regex_pool_cache[rx_str]) >= want:
            samples = regex_pool_cache[rx_str]
        else:
            samples, _, _ = generate_regex_samples(rx_str, count_valid=want, max_search=max(5000, want * 40))
            if regex_pool_cache is not None:
                regex_pool_cache[rx_str] = samples
        if samples:
            if is_key_or_unique and used_unique_values is not None:
                used = used_unique_values.setdefault(attr, set())
                for cand in samples:
                    if cand not in used:
                        used.add(cand)
                        return cand
            return samples[idx % len(samples)]

    rng = meta.get("range") or info.get("range_val")
    if rng:
        lo_s, hi_s = parse_range(str(rng))
        if vt in ("integer", "long"):
            lo_v = int(lo_s) if lo_s is not None else 1
            hi_v = int(hi_s) if hi_s is not None else lo_v + 100
            span = max(1, hi_v - lo_v + 1)
            return lo_v + (idx % span)
        if vt in ("double", "decimal"):
            lo_v = float(lo_s) if lo_s is not None else 0.0
            hi_v = float(hi_s) if hi_s is not None else lo_v + 100.0
            val = lo_v + min(idx * 0.1, max(0.0, hi_v - lo_v))
            return round(val, 4)
        if lo_s is not None:
            return lo_s
        if hi_s is not None:
            return hi_s

    if vt == "boolean":
        return (idx % 2) == 0
    if vt in ("integer", "long"):
        return idx
    if vt == "double":
        return float(idx) + 0.5
    if vt == "decimal":
        return f"{idx}.5dec"
    if vt == "date":
        day = 1 + (idx % 28)
        return f"2026-01-{day:02d}"
    if vt == "datetime":
        sec = idx % 60
        return f"2026-01-01T00:00:{sec:02d}"
    if vt == "datetime-tz":
        sec = idx % 60
        return f"2026-01-01T00:00:{sec:02d}Z"
    if vt == "duration":
        return f"P{max(1, idx)}D"
    return f"val_{attr}_{idx}"


def _resolve_concrete_owned_attr(schema: TypeSchema, type_name: str, attr: str) -> str | None:
    """Resolve an owned attribute to itself if concrete, or a concrete subtype if ``@abstract``."""
    info = schema.types.get(attr, {})
    if not info.get("abstract", False):
        return attr
    concr = sorted(schema.concrete_subtypes_of(attr))
    if not concr:
        return None
    eff_owned = schema.effective_owns_map(type_name)
    for cand in concr:
        if cand in eff_owned:
            return cand
    return concr[0]


def build_entity_insert_query(
    schema: TypeSchema,
    entity_type: str,
    idx: int,
    attr_overrides: dict[str, Any] | None = None,
    *,
    regex_pool_cache: dict[str, list[str]] | None = None,
    used_unique_values: dict[str, set[str]] | None = None,
) -> tuple[str, dict[str, str]]:
    """Build an ``insert`` TypeQL 3 query for one concrete entity type and return ``(query, key_info)``."""
    overrides = dict(attr_overrides or {})
    eff_owns = schema.effective_owns_map(entity_type)
    mand = schema.effective_mandatory_owns(entity_type)

    attr_vals: dict[str, Any] = {}
    resolved_mand_keys: list[tuple[str, bool]] = []
    for raw_attr, meta in mand:
        attr = _resolve_concrete_owned_attr(schema, entity_type, raw_attr)
        if attr is None:
            continue
        is_ku = bool(meta.get("key")) or bool(meta.get("unique"))
        resolved_mand_keys.append((attr, is_ku))
        if attr in overrides:
            attr_vals[attr] = overrides[attr]
        elif raw_attr in overrides:
            attr_vals[attr] = overrides[raw_attr]
        elif attr not in attr_vals:
            eff_meta = eff_owns.get(attr, meta)
            attr_vals[attr] = _pick_attr_value(
                schema,
                attr,
                idx,
                owns_meta=eff_meta,
                is_key_or_unique=is_ku,
                regex_pool_cache=regex_pool_cache,
                used_unique_values=used_unique_values,
            )

    # If no key/unique exists among mandatory owns, include an optional @unique attribute if present
    # so seeded instances can be matched unambiguously.
    has_ku = any(is_ku for _, is_ku in resolved_mand_keys)
    if not has_ku:
        for raw_attr, meta in sorted(eff_owns.items()):
            if bool(meta.get("unique")):
                attr = _resolve_concrete_owned_attr(schema, entity_type, raw_attr)
                if attr is None or attr in attr_vals:
                    continue
                attr_vals[attr] = overrides.get(
                    attr,
                    _pick_attr_value(
                        schema,
                        attr,
                        idx,
                        owns_meta=eff_owns.get(attr, meta),
                        is_key_or_unique=True,
                        regex_pool_cache=regex_pool_cache,
                        used_unique_values=used_unique_values,
                    ),
                )
                resolved_mand_keys.append((attr, True))
                break

    for k, v in overrides.items():
        rk = _resolve_concrete_owned_attr(schema, entity_type, k)
        if rk is not None and rk not in attr_vals:
            attr_vals[rk] = v

    var = f"$e{idx}"
    clauses = [f"{var} isa {entity_type}"] + [
        f"has {a} {_format_tql_literal(v, schema.types.get(a, {}).get('value_type'))}"
        for a, v in sorted(attr_vals.items())
    ]

    key_attr = next(
        (a for a, is_ku in resolved_mand_keys if is_ku),
        resolved_mand_keys[0][0] if resolved_mand_keys else "",
    )
    key_info = (
        {
            "type": entity_type,
            "key_attr": key_attr,
            "key_lit": _format_tql_literal(attr_vals[key_attr], schema.types.get(key_attr, {}).get("value_type")),
        }
        if key_attr
        else {"type": entity_type, "key_attr": "", "key_lit": ""}
    )
    return "insert\n  " + ",\n    ".join(clauses) + ";\n", key_info


def _effective_mandatory_plays(schema: TypeSchema, type_name: str) -> list[tuple[str, str, int]]:
    """Return sorted ``[(rel, role, min_card)]`` for mandatory ``plays`` (``card_lo >= 1``) on ``type_name``."""
    by_pair: dict[tuple[str, str], str | None] = {}
    plays_by_type: dict[str, list[tuple[str, str, str | None]]] = defaultdict(list)
    for player, rel, role, card_s in schema.plays_cards:
        plays_by_type[player].append((rel, role, card_s))
    for anc in reversed(schema.ancestors(type_name)):
        for rel, role, card_s in plays_by_type.get(anc, []):
            if card_s is not None or (rel, role) not in by_pair:
                by_pair[(rel, role)] = card_s
    out: list[tuple[str, str, int]] = []
    for (rel, role), cs in sorted(by_pair.items()):
        lo, _ = parse_card(cs)
        if lo >= 1:
            out.append((rel, role, lo))
    return out


def _effective_plays_max_card(
    schema: TypeSchema,
    player_type: str,
    rel_type: str,
    role_name: str,
) -> int | None:
    """Return the strictest finite upper ``plays @card(..hi)`` bound for ``player_type`` playing ``rel_type:role_name``."""
    role_chain: set[tuple[str, str]] = set()
    cur_role: str | None = role_name
    visited: set[tuple[str, str]] = set()
    for anc in schema.ancestors(rel_type):
        if cur_role is None or (anc, cur_role) in visited:
            break
        visited.add((anc, cur_role))
        role_chain.add((anc, cur_role))
        rel_roles = schema.relates.get(anc, {})
        if cur_role in rel_roles and rel_roles[cur_role]:
            cur_role = rel_roles[cur_role]

    player_ancs = set(schema.ancestors(player_type))
    finite_his: list[int] = []
    for p, rl, ro, card_s in schema.plays_cards:
        if p in player_ancs and (rl, ro) in role_chain:
            _, hi = parse_card(card_s)
            if hi is not None:
                finite_his.append(hi)
    return min(finite_his) if finite_his else None


def _pick_concrete_rel_for_role(schema: TypeSchema, rel_name: str, role_name: str) -> tuple[str, str] | None:
    """Resolve ``(rel_name, role_name)`` to a concrete ``(concrete_rel, effective_role)``."""
    candidates = sorted(schema.concrete_subtypes_of(rel_name))
    for crel in candidates:
        eff = schema.effective_roles(crel)
        if role_name in eff:
            return crel, role_name
        for erole, (_decl, ov) in eff.items():
            if ov == role_name:
                return crel, erole
    return None


def build_entity_with_mandatory_plays_query(
    schema: TypeSchema,
    entity_type: str,
    idx: int,
    seeded_registry: dict[str, list[dict[str, str]]],
    *,
    attr_overrides: dict[str, Any] | None = None,
    regex_pool_cache: dict[str, list[str]] | None = None,
    used_unique_values: dict[str, set[str]] | None = None,
    co_created_rels: list[tuple[str, dict[str, str]]] | None = None,
) -> tuple[str, dict[str, str]] | None:
    """Build an atomic ``match ... insert`` query for an entity with mandatory ``plays @card(1..)``."""
    mand_plays = _effective_mandatory_plays(schema, entity_type)
    ent_query, key_info = build_entity_insert_query(
        schema,
        entity_type,
        idx,
        attr_overrides=attr_overrides,
        regex_pool_cache=regex_pool_cache,
        used_unique_values=used_unique_values,
    )
    if not mand_plays:
        return ent_query, key_info

    # Extract entity insert body (strip leading "insert\n  " and trailing ";\n")
    ent_body = ent_query.strip()
    if ent_body.startswith("insert"):
        ent_body = ent_body[len("insert"):].strip()
    if ent_body.endswith(";"):
        ent_body = ent_body[:-1].strip()
    ent_var = f"$e{idx}"

    decl_players: dict[tuple[str, str], set[str]] = {}
    for p, rl, ro in schema.plays:
        decl_players.setdefault((rl, ro), set()).add(p)

    player_vars: dict[tuple[str, str, str], str] = {}
    match_lines: list[str] = []
    insert_stmts: list[str] = [f"  {ent_body};"]
    bare_vars_by_role_type: dict[tuple[str, str], list[str]] = defaultdict(list)
    bare_counter = 0
    rel_seq = idx * 100

    for req_rel, req_role, req_lo in mand_plays:
        resolved = _pick_concrete_rel_for_role(schema, req_rel, req_role)
        if resolved is None:
            return None
        crel, eff_req_role = resolved
        eff = schema.effective_roles(crel)

        for _copy_i in range(req_lo):
            rel_seq += 1
            role_tuples: list[str] = [f"{eff_req_role}: {ent_var}"]
            for other_role, (decl_rel, _ov) in eff.items():
                if other_role == eff_req_role:
                    continue
                other_lo, _ = schema.effective_role_card(crel, other_role)
                if other_lo < 1:
                    continue

                p_roots: set[str] = set()
                for anc in schema.ancestors(crel):
                    p_roots |= decl_players.get((anc, other_role), set())
                    if anc == decl_rel:
                        break
                concr_p: set[str] = set()
                for pr in p_roots:
                    concr_p |= schema.concrete_subtypes_of(pr)

                seeded_choices: list[dict[str, str]] = []
                for p in sorted(concr_p):
                    seeded_choices.extend(seeded_registry.get(p, []))

                if not seeded_choices:
                    if entity_type in concr_p and other_lo == 1:
                        role_tuples.append(f"{other_role}: {ent_var}")
                        continue
                    return None

                for k_i in range(other_lo):
                    pinfo = seeded_choices[k_i % len(seeded_choices)]
                    ptype = pinfo["type"]
                    kattr = pinfo.get("key_attr", "")
                    klit = pinfo.get("key_lit", "")
                    if kattr:
                        pkey = (ptype, kattr, klit)
                        if pkey not in player_vars:
                            vname = f"$mp{len(player_vars) + 1}"
                            player_vars[pkey] = vname
                            match_lines.append(f"  {vname} isa {ptype}, has {kattr} {klit};")
                        role_tuples.append(f"{other_role}: {player_vars[pkey]}")
                    else:
                        existing_for_role = bare_vars_by_role_type[(other_role, ptype)]
                        reuse_other = (
                            not existing_for_role
                            and len(seeded_registry.get(ptype, [])) <= 1
                            and (ptype, "__bare__", "1") in player_vars
                        )
                        if reuse_other:
                            vname = player_vars[(ptype, "__bare__", "1")]
                            bare_vars_by_role_type[(other_role, ptype)].append(vname)
                            role_tuples.append(f"{other_role}: {vname}")
                        else:
                            bare_counter += 1
                            pkey = (ptype, "__bare__", str(bare_counter))
                            vname = f"$mp{len(player_vars) + 1}"
                            player_vars[pkey] = vname
                            bare_vars_by_role_type[(other_role, ptype)].append(vname)
                            match_lines.append(f"  {vname} isa {ptype};")
                            role_tuples.append(f"{other_role}: {vname}")

            rel_mand = schema.effective_mandatory_owns(crel)
            rel_eff_owns = schema.effective_owns_map(crel)
            rel_attrs: dict[str, Any] = {}
            rel_key_candidates: list[tuple[str, bool]] = []
            for raw_attr, meta in rel_mand:
                attr = _resolve_concrete_owned_attr(schema, crel, raw_attr)
                if attr is None:
                    continue
                is_ku = bool(meta.get("key")) or bool(meta.get("unique"))
                rel_key_candidates.append((attr, is_ku))
                if attr not in rel_attrs:
                    rel_attrs[attr] = _pick_attr_value(
                        schema,
                        attr,
                        rel_seq,
                        owns_meta=rel_eff_owns.get(attr, meta),
                        is_key_or_unique=is_ku,
                        regex_pool_cache=regex_pool_cache,
                        used_unique_values=used_unique_values,
                    )
            rel_head = f"({', '.join(role_tuples)}) isa {crel}"
            has_clauses = [
                f"has {a} {_format_tql_literal(v, schema.types.get(a, {}).get('value_type'))}"
                for a, v in sorted(rel_attrs.items())
            ]
            insert_stmts.append("  " + ",\n    ".join([rel_head] + has_clauses) + ";")
            if co_created_rels is not None:
                rk_attr = next((a for a, is_ku in rel_key_candidates if is_ku), "")
                rk_info = (
                    {
                        "type": crel,
                        "key_attr": rk_attr,
                        "key_lit": _format_tql_literal(
                            rel_attrs[rk_attr], schema.types.get(rk_attr, {}).get("value_type")
                        ),
                    }
                    if rk_attr
                    else {"type": crel, "key_attr": "", "key_lit": ""}
                )
                co_created_rels.append((crel, rk_info))

    for (_role, _ptype), bvars in bare_vars_by_role_type.items():
        for i_b in range(len(bvars)):
            for j_b in range(i_b + 1, len(bvars)):
                match_lines.append(f"  not {{ {bvars[i_b]} is {bvars[j_b]}; }};")
    if bare_counter > 0:
        match_lines.append("  limit 1;")

    query = ("match\n" + "\n".join(match_lines) + "\n" if match_lines else "") + "insert\n" + "\n".join(insert_stmts) + "\n"
    return query, key_info


def _select_relation_role_players(
    schema: TypeSchema,
    rel_type: str,
    seeded_registry: dict[str, list[dict[str, str]]],
    *,
    auxiliary_roles: Iterable[str] | None = None,
) -> list[tuple[str, dict[str, str]]] | None:
    """Select ``[(role, seeded_player_info)]`` required to instantiate one concrete ``rel_type``."""
    aux = frozenset(auxiliary_roles or ())
    eff = schema.effective_roles(rel_type)
    if not eff:
        return None

    decl_players: dict[tuple[str, str], set[str]] = {}
    for p, rl, ro in schema.plays:
        decl_players.setdefault((rl, ro), set()).add(p)

    role_candidates: list[tuple[str, int, list[dict[str, str]], list[tuple[str, str, int, int | None]]]] = []
    for role, (decl_rel, _ov) in eff.items():
        chain = schema.ancestor_role_card_chain(rel_type, role)
        # Direct/most-specific card belongs only to this role if declared on rel_type itself;
        # ancestor cards may be shared across sibling sub-roles overriding the same parent role.
        direct_lo = chain[0][2] if (chain and chain[0][0] == rel_type and chain[0][1] == role) else 0
        p_roots: set[str] = set()
        for anc in schema.ancestors(rel_type):
            p_roots |= decl_players.get((anc, role), set())
            if anc == decl_rel:
                break
        concr_p: set[str] = set()
        for pr in p_roots:
            concr_p |= schema.concrete_subtypes_of(pr)

        seeded_choices: list[dict[str, str]] = []
        for p in sorted(concr_p):
            seeded_choices.extend(seeded_registry.get(p, []))
        role_candidates.append((role, direct_lo, seeded_choices, chain))

    # Compute ancestor role-group minimum requirements (e.g. parent + child -> family:relative @card(2))
    anc_groups: dict[tuple[str, str], tuple[int, list[tuple[str, list[dict[str, str]]]]]] = {}
    for role, _direct_lo, choices, chain in role_candidates:
        for anc_rel, anc_role, anc_lo, _anc_hi in chain:
            if anc_lo >= 1 and not (anc_rel == rel_type and anc_role == role):
                grp_key = (anc_rel, anc_role)
                if grp_key not in anc_groups:
                    anc_groups[grp_key] = (anc_lo, [])
                anc_groups[grp_key][1].append((role, choices))

    role_counts: dict[str, int] = {r: direct_lo for r, direct_lo, _, _ in role_candidates}

    for (_anc_rel, _anc_role), (anc_lo, members) in anc_groups.items():
        current_sum = sum(role_counts[r] for r, _ in members)
        if current_sum >= anc_lo:
            continue
        playable_members = [(r, ch) for r, ch in members if ch]
        if not playable_members:
            return None
        needed = anc_lo - current_sum
        for idx_m in range(needed):
            r_pick, _ = playable_members[idx_m % len(playable_members)]
            role_counts[r_pick] += 1

    chosen_roles: list[tuple[str, dict[str, str]]] = []
    if any(cnt >= 1 for cnt in role_counts.values()):
        for role, _direct_lo, choices, _chain in role_candidates:
            cnt = role_counts[role]
            if cnt >= 1:
                if not choices:
                    return None
                for k_i in range(cnt):
                    chosen_roles.append((role, choices[k_i % len(choices)]))
    else:
        for role, _direct_lo, choices, _chain in role_candidates:
            if role in aux:
                continue
            if choices:
                chosen_roles.append((role, choices[0]))
            if len(chosen_roles) >= 2:
                break
        if not chosen_roles:
            for role, _direct_lo, choices, _chain in role_candidates:
                if choices:
                    chosen_roles.append((role, choices[0]))
                    break
        if not chosen_roles:
            return None

    return chosen_roles


def build_relation_insert_query(
    schema: TypeSchema,
    rel_type: str,
    idx: int,
    seeded_registry: dict[str, list[dict[str, str]]],
    attr_overrides: dict[str, Any] | None = None,
    *,
    auxiliary_roles: Iterable[str] | None = None,
    regex_pool_cache: dict[str, list[str]] | None = None,
    used_unique_values: dict[str, set[str]] | None = None,
) -> tuple[str, dict[str, str]] | None:
    """Build a ``match ... insert`` TypeQL 3 query for one concrete relation using seeded players."""
    chosen_roles = _select_relation_role_players(
        schema,
        rel_type,
        seeded_registry,
        auxiliary_roles=auxiliary_roles,
    )
    if chosen_roles is None:
        return None

    overrides = dict(attr_overrides or {})
    rel_eff_owns = schema.effective_owns_map(rel_type)
    mand = schema.effective_mandatory_owns(rel_type)
    attr_vals: dict[str, Any] = {}
    rel_key_candidates: list[tuple[str, bool]] = []
    for raw_attr, meta in mand:
        attr = _resolve_concrete_owned_attr(schema, rel_type, raw_attr)
        if attr is None:
            continue
        is_ku = bool(meta.get("key")) or bool(meta.get("unique"))
        rel_key_candidates.append((attr, is_ku))
        if attr in overrides:
            attr_vals[attr] = overrides[attr]
        elif raw_attr in overrides:
            attr_vals[attr] = overrides[raw_attr]
        elif attr not in attr_vals:
            attr_vals[attr] = _pick_attr_value(
                schema,
                attr,
                idx,
                owns_meta=rel_eff_owns.get(attr, meta),
                is_key_or_unique=is_ku,
                regex_pool_cache=regex_pool_cache,
                used_unique_values=used_unique_values,
            )
    for k, v in overrides.items():
        rk = _resolve_concrete_owned_attr(schema, rel_type, k)
        if rk is not None and rk not in attr_vals:
            attr_vals[rk] = v

    player_vars: dict[tuple[str, str, str], str] = {}
    match_lines: list[str] = []
    role_tuples: list[str] = []
    bare_vars_by_role_type: dict[tuple[str, str], list[str]] = defaultdict(list)
    bare_counter = 0

    for role, pinfo in chosen_roles:
        ptype = pinfo["type"]
        kattr = pinfo.get("key_attr", "")
        klit = pinfo.get("key_lit", "")
        if kattr:
            pkey = (ptype, kattr, klit)
            if pkey not in player_vars:
                vname = f"$p{len(player_vars) + 1}"
                player_vars[pkey] = vname
                match_lines.append(f"  {vname} isa {ptype}, has {kattr} {klit};")
            role_tuples.append(f"{role}: {player_vars[pkey]}")
        else:
            # Reuse the same bare variable across different single-slot roles when only 1 copy exists,
            # or allocate distinct variables with `not { $a is $b; }` when the same role needs >= 2.
            existing_for_role = bare_vars_by_role_type[(role, ptype)]
            reuse_other_role = (
                not existing_for_role
                and len(seeded_registry.get(ptype, [])) <= 1
                and (ptype, "__bare__", "1") in player_vars
            )
            if reuse_other_role:
                vname = player_vars[(ptype, "__bare__", "1")]
                bare_vars_by_role_type[(role, ptype)].append(vname)
                role_tuples.append(f"{role}: {vname}")
            else:
                bare_counter += 1
                pkey = (ptype, "__bare__", str(bare_counter))
                vname = f"$p{len(player_vars) + 1}"
                player_vars[pkey] = vname
                bare_vars_by_role_type[(role, ptype)].append(vname)
                match_lines.append(f"  {vname} isa {ptype};")
                role_tuples.append(f"{role}: {vname}")

    for (_role, _ptype), bvars in bare_vars_by_role_type.items():
        for i_b in range(len(bvars)):
            for j_b in range(i_b + 1, len(bvars)):
                match_lines.append(f"  not {{ {bvars[i_b]} is {bvars[j_b]}; }};")
    if bare_counter > 0:
        match_lines.append("  limit 1;")

    rel_head = f"({', '.join(role_tuples)}) isa {rel_type}"
    has_clauses = [
        f"has {a} {_format_tql_literal(v, schema.types.get(a, {}).get('value_type'))}"
        for a, v in sorted(attr_vals.items())
    ]
    insert_stmt = "  " + ",\n    ".join([rel_head] + has_clauses) + ";"
    query = "match\n" + "\n".join(match_lines) + "\ninsert\n" + insert_stmt + "\n"

    key_attr = next((a for a, is_ku in rel_key_candidates if is_ku), "")
    key_info = (
        {
            "type": rel_type,
            "key_attr": key_attr,
            "key_lit": _format_tql_literal(attr_vals[key_attr], schema.types.get(key_attr, {}).get("value_type")),
        }
        if key_attr
        else {"type": rel_type, "key_attr": "", "key_lit": ""}
    )
    return query, key_info


def _seed_fresh_players_for_relation_probe(
    schema: TypeSchema,
    rel_type: str,
    seeded_registry: dict[str, list[dict[str, str]]],
    driver: Any,
    db_name: str,
    transaction_type_enum: Any,
    seed_seq_ref: list[int],
    *,
    auxiliary_roles: Iterable[str] | None = None,
    regex_pool_cache: dict[str, list[str]] | None = None,
    used_unique_values: dict[str, set[str]] | None = None,
) -> dict[str, list[dict[str, str]]]:
    """Seed fresh player instances for roles bounded by a finite ``plays @card(..hi)``."""
    chosen_roles = _select_relation_role_players(
        schema,
        rel_type,
        seeded_registry,
        auxiliary_roles=auxiliary_roles,
    )
    if not chosen_roles:
        return seeded_registry

    need_by_type: dict[str, int] = defaultdict(int)
    for role, pinfo in chosen_roles:
        ptype = pinfo["type"]
        if _effective_plays_max_card(schema, ptype, rel_type, role) is not None:
            need_by_type[ptype] += 1

    if not need_by_type:
        return seeded_registry

    probe_reg = dict(seeded_registry)
    for ptype, count in sorted(need_by_type.items()):
        pkind = schema.types.get(ptype, {}).get("kind")
        if pkind == "entity":
            if rel_type in {r for r, _, _ in _effective_mandatory_plays(schema, ptype)}:
                continue
            fresh_infos: list[dict[str, str]] = []
            for _ in range(count):
                seed_seq_ref[0] += 1
                built_e = build_entity_with_mandatory_plays_query(
                    schema,
                    ptype,
                    seed_seq_ref[0],
                    seeded_registry,
                    regex_pool_cache=regex_pool_cache,
                    used_unique_values=used_unique_values,
                )
                if built_e is None:
                    break
                eq_fresh, ek_fresh = built_e
                st_f, _ = _try_write_probe(driver, db_name, eq_fresh, transaction_type_enum)
                if st_f != "OK":
                    break
                fresh_infos.append(ek_fresh)
            if len(fresh_infos) == count:
                probe_reg[ptype] = fresh_infos
        elif pkind == "relation":
            fresh_infos = []
            for _ in range(count):
                seed_seq_ref[0] += 1
                built_r = build_relation_insert_query(
                    schema,
                    ptype,
                    seed_seq_ref[0],
                    seeded_registry,
                    auxiliary_roles=auxiliary_roles,
                    regex_pool_cache=regex_pool_cache,
                    used_unique_values=used_unique_values,
                )
                if built_r is None:
                    break
                rq_fresh, rk_fresh = built_r
                st_f, _ = _try_write_probe(driver, db_name, rq_fresh, transaction_type_enum)
                if st_f != "OK":
                    break
                fresh_infos.append(rk_fresh)
            if len(fresh_infos) == count:
                probe_reg[ptype] = fresh_infos

    return probe_reg


def load_probes_config(path: str | Path) -> dict[str, Any]:
    """Load user-defined negative probes and optional setup queries from YAML."""
    p = Path(path)
    if not p.exists():
        raise ValueError(f"Probes YAML file does not exist: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"Probes YAML must be a mapping at top level: {p}")

    setup_queries = [str(q) for q in (raw.get("setup_queries") or [])]
    probes: list[dict[str, str]] = []
    for idx, item in enumerate(raw.get("negative_probes") or []):
        if not isinstance(item, dict):
            raise ValueError(f"negative_probes[{idx}] must be a mapping in {p}")
        for req in ("name", "expected_pattern", "twin_query", "neg_query"):
            if not item.get(req):
                raise ValueError(f"negative_probes[{idx}] missing required field {req!r} in {p}")
        probes.append({
            "name": str(item["name"]),
            "expected_code": str(item.get("expected_code") or ""),
            "expected_pattern": str(item["expected_pattern"]),
            "twin_query": str(item["twin_query"]),
            "neg_query": str(item["neg_query"]),
        })
    return {"setup_queries": setup_queries, "negative_probes": probes}


def evaluate_negative_probe(
    name: str,
    twin_res: tuple[str, str],
    neg_res: tuple[str, str],
    expected_pattern: str,
    *,
    query: str = "",
    expected_code: str = "",
) -> tuple[bool, Finding | None, dict[str, Any]]:
    """Evaluate a paired positive-twin + negative probe after stripping query echoes."""
    twin_status, twin_msg = twin_res
    neg_status, neg_msg = neg_res
    clean_msg = strip_query_echo(neg_msg, query) if neg_status == "EXCEPTION" else neg_msg
    has_echo = neg_status == "EXCEPTION" and _norm_ws(clean_msg) != _norm_ws(neg_msg)
    codes = extract_error_codes(clean_msg) if neg_status == "EXCEPTION" else []
    flat_300 = _norm_ws(neg_msg)[:300]

    row: dict[str, Any] = {
        "name": name,
        "expected_code": expected_code or (codes[0] if codes else "-"),
        "measured_codes": ", ".join(codes) if codes else "none",
        "has_query_echo": "Yes" if has_echo else "No",
        "expected_pattern": expected_pattern,
        "actual_message_300": flat_300,
        "twin_result": f"{twin_status} ({_norm_ws(twin_msg)[:80]})" if twin_status != "OK" else "OK",
        "verdict": "",
    }

    if twin_status != "OK":
        row["verdict"] = "INVALID (twin failed)"
        return False, Finding(
            check="live_negative_probe_invalid_twin",
            severity="ERROR",
            target=name,
            detail=f"Positive twin query failed ({twin_status}): {_norm_ws(twin_msg)[:300]}",
        ), row

    if neg_status == "NO_MATCH":
        row["verdict"] = "ERROR (0 rows matched)"
        return False, Finding(
            check="live_negative_probe_precondition_failed",
            severity="ERROR",
            target=name,
            detail=f"Negative probe precondition matched 0 rows: {neg_msg}",
        ), row

    if neg_status == "OK":
        row["verdict"] = "NOT REJECTED"
        return False, Finding(
            check="live_negative_probe_unexpectedly_accepted",
            severity="ERROR",
            target=name,
            detail="Invalid negative probe query was unexpectedly accepted by TypeDB.",
        ), row

    if not codes:
        row["verdict"] = "REJECTED WITHOUT ERROR CODE"
        return False, Finding(
            check="live_negative_probe_no_error_code",
            severity="WARNING",
            target=name,
            detail=f"Negative probe rejected without TypeDB error code: {neg_msg}",
        ), row

    if expected_code and expected_code not in codes:
        row["verdict"] = "REJECTED WITH WRONG CODE"
        return False, Finding(
            check="live_negative_probe_rejected_wrong_reason",
            severity="ERROR",
            target=name,
            detail=(
                f"Expected error code {expected_code}, got {codes} on stripped diagnostic: {clean_msg}"
            ),
        ), row

    if re.search(expected_pattern, clean_msg):
        row["verdict"] = "REJECTED (code + reason matched)"
        return True, None, row

    row["verdict"] = "REJECTED FOR WRONG REASON"
    return False, Finding(
        check="live_negative_probe_rejected_wrong_reason",
        severity="ERROR",
        target=name,
        detail=(
            f"Rejected for unexpected reason (expected /{expected_pattern}/ on stripped diagnostic): "
            f"{clean_msg}"
        ),
    ), row


def _container_name(port: int) -> str:
    return f"typeql_validator_typedb_{port}"


def _start_container(port: int, image_name: str, host: str) -> None:
    validate_port(port)
    cname = _container_name(port)
    subprocess.run(["docker", "rm", "-f", cname], capture_output=True, text=True, check=False)
    res = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            cname,
            "-p",
            f"{host}:{port}:1729",
            image_name,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to start TypeDB Docker container ({image_name}): {res.stderr.strip()}")


def _stop_container(port: int) -> None:
    subprocess.run(["docker", "rm", "-f", _container_name(port)], capture_output=True, text=True, check=False)


def resolve_native_typedb_server_cmd(server_bin: str | Path) -> list[str]:
    """Resolve a TypeDB 3.x directory, wrapper script, or server binary to a launch command.

    Prefers the direct ``server/typedb_server_bin[.exe]`` executable when present so
    terminating the process never leaves orphaned child processes on Windows.
    """
    p = Path(server_bin).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"Native TypeDB server path not found: {p}")

    if p.is_dir():
        for rel in (
            Path("server") / "typedb_server_bin.exe",
            Path("server") / "typedb_server_bin",
            Path("typedb_server_bin.exe"),
            Path("typedb_server_bin"),
        ):
            cand = p / rel
            if cand.is_file():
                return [str(cand)]
        for wrapper in ("typedb.bat", "typedb"):
            cand = p / wrapper
            if cand.is_file():
                return [str(cand), "server"]
        raise FileNotFoundError(f"No TypeDB server executable found inside directory: {p}")

    name_lower = p.name.lower()
    if name_lower in ("typedb.bat", "typedb"):
        for rel in (
            Path("server") / "typedb_server_bin.exe",
            Path("server") / "typedb_server_bin",
        ):
            sibling = p.parent / rel
            if sibling.is_file():
                return [str(sibling)]
        return [str(p), "server"]

    return [str(p)]


def build_native_typedb_args(
    server_bin: str | Path,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    data_dir: str | Path,
    log_dir: str | Path,
    cache_size: str = "64mb",
    write_buffers_limit: str = "32mb",
) -> list[str]:
    """Build low-RAM command-line arguments for a disposable native TypeDB 3.14+ server."""
    validate_port(port)
    return [
        *resolve_native_typedb_server_cmd(server_bin),
        f"--server.listen-address={host}:{port}",
        "--server.http.enabled=false",
        "--server.admin.enabled=false",
        "--diagnostics.monitoring.enabled=false",
        "--diagnostics.reporting.metrics=false",
        "--diagnostics.reporting.errors=false",
        f"--storage.data-directory={Path(data_dir)}",
        f"--logging.directory={Path(log_dir)}",
        f"--storage.rocksdb.cache-size={cache_size}",
        f"--storage.rocksdb.write-buffers-limit={write_buffers_limit}",
    ]


def _start_native_server(
    server_bin: str | Path,
    *,
    host: str,
    port: int,
) -> tuple[subprocess.Popen[str], tempfile.TemporaryDirectory[str]]:
    tmp_dir = tempfile.TemporaryDirectory(prefix=f"tsv_typedb_{port}_")
    root = Path(tmp_dir.name)
    data_dir = root / "data"
    log_dir = root / "logs"
    data_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_native_typedb_args(server_bin, host=host, port=port, data_dir=data_dir, log_dir=log_dir)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return proc, tmp_dir


def _stop_native_server(proc: subprocess.Popen[str], tmp_dir: tempfile.TemporaryDirectory[str]) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    finally:
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        try:
            tmp_dir.cleanup()
        except OSError:
            pass


def _try_write_probe(driver: Any, db: str, query: str, TransactionType: Any) -> tuple[str, str]:
    try:
        with driver.transaction(db, TransactionType.WRITE) as tx:
            rows = list(tx.query(query).resolve().as_concept_rows())
            if not rows:
                return "NO_MATCH", "0 rows matched/inserted"
            tx.commit()
        return "OK", "OK"
    except Exception as exc:  # noqa: BLE001
        raw = str(exc)
        return "EXCEPTION", (raw if raw.strip() else repr(exc))


def _max_role_multiplicity_per_entity(schema: TypeSchema) -> dict[str, int]:
    """Compute max ``@card(lo..)`` any concrete relation demands for a player entity."""
    need: dict[str, int] = defaultdict(lambda: 1)
    decl_players: dict[tuple[str, str], set[str]] = defaultdict(set)
    for p, rl, ro in schema.plays:
        decl_players[(rl, ro)].add(p)
    role_card_map = {(rl, ro): parse_card(cs) for rl, ro, cs in schema.role_cards}

    for rel, info in schema.types.items():
        if info["kind"] != "relation" or info.get("abstract", False):
            continue
        eff = schema.effective_roles(rel)
        for role, (decl_rel, _ov) in eff.items():
            lo = 0
            for a in schema.ancestors(rel):
                if (a, role) in role_card_map:
                    lo = role_card_map[(a, role)][0]
                    break
            if lo < 2:
                continue
            p_roots: set[str] = set()
            for anc in schema.ancestors(rel):
                p_roots |= decl_players.get((anc, role), set())
                if anc == decl_rel:
                    break
            for pr in p_roots:
                for concr in schema.concrete_subtypes_of(pr):
                    if schema.types[concr]["kind"] == "entity":
                        need[concr] = max(need[concr], lo)
    return need


def run_layer5_live(
    schema: TypeSchema,
    *,
    typedb_version: str = DEFAULT_TYPEDB_VERSION,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    manage_docker: bool = True,
    typedb_server_bin: str | Path | None = None,
    probes_path: str | Path | None = None,
    auxiliary_roles: Iterable[str] | None = None,
    new_owns_pairs: list[tuple[str, str]] | None = None,
) -> LayerResult:
    """Run Layer 5 live verification against a disposable TypeDB 3.x server (Docker, native binary, or external)."""
    validate_port(port)
    ver = validate_typedb_version(typedb_version)
    image_name = f"typedb/typedb:{ver}"
    probes_cfg = load_probes_config(probes_path) if probes_path is not None else {"setup_queries": [], "negative_probes": []}

    effective_server_bin = (
        typedb_server_bin if typedb_server_bin is not None else (os.environ.get("TYPEDB_SERVER_BIN") or None)
    )
    if not manage_docker:
        backend = "external"
        tool_label = f"External TypeDB ({host}:{port})"
    elif effective_server_bin is not None:
        backend = "native"
        tool_label = f"Native TypeDB ({host}:{port})"
    else:
        backend = "docker"
        tool_label = f"Docker {image_name} ({host}:{port})"

    if backend == "docker":
        docker_status = check_docker(check_daemon=True)
        if not docker_status.available:
            return LayerResult(
                id="layer5",
                name=f"Layer 5: Live TypeDB {ver}",
                tool=tool_label,
                skipped=True,
                stats={"skipped": True, "reason": docker_status.detail},
                findings=[
                    Finding(
                        check="docker_prerequisite_missing",
                        severity="WARNING",
                        target="docker",
                        detail=(
                            f"Layer 5 (Live TypeDB container) skipped: {docker_status.detail}. "
                            f"{docker_status.install_hint}"
                        ),
                    )
                ],
                extra={"probe_results": []},
            )

    try:
        from typedb.driver import Credentials, DriverOptions, DriverTlsConfig, TransactionType, TypeDB
    except ImportError as exc:
        raise RuntimeError(
            "typedb-driver is required for Layer 5 live verification. "
            "Install with: pip install typedb-schema-validator[live]"
        ) from exc

    def _connect() -> Any:
        opts = DriverOptions(DriverTlsConfig.disabled())
        return TypeDB.driver(f"{host}:{port}", Credentials("admin", "password"), opts)

    def _wait_ready(
        timeout_s: float = 45.0,
        native_proc: subprocess.Popen[str] | None = None,
    ) -> None:
        deadline = time.time() + timeout_s
        last_err: Exception | None = None
        while time.time() < deadline:
            if native_proc is not None and native_proc.poll() is not None:
                err_out = ""
                if native_proc.stderr is not None:
                    err_out = native_proc.stderr.read().strip()
                raise RuntimeError(
                    f"Native TypeDB server exited prematurely (rc={native_proc.returncode}): {err_out}"
                )
            try:
                with _connect() as driver:
                    _ = driver.databases.all()
                    return
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                time.sleep(1.0)
        raise RuntimeError(f"TypeDB server ({backend}) did not become ready on {host}:{port}: {last_err}")

    findings: list[Finding] = []
    probe_results: list[dict[str, Any]] = []
    stats: dict[str, Any] = {
        "server_address": f"{host}:{port}",
        "server_backend": backend,
        "docker_image": image_name if backend == "docker" else backend,
        "typedb_version": ver,
    }

    container_started = False
    native_proc: subprocess.Popen[str] | None = None
    native_tmp: tempfile.TemporaryDirectory[str] | None = None
    try:
        if backend == "docker":
            _start_container(port, image_name, host)
            container_started = True
        elif backend == "native" and effective_server_bin is not None:
            native_proc, native_tmp = _start_native_server(effective_server_bin, host=host, port=port)
        _wait_ready(native_proc=native_proc)

        with _connect() as driver:
            if driver.databases.contains(TEMP_DB_NAME):
                driver.databases.get(TEMP_DB_NAME).delete()
            driver.databases.create(TEMP_DB_NAME)

            # 1. Commit schema files sequentially
            files_committed = 0
            files_failed = 0
            queries_executed = 0
            for sf in schema.files:
                active_blocks: list[tuple[str, int, str]] = []
                for mode, start_line, block_text in split_tql_blocks(sf.content):
                    body_lines = [
                        ln.split("#", 1)[0].strip()
                        for ln in block_text.splitlines()[1:]
                        if ln.split("#", 1)[0].strip()
                    ]
                    if body_lines:
                        active_blocks.append((mode, start_line, block_text))
                if not active_blocks:
                    files_committed += 1
                    continue
                cur_step = active_blocks[0][1]
                cur_mode = active_blocks[0][0]
                try:
                    with driver.transaction(TEMP_DB_NAME, TransactionType.SCHEMA) as tx:
                        for mode, start_line, block_text in active_blocks:
                            cur_step = start_line
                            cur_mode = mode
                            tx.query(block_text).resolve()
                            queries_executed += 1
                        tx.commit()
                    files_committed += 1
                except Exception as exc:  # noqa: BLE001
                    files_failed += 1
                    msg = _norm_ws(str(exc))
                    findings.append(Finding(
                        check="live_schema_file_failed",
                        severity="ERROR",
                        target=f"{sf.path}:{cur_step} ({cur_mode})",
                        detail=(msg or repr(exc))[:320],
                    ))

            stats["live_schema_files_committed"] = f"{files_committed}/{len(schema.files)}"
            stats["live_schema_files_failed"] = files_failed
            stats["live_schema_queries_executed"] = queries_executed

            if files_failed > 0:
                stats["findings_count"] = len(findings)
                return LayerResult(
                    id="layer5",
                    name=f"Layer 5: Live TypeDB {ver}",
                    tool=f"Docker {image_name} ({host}:{port})",
                    stats=stats,
                    findings=findings,
                    extra={"probe_results": probe_results},
                )

            # 2. Live catalog census
            with driver.transaction(TEMP_DB_NAME, TransactionType.READ) as tx:
                live_ents = {
                    row.get("t").get_label()
                    for row in tx.query("match entity $t;").resolve().as_concept_rows()
                }
                live_rels = {
                    row.get("t").get_label()
                    for row in tx.query("match relation $t;").resolve().as_concept_rows()
                }
                live_attrs = {
                    row.get("t").get_label()
                    for row in tx.query("match attribute $t;").resolve().as_concept_rows()
                }

            stats["live_entities"] = len(live_ents)
            stats["live_relations"] = len(live_rels)
            stats["live_attributes"] = len(live_attrs)
            stats["live_total_types"] = len(live_ents) + len(live_rels) + len(live_attrs)

            expected_ents = {k for k, v in schema.types.items() if v["kind"] == "entity"}
            expected_rels = {k for k, v in schema.types.items() if v["kind"] == "relation"}
            expected_attrs = {k for k, v in schema.types.items() if v["kind"] == "attribute"}

            if live_ents != expected_ents or live_rels != expected_rels or live_attrs != expected_attrs:
                findings.append(Finding(
                    check="live_census_mismatch",
                    severity="ERROR",
                    target=f"{len(live_ents)}/{len(live_rels)}/{len(live_attrs)}",
                    detail=(
                        f"Mismatch vs simulated end-state {len(expected_ents)}/{len(expected_rels)}/{len(expected_attrs)}: "
                        f"diff_ent={sorted(live_ents ^ expected_ents)}, "
                        f"diff_rel={sorted(live_rels ^ expected_rels)}, "
                        f"diff_attr={sorted(live_attrs ^ expected_attrs)}"
                    ),
                ))

            # 3. Generic live instantiation of every concrete entity and concrete relation
            concrete_ents = sorted(
                t for t, info in schema.types.items() if info["kind"] == "entity" and not info.get("abstract", False)
            )
            concrete_rels = sorted(
                t for t, info in schema.types.items() if info["kind"] == "relation" and not info.get("abstract", False)
            )
            multiplicity = _max_role_multiplicity_per_entity(schema)
            seeded_registry: dict[str, list[dict[str, str]]] = defaultdict(list)
            regex_pool_cache: dict[str, list[str]] = {}
            used_unique_values: dict[str, set[str]] = {}
            ents_ok = 0
            seed_seq = 1
            remaining_ents = list(concrete_ents)
            co_instantiated_rels: set[str] = set()

            for _epass in range(6):
                if not remaining_ents:
                    break
                next_ents: list[str] = []
                progressed_ent = False
                for etype in remaining_ents:
                    mand_plays = _effective_mandatory_plays(schema, etype)
                    count_to_seed = multiplicity[etype]
                    if not mand_plays:
                        etype_ok = True
                        for _copy in range(count_to_seed):
                            eq, kinfo = build_entity_insert_query(
                                schema,
                                etype,
                                seed_seq,
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                            )
                            seed_seq += 1
                            st_e, msg_e = _try_write_probe(driver, TEMP_DB_NAME, eq, TransactionType)
                            if st_e == "OK":
                                seeded_registry[etype].append(kinfo)
                            else:
                                etype_ok = False
                                findings.append(Finding(
                                    check="live_entity_instantiation_failed",
                                    severity="ERROR",
                                    target=etype,
                                    detail=f"Concrete entity '{etype}' failed live insert ({st_e}): {_norm_ws(msg_e)[:300]}",
                                ))
                                break
                        if etype_ok:
                            ents_ok += 1
                        progressed_ent = True
                    else:
                        # Co-instantiate entity together with its mandatory plays relations
                        built_ent = build_entity_with_mandatory_plays_query(
                            schema,
                            etype,
                            seed_seq,
                            seeded_registry,
                            regex_pool_cache=regex_pool_cache,
                            used_unique_values=used_unique_values,
                        )
                        if built_ent is None:
                            next_ents.append(etype)
                            continue
                        etype_ok = True
                        for _copy in range(count_to_seed):
                            co_rels: list[tuple[str, dict[str, str]]] = []
                            built_copy = build_entity_with_mandatory_plays_query(
                                schema,
                                etype,
                                seed_seq,
                                seeded_registry,
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                                co_created_rels=co_rels,
                            )
                            seed_seq += 1
                            if built_copy is None:
                                etype_ok = False
                                break
                            eq, kinfo = built_copy
                            st_e, msg_e = _try_write_probe(driver, TEMP_DB_NAME, eq, TransactionType)
                            if st_e == "OK":
                                seeded_registry[etype].append(kinfo)
                                for cr_type, cr_kinfo in co_rels:
                                    co_instantiated_rels.add(cr_type)
                                    seeded_registry[cr_type].append(cr_kinfo)
                            else:
                                etype_ok = False
                                findings.append(Finding(
                                    check="live_entity_instantiation_failed",
                                    severity="ERROR",
                                    target=etype,
                                    detail=f"Concrete entity '{etype}' failed live insert ({st_e}): {_norm_ws(msg_e)[:300]}",
                                ))
                                break
                        if etype_ok:
                            ents_ok += 1
                        progressed_ent = True
                remaining_ents = next_ents
                if not progressed_ent:
                    break

            for ungrounded_ent in remaining_ents:
                findings.append(Finding(
                    check="live_entity_instantiation_failed",
                    severity="ERROR",
                    target=ungrounded_ent,
                    detail=f"Concrete entity '{ungrounded_ent}' could not satisfy mandatory plays dependencies.",
                ))
            stats["live_concrete_entities_instantiated"] = f"{ents_ok}/{len(concrete_ents)}"

            rels_ok = len(co_instantiated_rels)
            remaining_rels = [r for r in concrete_rels if r not in co_instantiated_rels]
            rel_seq = 10000
            for _pass in range(6):
                if not remaining_rels:
                    break
                next_round: list[str] = []
                progressed = False
                for rtype in remaining_rels:
                    built = build_relation_insert_query(
                        schema,
                        rtype,
                        rel_seq,
                        seeded_registry,
                        auxiliary_roles=auxiliary_roles,
                        regex_pool_cache=regex_pool_cache,
                        used_unique_values=used_unique_values,
                    )
                    rel_seq += 1
                    if built is None:
                        next_round.append(rtype)
                        continue
                    rq, rkinfo = built
                    st_r, msg_r = _try_write_probe(driver, TEMP_DB_NAME, rq, TransactionType)
                    if st_r == "OK":
                        rels_ok += 1
                        progressed = True
                        seeded_registry[rtype].append(rkinfo)
                    else:
                        findings.append(Finding(
                            check="live_relation_instantiation_failed",
                            severity="ERROR",
                            target=rtype,
                            detail=f"Concrete relation '{rtype}' failed live insert ({st_r}): {_norm_ws(msg_r)[:300]}",
                        ))
                remaining_rels = next_round
                if not progressed:
                    break

            for ungrounded in remaining_rels:
                findings.append(Finding(
                    check="live_relation_instantiation_failed",
                    severity="ERROR",
                    target=ungrounded,
                    detail=f"Relation '{ungrounded}' could not be instantiated due to missing player instances.",
                ))
            stats["live_concrete_relations_instantiated"] = f"{rels_ok}/{len(concrete_rels)}"

            # 4. Automatic DFA-driven live @regex positive and negative verification
            rx_attrs = sorted(
                t for t, info in schema.types.items() if info["kind"] == "attribute" and info.get("regex")
            )
            rx_pos_ok = 0
            rx_neg_ok = 0
            rx_neg_applicable = 0
            rx_tested = 0

            for i_rx, attr in enumerate(rx_attrs, start=1):
                pattern = str(schema.types[attr]["regex"])
                pool_list, invalid_sample, synth_note = generate_regex_samples(
                    pattern, count_valid=300, max_search=12000
                )
                if not pool_list:
                    findings.append(Finding(
                        check="live_regex_untested_attribute",
                        severity="WARNING",
                        target=attr,
                        detail=f"Could not synthesize a positive @regex sample for '{attr}' ({synth_note or pattern}).",
                    ))
                    continue
                used_set = used_unique_values.setdefault(attr, set())
                valid_sample = next((c for c in pool_list if c not in used_set), pool_list[0])
                used_set.add(valid_sample)

                owner_ent = next(
                    (et for et in concrete_ents if attr in schema.effective_owns_map(et)),
                    None,
                )
                owner_rel = None
                if owner_ent is None:
                    owner_rel = next(
                        (
                            rl for rl in concrete_rels
                            if attr in schema.effective_owns_map(rl)
                            and build_relation_insert_query(
                                schema, rl, 50000 + i_rx * 2, seeded_registry,
                                {attr: valid_sample}, auxiliary_roles=auxiliary_roles,
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                            ) is not None
                        ),
                        None,
                    )

                if owner_ent is None and owner_rel is None:
                    findings.append(Finding(
                        check="live_regex_untested_attribute",
                        severity="WARNING",
                        target=attr,
                        detail=f"No concrete owner entity or relation found for @regex attribute '{attr}'.",
                    ))
                    continue

                rx_tested += 1
                pos_idx = 50000 + i_rx * 2
                neg_idx = pos_idx + 1
                if owner_ent is not None:
                    pq_rx, _ = build_entity_insert_query(
                        schema,
                        owner_ent,
                        pos_idx,
                        {attr: valid_sample},
                        regex_pool_cache=regex_pool_cache,
                        used_unique_values=used_unique_values,
                    )
                else:
                    assert owner_rel is not None
                    built_p = build_relation_insert_query(
                        schema, owner_rel, pos_idx, seeded_registry,
                        {attr: valid_sample}, auxiliary_roles=auxiliary_roles,
                        regex_pool_cache=regex_pool_cache,
                        used_unique_values=used_unique_values,
                    )
                    assert built_p is not None
                    pq_rx, _ = built_p

                st_p, msg_p = _try_write_probe(driver, TEMP_DB_NAME, pq_rx, TransactionType)
                if st_p == "OK":
                    rx_pos_ok += 1
                else:
                    findings.append(Finding(
                        check="live_regex_positive_rejected",
                        severity="ERROR",
                        target=attr,
                        detail=(
                            f"DFA-generated valid @regex value {valid_sample!r} for '{attr}' "
                            f"was rejected live ({st_p}): {_norm_ws(msg_p)[:300]}"
                        ),
                    ))

                if invalid_sample is not None:
                    rx_neg_applicable += 1
                    if owner_ent is not None:
                        nq_rx, _ = build_entity_insert_query(
                            schema,
                            owner_ent,
                            neg_idx,
                            {attr: invalid_sample},
                            regex_pool_cache=regex_pool_cache,
                            used_unique_values=used_unique_values,
                        )
                    else:
                        assert owner_rel is not None
                        built_n = build_relation_insert_query(
                            schema, owner_rel, neg_idx, seeded_registry,
                            {attr: invalid_sample}, auxiliary_roles=auxiliary_roles,
                            regex_pool_cache=regex_pool_cache,
                            used_unique_values=used_unique_values,
                        )
                        assert built_n is not None
                        nq_rx, _ = built_n

                    st_n, msg_n = _try_write_probe(driver, TEMP_DB_NAME, nq_rx, TransactionType)
                    clean_n = strip_query_echo(msg_n, nq_rx) if st_n == "EXCEPTION" else msg_n
                    codes_n = extract_error_codes(clean_n) if st_n == "EXCEPTION" else []
                    if st_n != "EXCEPTION":
                        findings.append(Finding(
                            check="live_regex_negative_accepted",
                            severity="ERROR",
                            target=attr,
                            detail=f"Invalid @regex value {invalid_sample!r} for '{attr}' was accepted live ({st_n}).",
                        ))
                    elif "[CNT6]" in codes_n and re.search(rf"'{re.escape(attr)}'", clean_n):
                        rx_neg_ok += 1
                    else:
                        findings.append(Finding(
                            check="live_regex_wrong_error_code",
                            severity="ERROR",
                            target=attr,
                            detail=(
                                f"Invalid @regex value {invalid_sample!r} for '{attr}' rejected for unexpected "
                                f"reason (codes={codes_n}): {_norm_ws(clean_n)[:300]}"
                            ),
                        ))

            stats["live_regex_attrs_tested"] = f"{rx_tested}/{len(rx_attrs)}"
            stats["live_regex_positives_passed"] = f"{rx_pos_ok}/{rx_tested}"
            stats["live_regex_negatives_rejected"] = f"{rx_neg_ok}/{rx_neg_applicable}"

            # 5. Optional user-defined negative probes from YAML
            for s_idx, sq in enumerate(probes_cfg["setup_queries"], start=1):
                st_s, msg_s = _try_write_probe(driver, TEMP_DB_NAME, sq, TransactionType)
                if st_s != "OK":
                    findings.append(Finding(
                        check="live_probe_setup_failed",
                        severity="ERROR",
                        target=f"setup_queries[{s_idx}]",
                        detail=f"Probe setup query failed ({st_s}): {_norm_ws(msg_s)[:300]}",
                    ))

            neg_rejected = 0
            for spec in probes_cfg["negative_probes"]:
                twin_res = _try_write_probe(driver, TEMP_DB_NAME, spec["twin_query"], TransactionType)
                neg_res = _try_write_probe(driver, TEMP_DB_NAME, spec["neg_query"], TransactionType)
                ok_rej, finding, row = evaluate_negative_probe(
                    spec["name"],
                    twin_res,
                    neg_res,
                    spec["expected_pattern"],
                    query=spec["neg_query"],
                    expected_code=spec["expected_code"],
                )
                probe_results.append(row)
                if ok_rej:
                    neg_rejected += 1
                if finding is not None:
                    findings.append(finding)

            if probes_cfg["negative_probes"]:
                stats["live_custom_negative_probes_rejected"] = (
                    f"{neg_rejected}/{len(probes_cfg['negative_probes'])}"
                )

            # 6. Optional live with/without value verification for newly added min=0 owns
            if new_owns_pairs:
                owns_tested = 0
                owns_with_ok = 0
                owns_without_ok = 0
                probe_seed_seq = [80000]
                for idx_no, (owner_name, attr_name) in enumerate(new_owns_pairs, start=1):
                    concr_targets = sorted(schema.concrete_subtypes_of(owner_name))
                    if not concr_targets:
                        findings.append(Finding(
                            check="live_new_owns_probe_failed",
                            severity="ERROR",
                            target=f"{owner_name} owns {attr_name}",
                            detail=f"No concrete subtype found to probe '{owner_name} owns {attr_name}'.",
                        ))
                        continue
                    owns_tested += 1
                    probe_idx_with = 70000 + idx_no * 2
                    probe_idx_without = probe_idx_with + 1

                    # Resolve valid attribute value and optional concrete attribute subtype
                    resolved_attr = _resolve_concrete_owned_attr(schema, concr_targets[0], attr_name)
                    q_with: str | None = None
                    q_without: str | None = None
                    chosen_target = concr_targets[0]

                    for cand in concr_targets:
                        cand_kind = schema.types[cand]["kind"]
                        cand_attr = _resolve_concrete_owned_attr(schema, cand, attr_name)
                        if cand_attr is None:
                            continue
                        eff_owns_c = schema.effective_owns_map(cand)
                        val = _pick_attr_value(
                            schema,
                            cand_attr,
                            probe_idx_with,
                            owns_meta=eff_owns_c.get(cand_attr, eff_owns_c.get(attr_name)),
                            is_key_or_unique=bool(eff_owns_c.get(attr_name, {}).get("unique")),
                            regex_pool_cache=regex_pool_cache,
                            used_unique_values=used_unique_values,
                        )
                        if cand_kind == "entity":
                            b_with = build_entity_with_mandatory_plays_query(
                                schema, cand, probe_idx_with, seeded_registry,
                                attr_overrides={cand_attr: val},
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                            )
                            b_without = build_entity_with_mandatory_plays_query(
                                schema, cand, probe_idx_without, seeded_registry,
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                            )
                        else:
                            if (
                                _select_relation_role_players(
                                    schema, cand, seeded_registry, auxiliary_roles=auxiliary_roles
                                )
                                is None
                            ):
                                continue
                            reg_with = _seed_fresh_players_for_relation_probe(
                                schema,
                                cand,
                                seeded_registry,
                                driver,
                                TEMP_DB_NAME,
                                TransactionType,
                                probe_seed_seq,
                                auxiliary_roles=auxiliary_roles,
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                            )
                            b_with = build_relation_insert_query(
                                schema, cand, probe_idx_with, reg_with,
                                attr_overrides={cand_attr: val},
                                auxiliary_roles=auxiliary_roles,
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                            )
                            reg_without = _seed_fresh_players_for_relation_probe(
                                schema,
                                cand,
                                seeded_registry,
                                driver,
                                TEMP_DB_NAME,
                                TransactionType,
                                probe_seed_seq,
                                auxiliary_roles=auxiliary_roles,
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                            )
                            b_without = build_relation_insert_query(
                                schema, cand, probe_idx_without, reg_without,
                                auxiliary_roles=auxiliary_roles,
                                regex_pool_cache=regex_pool_cache,
                                used_unique_values=used_unique_values,
                            )
                        if b_with is not None and b_without is not None:
                            q_with, _ = b_with
                            q_without, _ = b_without
                            chosen_target = cand
                            resolved_attr = cand_attr
                            break

                    if q_with is None or q_without is None:
                        findings.append(Finding(
                            check="live_new_owns_probe_failed",
                            severity="ERROR",
                            target=f"{owner_name} owns {attr_name}",
                            detail=f"Could not construct with/without live probes for '{owner_name} owns {attr_name}'.",
                        ))
                        continue

                    st_w, msg_w = _try_write_probe(driver, TEMP_DB_NAME, q_with, TransactionType)
                    if st_w == "OK":
                        owns_with_ok += 1
                    else:
                        findings.append(Finding(
                            check="live_new_owns_probe_failed",
                            severity="ERROR",
                            target=f"{chosen_target} owns {resolved_attr or attr_name}",
                            detail=f"Live insert WITH '{attr_name}' failed ({st_w}): {_norm_ws(msg_w)[:300]}",
                        ))

                    st_wo, msg_wo = _try_write_probe(driver, TEMP_DB_NAME, q_without, TransactionType)
                    if st_wo == "OK":
                        owns_without_ok += 1
                    else:
                        findings.append(Finding(
                            check="live_new_owns_probe_failed",
                            severity="ERROR",
                            target=f"{chosen_target} owns {resolved_attr or attr_name}",
                            detail=f"Live insert WITHOUT '{attr_name}' failed ({st_wo}): {_norm_ws(msg_wo)[:300]}",
                        ))

                stats["live_new_owns_tested"] = f"{owns_tested}/{len(new_owns_pairs)}"
                stats["live_new_owns_with_value_passed"] = f"{owns_with_ok}/{owns_tested}"
                stats["live_new_owns_without_value_passed"] = f"{owns_without_ok}/{owns_tested}"

            if driver.databases.contains(TEMP_DB_NAME):
                driver.databases.get(TEMP_DB_NAME).delete()
    finally:
        if container_started:
            _stop_container(port)
        if native_proc is not None and native_tmp is not None:
            _stop_native_server(native_proc, native_tmp)

    stats["findings_count"] = len(findings)
    return LayerResult(
        id="layer5",
        name=f"Layer 5: Live TypeDB {ver}",
        tool=tool_label,
        stats=stats,
        findings=findings,
        extra={"probe_results": probe_results},
    )
