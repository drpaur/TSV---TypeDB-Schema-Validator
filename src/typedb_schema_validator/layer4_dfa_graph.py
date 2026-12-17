"""Layer 4 Validator: Regex Automata (interegular) & Schema Topology Checks."""

from __future__ import annotations

import heapq
import re
from collections import defaultdict, deque
from typing import Any

import interegular
from interegular.fsm import anything_else

from typedb_schema_validator.models import Finding, LayerResult, TypeSchema

_FALLBACK_FILL_CHARS = "xyzXYZ0123456789_~!"
_FALLBACK_INVALID_CANDIDATES = (
    "__INVALID_REGEX_PROBE__",
    "invalid value!",
    "???",
    "   ",
    "",
)


def _strip_anchors(pattern: str) -> str:
    rx = pattern
    if rx.startswith("^"):
        rx = rx[1:]
    if rx.endswith("$"):
        rx = rx[:-1]
    return rx


def _is_printable_ascii(s: str) -> bool:
    return all(32 <= ord(ch) < 127 for ch in s)


def _pick_transition_chars(symbols: list[Any], fill_char: str, limit: int = 4) -> list[str]:
    """Choose deterministic, printable characters from an alphabet transition group."""
    chars: list[str] = []
    fallback: list[str] = []
    for sym in sorted(symbols, key=lambda x: (x is anything_else, str(x))):
        ch = fill_char if sym is anything_else else str(sym)
        if ch and _is_printable_ascii(ch):
            if ch not in chars:
                chars.append(ch)
        elif ch not in fallback:
            fallback.append(ch)
        if len(chars) >= limit:
            break
    return chars or fallback[:limit]


def _compute_distances_to_final(fsm: Any) -> dict[Any, int]:
    """Compute shortest transition distance from every reachable state to an accepting state."""
    rev: dict[Any, set[Any]] = defaultdict(set)
    for st, trans in fsm.map.items():
        for nxt in trans.values():
            rev[nxt].add(st)
    dist: dict[Any, int] = {f: 0 for f in fsm.finals}
    q: deque[Any] = deque(fsm.finals)
    while q:
        cur = q.popleft()
        d = dist[cur]
        for prev in rev.get(cur, ()):
            if prev not in dist:
                dist[prev] = d + 1
                q.append(prev)
    return dist


def _bfs_dfa_samples(
    fsm: Any,
    compiled: re.Pattern[str],
    *,
    want_match: bool,
    limit: int,
    max_steps: int = 5000,
) -> list[str]:
    """Find shortest strings accepted by ``fsm`` matching (or not matching) ``compiled`` via A*."""
    alpha_strs = {
        str(s)
        for syms in fsm.alphabet.by_transition.values()
        for s in syms
        if s is not anything_else
    }
    fill_char = next((c for c in _FALLBACK_FILL_CHARS if c not in alpha_strs), "z")
    dist_to_final = _compute_distances_to_final(fsm)
    if fsm.initial not in dist_to_final:
        return []

    results: list[str] = []
    seen_res: set[str] = set()
    state_visits: dict[Any, int] = defaultdict(int)
    max_per_state = max(4, limit + 4)
    char_fanout = max(2, min(16, limit))

    seq = 0
    heap: list[tuple[int, int, int, Any, str]] = [
        (dist_to_final[fsm.initial], dist_to_final[fsm.initial], seq, fsm.initial, "")
    ]
    steps = 0
    while heap and len(results) < limit and steps < max_steps:
        steps += 1
        _f_score, _h_score, _ord, state, prefix = heapq.heappop(heap)
        if state in fsm.finals:
            matches = bool(compiled.fullmatch(prefix))
            if matches == want_match and prefix and _is_printable_ascii(prefix) and prefix not in seen_res:
                if want_match or prefix.strip():
                    seen_res.add(prefix)
                    results.append(prefix)
                    if len(results) >= limit:
                        break

        if state_visits[state] >= max_per_state:
            continue
        state_visits[state] += 1

        transitions = fsm.map.get(state, {})
        by_next: dict[Any, list[str]] = defaultdict(list)
        for tid, nxt in transitions.items():
            if nxt not in dist_to_final:
                continue
            syms = fsm.alphabet.by_transition.get(tid, [])
            by_next[nxt].extend(_pick_transition_chars(syms, fill_char, limit=char_fanout))

        next_len = len(prefix) + 1
        for nxt, ch_list in by_next.items():
            h_score = dist_to_final[nxt]
            for ch in ch_list[:char_fanout]:
                seq += 1
                heapq.heappush(heap, (next_len + h_score, h_score, seq, nxt, prefix + ch))
    return results


