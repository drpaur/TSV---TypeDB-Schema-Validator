"""Core data models for typedb-schema-validator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SchemaFile:
    """In-memory representation of a loaded TypeQL schema file."""

    path: str
    content: str


@dataclass(frozen=True)
class Finding:
    """Single validation diagnostic produced by a validator layer."""

    check: str
    severity: str  # "ERROR" | "WARNING" | "INFO"
    target: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "check": self.check,
            "severity": self.severity,
            "target": self.target,
            "detail": self.detail,
        }


@dataclass
class LayerResult:
    """Structured output of a single validation layer."""

    id: str
    name: str
    tool: str
    stats: dict[str, Any] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    skipped: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "ERROR")

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "WARNING")

    @property
    def info_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "INFO")

    @property
    def status(self) -> str:
        if self.skipped:
            return "SKIP"
        if self.error_count > 0:
            return "FAIL"
        if self.warning_count > 0:
            return "WARN"
        return "PASS"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "tool": self.tool,
            "status": self.status,
            "skipped": self.skipped,
            "counts": {
                "errors": self.error_count,
                "warnings": self.warning_count,
                "info": self.info_count,
            },
            "stats": self.stats,
            "findings": [f.to_dict() for f in self.findings],
            "extra": self.extra,
        }


def parse_card(card_str: str | None) -> tuple[int, int | None]:
    """Parse a TypeQL 3 cardinality annotation argument into ``(min, max)``.

    Examples:
        - ``None`` -> ``(0, None)``
        - ``"1..1"`` -> ``(1, 1)``
        - ``"1.."`` -> ``(1, None)``
        - ``"..3"`` -> ``(0, 3)``
        - ``"2"`` -> ``(2, 2)``
    """
    if card_str is None:
        return (0, None)
    s = str(card_str).strip()
    if not s:
        return (0, None)
    if ".." in s:
        lo_s, hi_s = s.split("..", 1)
        lo = int(lo_s.strip()) if lo_s.strip() else 0
        hi = int(hi_s.strip()) if hi_s.strip() else None
        return (lo, hi)
    val = int(s)
    return (val, val)


def parse_range(range_str: str | None) -> tuple[str | None, str | None]:
    """Parse a TypeQL 3 ``@range(lo..hi)`` argument into ``(lo, hi)`` raw bound strings."""
    if range_str is None:
        return (None, None)
    s = str(range_str).strip()
    if not s:
        return (None, None)
    if ".." in s:
        lo_s, hi_s = s.split("..", 1)
        lo = lo_s.strip() or None
        hi = hi_s.strip() or None
        return (lo, hi)
    return (s, s)


@dataclass
class TypeSchema:
    """Resolved end-state representation of a TypeQL 3.x schema."""

    source: str
    files: list[SchemaFile]
    types: dict[str, dict[str, Any]]
    owns: list[tuple[str, str, dict[str, Any]]]
    plays: list[tuple[str, str, str]]
    plays_cards: list[tuple[str, str, str, str | None]]
    relates: dict[str, dict[str, str | None]]
    role_cards: list[tuple[str, str, str]]
    funs: dict[str, dict[str, Any]] = field(default_factory=dict)
    parser_issues: list[dict[str, Any]] = field(default_factory=list)
    parser_overwrites: list[dict[str, Any]] = field(default_factory=list)
    removed_types: dict[str, list[str]] = field(default_factory=dict)
    git_commit: str | None = None
    relates_locs: dict[tuple[str, str], str] = field(default_factory=dict)
    plays_locs: dict[tuple[str, str, str], str] = field(default_factory=dict)

    def ancestors(self, type_name: str) -> list[str]:
        """Return ``[type_name, parent, grandparent, ...]`` guarding against cycles."""
        chain: list[str] = []
        seen: set[str] = set()
        cur: str | None = type_name
        while cur and cur not in seen:
            chain.append(cur)
            seen.add(cur)
            info = self.types.get(cur)
            cur = info.get("sub") if info else None
        return chain

    def subtypes_of(self, type_name: str, include_self: bool = True) -> set[str]:
        """Return all subtypes of ``type_name`` in the resolved schema."""
        res: set[str] = set()
        for tname in self.types:
            anc = self.ancestors(tname)
            if type_name in anc and (include_self or tname != type_name):
                res.add(tname)
        return res

    def concrete_subtypes_of(self, type_name: str) -> set[str]:
        """Return all non-abstract subtypes of ``type_name`` (including self if concrete)."""
        return {
            tname
            for tname in self.subtypes_of(type_name, include_self=True)
            if not self.types[tname].get("abstract", False)
        }

    def effective_roles(self, rel_name: str) -> dict[str, tuple[str, str | None]]:
        """Return ``{role_name: (declaring_rel, overrides)}`` for ``rel_name``.

        Replaces overridden ancestor roles in place when ``relates <role> as <parent_role>``
        is declared along the inheritance chain.
        """
        anc_chain = list(reversed(self.ancestors(rel_name)))  # root -> leaf
        slots: list[tuple[str, tuple[str, str | None]]] = []
        for anc in anc_chain:
            for role, ov in self.relates.get(anc, {}).items():
                if ov:
                    idx = next((i for i, (r_old, _) in enumerate(slots) if r_old == ov), None)
                    if idx is not None:
                        slots[idx] = (role, (anc, ov))
                        continue
                idx_same = next((i for i, (r_old, _) in enumerate(slots) if r_old == role), None)
                if idx_same is not None:
                    slots[idx_same] = (role, (anc, ov))
                else:
                    slots.append((role, (anc, ov)))
        return dict(slots)

    def effective_owns_map(self, type_name: str) -> dict[str, dict[str, Any]]:
        """Return merged ``{attr: metadata}`` inherited from root ancestor down to ``type_name``.

        Per TypeDB 3.14 data-time validation, all inherited and subtype ``@card`` bounds apply
        simultaneously; therefore effective cardinality is their intersection
        (``min = max(lo_i)``, ``max = min(hi_i)``) and a subtype can never weaken a parent's bound.
        """
        by_attr: dict[str, dict[str, Any]] = {}
        bounds_by_attr: dict[str, tuple[int, int | None]] = {}
        owns_by_owner: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for owner, attr, meta in self.owns:
            owns_by_owner.setdefault(owner, []).append((attr, meta))
        for anc in reversed(self.ancestors(type_name)):
            for attr, meta in owns_by_owner.get(anc, []):
                prev = by_attr.get(attr, {})
                merged = dict(prev)
                merged.update({k: v for k, v in meta.items() if v is not None})
                if prev.get("key") or meta.get("key"):
                    merged["key"] = True
                if prev.get("unique") or meta.get("unique"):
                    merged["unique"] = True
                if prev.get("is_list") or meta.get("is_list"):
                    merged["is_list"] = True
                if meta.get("card") is not None and str(meta.get("card")).strip():
                    cur_lo, cur_hi = parse_card(meta.get("card"))
                else:
                    # Per TypeDB 3.14.1, unannotated unordered owns defaults to 0..1;
                    # unannotated ordered owns (attr[]) defaults to 0..
                    cur_lo, cur_hi = (0, None) if merged.get("is_list") else (0, 1)
                if meta.get("key"):
                    cur_lo = max(cur_lo, 1)
                    cur_hi = 1 if cur_hi is None else min(cur_hi, 1)
                if attr in bounds_by_attr:
                    prev_lo, prev_hi = bounds_by_attr[attr]
                    eff_lo = max(prev_lo, cur_lo)
                    if prev_hi is None:
                        eff_hi = cur_hi
                    elif cur_hi is None:
                        eff_hi = prev_hi
                    else:
                        eff_hi = min(prev_hi, cur_hi)
                else:
                    eff_lo, eff_hi = cur_lo, cur_hi
                bounds_by_attr[attr] = (eff_lo, eff_hi)
                merged["card"] = f"{eff_lo}..{'' if eff_hi is None else eff_hi}"
                by_attr[attr] = merged
        return by_attr

    def effective_mandatory_owns(self, type_name: str) -> list[tuple[str, dict[str, Any]]]:
        """Return sorted ``[(attr, meta)]`` for mandatory (``card_lo >= 1``) or ``@key`` owns."""
        eff = self.effective_owns_map(type_name)
        out: list[tuple[str, dict[str, Any]]] = []
        for attr, meta in sorted(eff.items()):
            lo, _ = parse_card(meta.get("card"))
            if bool(meta.get("key")) or lo >= 1:
                out.append((attr, meta))
        return out

    def effective_role_card_with_source(
        self, rel_name: str, role_name: str
    ) -> tuple[int, int | None, tuple[str, str] | None]:
        """Return ``(min, max, (decl_rel, decl_role))`` following direct and ``as``-override chains."""
        role_card_map = {(rl, ro): parse_card(cs) for rl, ro, cs in self.role_cards}
        cur_role: str | None = role_name
        visited: set[tuple[str, str]] = set()
        for anc in self.ancestors(rel_name):
            if cur_role is None or (anc, cur_role) in visited:
                break
            visited.add((anc, cur_role))
            if (anc, cur_role) in role_card_map:
                lo, hi = role_card_map[(anc, cur_role)]
                return lo, hi, (anc, cur_role)
            rel_roles = self.relates.get(anc, {})
            if cur_role in rel_roles and rel_roles[cur_role]:
                cur_role = rel_roles[cur_role]
        return (0, None, None)

    def effective_role_card(self, rel_name: str, role_name: str) -> tuple[int, int | None]:
        """Return effective ``(min, max)`` cardinality for ``role_name`` on ``rel_name``."""
        lo, hi, _src = self.effective_role_card_with_source(rel_name, role_name)
        return lo, hi

    def ancestor_role_card_chain(
        self,
        rel_name: str,
        role_name: str,
        *,
        include_defaults: bool = False,
    ) -> list[tuple[str, str, int, int | None]]:
        """Return all ``(anc_rel, anc_role, lo, hi)`` constraints along the override chain."""
        role_card_map = {(rl, ro): parse_card(cs) for rl, ro, cs in self.role_cards}
        out: list[tuple[str, str, int, int | None]] = []
        cur_role: str | None = role_name
        visited: set[tuple[str, str]] = set()
        for anc in self.ancestors(rel_name):
            if cur_role is None or (anc, cur_role) in visited:
                break
            visited.add((anc, cur_role))
            rel_roles = self.relates.get(anc, {})
            if (anc, cur_role) in role_card_map:
                lo, hi = role_card_map[(anc, cur_role)]
                out.append((anc, cur_role, lo, hi))
            elif include_defaults and cur_role in rel_roles and not rel_roles[cur_role]:
                # Unannotated root `relates` defaults to `@card(0..1)` in TypeDB 3.
                out.append((anc, cur_role, 0, 1))
            if cur_role in rel_roles and rel_roles[cur_role]:
                cur_role = rel_roles[cur_role]
        return out