def generate_regex_samples(
    pattern: str,
    count_valid: int = 1,
    *,
    max_search: int = 5000,
) -> tuple[list[str], str | None, str | None]:
    """Synthesize positive and negative test strings from a TypeQL ``@regex`` via ``interegular`` DFA.

    Returns ``(valid_samples, invalid_sample, note)``.
    Every returned sample is cross-checked with ``re.fullmatch(pattern, sample)``.
    """
    rx_dfa = _strip_anchors(pattern)
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        return [], None, f"Invalid Python regex: {exc}"

    valid_samples: list[str] = []
    invalid_sample: str | None = None
    note: str | None = None

    try:
        fsm = interegular.parse_pattern(rx_dfa).to_fsm()
    except Exception as exc:  # noqa: BLE001 -- graceful fallback if interegular rejects syntax
        note = f"DFA synthesis unsupported ({exc}); fallback probes used"
        for cand in ("sample", "A0", "123", "a-b", "test_1"):
            if compiled.fullmatch(cand):
                valid_samples.append(cand)
                if len(valid_samples) >= count_valid:
                    break
        for bad in _FALLBACK_INVALID_CANDIDATES:
            if not compiled.fullmatch(bad):
                invalid_sample = bad
                break
        return valid_samples, invalid_sample, note

    if fsm.empty():
        return [], None, "Regex language is empty"

    valid_samples = _bfs_dfa_samples(
        fsm, compiled, want_match=True, limit=count_valid, max_steps=max_search
    )
    if not valid_samples and compiled.fullmatch(""):
        valid_samples = [""]

    comp = fsm.everythingbut()
    if comp.empty():
        note = "Regex accepts all strings (no negative sample exists)"
    else:
        neg_list = _bfs_dfa_samples(
            comp, compiled, want_match=False, limit=1, max_steps=max_search
        )
        if neg_list:
            invalid_sample = neg_list[0]
        else:
            for probe in _FALLBACK_INVALID_CANDIDATES:
                if not compiled.fullmatch(probe):
                    invalid_sample = probe
                    break
            if invalid_sample is None:
                note = "Regex accepts all single-line printable strings (no printable negative sample found)"

    return valid_samples, invalid_sample, note


def _split_top_level_regex_branches(rx: str) -> list[str]:
    clean = _strip_anchors(rx)
    if clean.startswith("(") and clean.endswith(")"):
        depth = 0
        matched_end = True
        for idx, ch in enumerate(clean):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx < len(clean) - 1:
                    matched_end = False
                    break
        if matched_end:
            clean = clean[1:-1]

    branches: list[str] = []
    cur: list[str] = []
    depth = 0
    in_cc = False
    esc = False
    for ch in clean:
        if esc:
            cur.append(ch)
            esc = False
            continue
        if ch == "\\":
            cur.append(ch)
            esc = True
            continue
        if ch == "[" and not in_cc:
            in_cc = True
        elif ch == "]" and in_cc:
            in_cc = False
        elif not in_cc:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "|" and depth == 0:
                branches.append("".join(cur))
                cur = []
                continue
        cur.append(ch)
    branches.append("".join(cur))
    return branches


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = str(item)
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _check_value_domain_compatibility(
    target: str,
    values_sources: list[tuple[str, list[str]]],
    regex_sources: list[tuple[str, str]],
    findings: list[Finding],
) -> bool:
    """Verify joint satisfiability across ``@values`` and ``@regex`` constraints.

    Returns ``True`` when the combined value domain is statically proven empty (``ERROR``).
    """
    if not values_sources and len(regex_sources) < 2:
        return False

    candidate_values: list[str] = []
    if values_sources:
        first_src, first_vals = values_sources[0]
        candidate_values = _dedupe_preserve_order(first_vals)
        if len(values_sources) >= 2:
            allowed_sets = [(src, set(vals)) for src, vals in values_sources[1:]]
            surviving = [
                v for v in candidate_values if all(v in aset for _src, aset in allowed_sets)
            ]
            if not surviving:
                src_desc = ", ".join(f"{src}={vals}" for src, vals in values_sources)
                findings.append(Finding(
                    check="unsat_values_intersection",
                    severity="ERROR",
                    target=target,
                    detail=f"Intersection of @values constraints is empty ({src_desc}).",
                ))
                return True
            excluded = [v for v in candidate_values if v not in surviving]
            if excluded:
                src_desc = ", ".join(f"{src}={vals}" for src, vals in values_sources[1:])
                findings.append(Finding(
                    check="enum_value_excluded_by_ancestor",
                    severity="WARNING",
                    target=target,
                    detail=(
                        f"@values entry {excluded} from {first_src} is excluded by inherited "
                        f"@values constraint(s): {src_desc}."
                    ),
                ))
            candidate_values = surviving

    if values_sources and regex_sources:
        compiled_regexes: list[tuple[str, str, re.Pattern[str]]] = []
        for rx_src, rx_pat in regex_sources:
            try:
                compiled_regexes.append((rx_src, rx_pat, re.compile(f"^(?:{rx_pat})$")))
            except re.error:
                continue

        if compiled_regexes:
            matching: list[str] = []
            violating: list[tuple[str, list[str]]] = []
            for v in candidate_values:
                failed = [
                    f"{rx_src} ({rx_pat!r})"
                    for rx_src, rx_pat, pat in compiled_regexes
                    if pat.fullmatch(v) is None
                ]
                if failed:
                    violating.append((v, failed))
                else:
                    matching.append(v)

            if not matching:
                rx_desc = ", ".join(f"{s}: {p!r}" for s, p in regex_sources)
                findings.append(Finding(
                    check="unsat_values_regex_intersection",
                    severity="ERROR",
                    target=target,
                    detail=(
                        f"No @values option from {candidate_values} satisfies all applicable "
                        f"@regex constraints ({rx_desc})."
                    ),
                ))
                return True

            if violating:
                bad_desc = "; ".join(f"{v!r} fails {', '.join(f)}" for v, f in violating)
                findings.append(Finding(
                    check="enum_value_violates_regex",
                    severity="WARNING",
                    target=target,
                    detail=f"Some @values options can never match @regex: {bad_desc}.",
                ))

    if len(regex_sources) >= 2:
        fsms: list[Any] = []
        all_converted = True
        for _rx_src, rx_pat in regex_sources:
            try:
                fsms.append(interegular.parse_pattern(_strip_anchors(rx_pat)).to_fsm())
            except Exception:  # noqa: BLE001
                all_converted = False
                break
        if all_converted and len(fsms) >= 2:
            combined = fsms[0]
            for nxt in fsms[1:]:
                combined = combined.intersection(nxt)
            if combined.empty():
                rx_desc = ", ".join(f"{s}: {p!r}" for s, p in regex_sources)
                findings.append(Finding(
                    check="unsat_regex_intersection",
                    severity="ERROR",
                    target=target,
                    detail=f"Intersection of stacked/inherited @regex DFAs is empty ({rx_desc}).",
                ))
                return True

    return False


def run_layer4_dfa_graph(schema: TypeSchema) -> LayerResult:
    """Run Layer 4 ``interegular`` DFA regex analysis and schema topology checks."""
    findings: list[Finding] = []

    # 1. Supertype existence and kind-consistency checks
    for tname, tinfo in schema.types.items():
        parent = tinfo.get("sub")
        if parent:
            if parent not in schema.types:
                findings.append(Finding(
                    check="unknown_supertype",
                    severity="ERROR",
                    target=tname,
                    detail=f"Supertype '{parent}' does not exist in final schema state.",
                ))
            elif schema.types[parent]["kind"] != tinfo["kind"]:
                findings.append(Finding(
                    check="cross_kind_inheritance",
                    severity="ERROR",
                    target=tname,
                    detail=(
                        f"Kind mismatch: '{tname}' ({tinfo['kind']}) inherits from "
                        f"'{parent}' ({schema.types[parent]['kind']})."
                    ),
                ))

    # 2. Abstract types without concrete subtypes
    for tname, tinfo in sorted(schema.types.items()):
        if tinfo.get("abstract", False):
            concr = schema.concrete_subtypes_of(tname)
            if not concr:
                findings.append(Finding(
                    check="abstract_without_concrete",
                    severity="WARNING",
                    target=tname,
                    detail=f"Abstract {tinfo['kind']} '{tname}' has no concrete subtypes.",
                ))

    # 3. Unused attributes (no direct or inherited owner)
    owned_attrs = {row[1] for row in schema.owns}
    attr_types = sorted(t for t, info in schema.types.items() if info["kind"] == "attribute")
    for attr in attr_types:
        anc = set(schema.ancestors(attr))
        desc = schema.subtypes_of(attr, include_self=True)
        if not (owned_attrs & (anc | desc)):
            findings.append(Finding(
                check="unused_attribute",
                severity="WARNING",
                target=attr,
                detail="Attribute has no owner (neither directly nor via inheritance).",
            ))

    # 4. Value list & Regex checks
    regex_attrs: dict[str, str] = {}
    value_list_map: dict[str, list[str]] = {}
    dfa_convertible = 0

    for attr in attr_types:
        info = schema.types[attr]
        vals = info.get("values")
        rx = info.get("regex")

        if vals and rx:
            findings.append(Finding(
                check="both_values_and_regex",
                severity="INFO",
                target=attr,
                detail="Attribute declares both @values and @regex.",
            ))

        if vals:
            value_list_map[attr] = list(vals)
            if len(vals) != len(set(vals)):
                findings.append(Finding(
                    check="duplicate_enum_value",
                    severity="ERROR",
                    target=attr,
                    detail=f"Duplicate entries in @values list: {vals}",
                ))
            norm_map: dict[str, list[str]] = defaultdict(list)
            for v in vals:
                s = str(v)
                if s == "" or s.strip() == "":
                    findings.append(Finding(
                        check="empty_enum_value",
                        severity="ERROR",
                        target=attr,
                        detail="Empty or whitespace-only value in @values list.",
                    ))
                elif s != s.strip():
                    findings.append(Finding(
                        check="whitespace_enum_value",
                        severity="WARNING",
                        target=attr,
                        detail=f"Value in @values has leading/trailing whitespace: {s!r}",
                    ))
                norm_map[s.strip().lower()].append(s)
            for _norm_v, origs in sorted(norm_map.items()):
                if len(origs) > 1:
                    findings.append(Finding(
                        check="case_collision_enum",
                        severity="WARNING",
                        target=attr,
                        detail=f"Case/whitespace collision in @values list: {origs}",
                    ))

        if rx:
            regex_attrs[attr] = rx
            try:
                compiled = re.compile(f"^(?:{rx})$")
                if compiled.match(""):
                    findings.append(Finding(
                        check="regex_matches_empty",
                        severity="WARNING",
                        target=attr,
                        detail=f"Regex {rx!r} matches the empty string ''.",
                    ))
                ws_probes = [" ", "\t", "   "]
                matched_ws = [p for p in ws_probes if compiled.match(p)]
                if matched_ws:
                    findings.append(Finding(
                        check="regex_accepts_whitespace_payload",
                        severity="WARNING",
                        target=attr,
                        detail=f"Regex {rx!r} matches pure-whitespace strings: {matched_ws!r}.",
                    ))
            except re.error as exc:
                findings.append(Finding(
                    check="invalid_python_regex",
                    severity="ERROR",
                    target=attr,
                    detail=f"Regex {rx!r} could not be compiled: {exc}",
                ))

            rx_dfa = _strip_anchors(rx)
            try:
                fsm = interegular.parse_pattern(rx_dfa).to_fsm()
                dfa_convertible += 1
                if fsm.empty():
                    findings.append(Finding(
                        check="unsatisfiable_regex",
                        severity="ERROR",
                        target=attr,
                        detail=f"Regex {rx!r} has an empty language (matches no strings).",
                    ))
            except Exception as exc:  # noqa: BLE001
                findings.append(Finding(
                    check="interegular_unsupported_regex",
                    severity="INFO",
                    target=attr,
                    detail=f"interegular could not convert {rx!r} to a DFA: {exc}",
                ))

            if "|" in rx and not any(ch in rx for ch in "[]()+*?\\"):
                clean = _strip_anchors(rx)
                if clean.startswith("(") and clean.endswith(")"):
                    clean = clean[1:-1]
                parts = clean.split("|")
                if len(parts) != len(set(parts)):
                    findings.append(Finding(
                        check="duplicate_regex_branch",
                        severity="ERROR",
                        target=attr,
                        detail=f"Duplicate alternative branch in regex: {rx!r}",
                    ))
            elif "|" in rx:
                branches = _split_top_level_regex_branches(rx)
                if 1 < len(branches) <= 40:
                    try:
                        fsms = [(b, interegular.parse_pattern(b).to_fsm()) for b in branches]
                        for i in range(len(fsms)):
                            for j in range(i + 1, len(fsms)):
                                if not fsms[i][1].intersection(fsms[j][1]).empty():
                                    findings.append(Finding(
                                        check="overlapping_regex_branches",
                                        severity="WARNING",
                                        target=attr,
                                        detail=f"Regex branches overlap: {fsms[i][0]!r} & {fsms[j][0]!r} != empty",
                                    ))
                    except Exception:  # noqa: BLE001
                        pass

    # 5. Cross-layer value-domain satisfiability (@values ∩ @values, @values ∩ @regex, @regex ∩ @regex)
    value_domain_checks = 0
    unsat_value_domains = 0

    for attr in attr_types:
        info = schema.types[attr]
        if not info.get("values") and not info.get("regex"):
            continue
        attr_values_sources = [
            (f"attr:{anc}", list(schema.types[anc]["values"]))
            for anc in schema.ancestors(attr)
            if schema.types.get(anc, {}).get("values")
        ]
        attr_regex_sources = [
            (f"attr:{anc}", str(schema.types[anc]["regex"]))
            for anc in schema.ancestors(attr)
            if schema.types.get(anc, {}).get("regex")
        ]
        if len(attr_values_sources) + len(attr_regex_sources) >= 2:
            value_domain_checks += 1
            if _check_value_domain_compatibility(
                attr, attr_values_sources, attr_regex_sources, findings
            ):
                unsat_value_domains += 1

    direct_owns_map: dict[tuple[str, str], dict[str, Any]] = {
        (owner, attr): meta for owner, attr, meta in schema.owns
    }
    for owner, attr, meta in sorted(schema.owns, key=lambda row: (row[0], row[1])):
        owns_vals = meta.get("values")
        owns_rx = meta.get("regex")
        if not owns_vals and not owns_rx:
            continue

        target_owns = f"{owner} owns {attr}"
        if owns_rx:
            try:
                re.compile(f"^(?:{owns_rx})$")
            except re.error as exc:
                findings.append(Finding(
                    check="invalid_python_regex",
                    severity="ERROR",
                    target=target_owns,
                    detail=f"owns @regex {owns_rx!r} could not be compiled: {exc}",
                ))
            try:
                fsm = interegular.parse_pattern(_strip_anchors(str(owns_rx))).to_fsm()
                if fsm.empty():
                    findings.append(Finding(
                        check="unsatisfiable_regex",
                        severity="ERROR",
                        target=target_owns,
                        detail=f"owns @regex {owns_rx!r} has an empty language (matches no strings).",
                    ))
            except Exception as exc:  # noqa: BLE001
                findings.append(Finding(
                    check="interegular_unsupported_regex",
                    severity="INFO",
                    target=target_owns,
                    detail=f"interegular could not convert owns @regex {owns_rx!r} to a DFA: {exc}",
                ))

        owns_values_sources: list[tuple[str, list[str]]] = []
        owns_regex_sources: list[tuple[str, str]] = []
        for owner_anc in schema.ancestors(owner):
            for attr_anc in schema.ancestors(attr):
                anc_meta = direct_owns_map.get((owner_anc, attr_anc))
                if not anc_meta:
                    continue
                if anc_meta.get("values"):
                    owns_values_sources.append(
                        (f"owns:{owner_anc}->{attr_anc}", list(anc_meta["values"]))
                    )
                if anc_meta.get("regex"):
                    owns_regex_sources.append(
                        (f"owns:{owner_anc}->{attr_anc}", str(anc_meta["regex"]))
                    )
        for attr_anc in schema.ancestors(attr):
            ainfo = schema.types.get(attr_anc, {})
            if ainfo.get("values"):
                owns_values_sources.append((f"attr:{attr_anc}", list(ainfo["values"])))
            if ainfo.get("regex"):
                owns_regex_sources.append((f"attr:{attr_anc}", str(ainfo["regex"])))

        if len(owns_values_sources) + len(owns_regex_sources) >= 2:
            value_domain_checks += 1
            if _check_value_domain_compatibility(
                target_owns, owns_values_sources, owns_regex_sources, findings
            ):
                unsat_value_domains += 1

    stats: dict[str, Any] = {
        "total_types": len(schema.types),
        "entities": sum(1 for v in schema.types.values() if v["kind"] == "entity"),
        "relations": sum(1 for v in schema.types.values() if v["kind"] == "relation"),
        "attributes": len(attr_types),
        "attributes_with_values": len(value_list_map),
        "attributes_with_regex": len(regex_attrs),
        "dfa_convertible_regexes": dfa_convertible,
        "value_domain_checks": value_domain_checks,
        "unsat_value_domains": unsat_value_domains,
        "findings_count": len(findings),
    }

    return LayerResult(
        id="layer4",
        name="Layer 4: Regex DFA & Schema Topology",
        tool="interegular (DFA) + schema topology",
        stats=stats,
        findings=findings,
    )
