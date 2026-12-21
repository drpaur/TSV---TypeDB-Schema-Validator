"""Generic TypeQL 3.x parser and sequential load-order simulator."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from typedb_schema_validator.models import SchemaFile

IDENT_RE = r"[a-zA-Z_][a-zA-Z0-9_-]*"
IDENT_OR_LIST_RE = r"[a-zA-Z_][a-zA-Z0-9_-]*(?:\[\])?"

KNOWN_TYPE_ANNOTATIONS = frozenset({"abstract", "independent", "values", "regex", "range"})
KNOWN_OWNS_ANNOTATIONS = frozenset({"card", "key", "unique", "values", "regex", "range", "cascade", "subkey", "distinct"})
KNOWN_RELATES_ANNOTATIONS = frozenset({"card", "abstract", "distinct"})
KNOWN_PLAYS_ANNOTATIONS = frozenset({"card"})


def _strip_list_suffix(name: str) -> tuple[str, bool]:
    if name.endswith("[]"):
        return name[:-2], True
    return name, False


def strip_comments_preserve_lines(text: str) -> tuple[str, list[str]]:
    """Strip ``#`` comments outside single- and double-quoted string literals while keeping line numbers."""
    raw_lines = text.splitlines()
    out_lines: list[str] = []
    for line in raw_lines:
        in_str: str | None = None
        esc = False
        cut = len(line)
        for i, ch in enumerate(line):
            if esc:
                esc = False
                continue
            if ch == "\\" and in_str is not None:
                esc = True
                continue
            if ch in ('"', "'"):
                if in_str is None:
                    in_str = ch
                elif in_str == ch:
                    in_str = None
                continue
            if ch == "#" and in_str is None:
                cut = i
                break
        out_lines.append(line[:cut])
    return "\n".join(out_lines), raw_lines


def split_blocks(clean_text: str) -> list[dict[str, Any]]:
    """Split comment-stripped TypeQL text into ``define`` / ``redefine`` / ``undefine`` blocks."""
    lines = clean_text.splitlines()
    blocks: list[dict[str, Any]] = []
    cur_mode: str | None = None
    cur_start: int | None = None
    cur_lines: list[tuple[int, str]] = []

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped in ("define", "redefine", "undefine"):
            if cur_mode is not None:
                blocks.append({"mode": cur_mode, "start_line": cur_start, "lines": cur_lines})
            cur_mode = stripped
            cur_start = idx
            cur_lines = []
        elif cur_mode is None:
            if stripped:
                raise ValueError(f"Unexpected non-empty line before query header at line {idx}: {stripped!r}")
        else:
            cur_lines.append((idx, line))

    if cur_mode is not None:
        blocks.append({"mode": cur_mode, "start_line": cur_start, "lines": cur_lines})
    return blocks


def split_statements(lines: list[tuple[int, str]], file_path: str) -> list[dict[str, Any]]:
    """Split query body lines into semicolon-terminated statements (handling ``fun`` bodies and strings)."""
    stmts: list[dict[str, Any]] = []
    buf: list[str] = []
    start_line: int | None = None
    in_str: str | None = None
    esc = False
    in_fun = False

    for lineno, line in lines:
        if not buf and not line.strip():
            continue
        if not buf:
            start_line = lineno
            if re.match(rf"^\s*fun\s+{IDENT_RE}\s*\(", line):
                in_fun = True

        i = 0
        while i < len(line):
            ch = line[i]
            if esc:
                esc = False
                i += 1
                continue
            if ch == "\\" and in_str is not None:
                esc = True
                i += 1
                continue
            if ch in ('"', "'"):
                if in_str is None:
                    in_str = ch
                elif in_str == ch:
                    in_str = None
                i += 1
                continue
            if in_str is None:
                if in_fun:
                    if ch == ";" and re.search(r"\breturn\b", "".join(buf) + line[: i + 1]):
                        tail_text = "".join(buf) + "\n" + line[: i + 1]
                        if re.search(r"\breturn\s+(?:\{[^}]*\}|[^\n;]+)\s*;$", tail_text, re.DOTALL):
                            stmt_text = ("".join(buf) + line[:i]).strip()
                            stmts.append({
                                "text": stmt_text,
                                "start_line": start_line,
                                "end_line": lineno,
                                "file": file_path,
                            })
                            buf = []
                            start_line = None
                            in_fun = False
                            rest = line[i + 1 :].strip()
                            if rest:
                                raise ValueError(f"{file_path}:{lineno}: trailing text after fun: {rest!r}")
                            break
                else:
                    if ch == ";":
                        stmt_text = ("".join(buf) + line[:i]).strip()
                        if stmt_text:
                            stmts.append({
                                "text": stmt_text,
                                "start_line": start_line,
                                "end_line": lineno,
                                "file": file_path,
                            })
                        buf = []
                        start_line = None
                        line = line[i + 1 :]
                        i = 0
                        if line.strip():
                            start_line = lineno
                            if re.match(r"^\s*fun\s+", line):
                                in_fun = True
                        continue
            i += 1
        else:
            if buf or line.strip():
                buf.append(line + "\n")

    if "".join(buf).strip():
        raise ValueError(f"{file_path}:{start_line}: unterminated statement: {''.join(buf)!r}")
    return stmts


def split_top_level_commas(text: str) -> list[str]:
    """Split text by commas outside single/double quotes and parentheses."""
    parts: list[str] = []
    cur: list[str] = []
    in_str: str | None = None
    esc = False
    paren = 0
    for ch in text:
        if esc:
            cur.append(ch)
            esc = False
            continue
        if ch == "\\" and in_str is not None:
            cur.append(ch)
            esc = True
            continue
        if ch in ('"', "'"):
            if in_str is None:
                in_str = ch
            elif in_str == ch:
                in_str = None
            cur.append(ch)
            continue
        if in_str is None:
            if ch == "(":
                paren += 1
            elif ch == ")":
                paren -= 1
            elif ch == "," and paren == 0:
                parts.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_annotations(clause: str) -> tuple[str, dict[str, Any]]:
    """Extract ``@annotations`` from a clause, returning ``(base_clause, annotations_dict)``."""
    annots: dict[str, Any] = {}
    out: list[str] = []
    i = 0
    in_str: str | None = None
    esc = False
    n = len(clause)
    while i < n:
        ch = clause[i]
        if esc:
            out.append(ch)
            esc = False
            i += 1
            continue
        if ch == "\\" and in_str is not None:
            out.append(ch)
            esc = True
            i += 1
            continue
        if ch in ('"', "'"):
            if in_str is None:
                in_str = ch
            elif in_str == ch:
                in_str = None
            out.append(ch)
            i += 1
            continue
        if in_str is None and ch == "@":
            m = re.match(r"@([a-zA-Z_][a-zA-Z0-9_-]*)", clause[i:])
            if not m:
                raise ValueError(f"Invalid annotation syntax in {clause!r}")
            name = m.group(1)
            j = i + len(m.group(0))
            if j < n and clause[j] == "(":
                depth = 0
                k = j
                s_in: str | None = None
                s_esc = False
                while k < n:
                    c2 = clause[k]
                    if s_esc:
                        s_esc = False
                    elif c2 == "\\" and s_in is not None:
                        s_esc = True
                    elif c2 in ('"', "'"):
                        if s_in is None:
                            s_in = c2
                        elif s_in == c2:
                            s_in = None
                    elif s_in is None:
                        if c2 == "(":
                            depth += 1
                        elif c2 == ")":
                            depth -= 1
                            if depth == 0:
                                k += 1
                                break
                    k += 1
                arg = clause[j + 1 : k - 1].strip()
                annots[name] = arg
                i = k
            else:
                annots[name] = True
                i = j
            continue
        out.append(ch)
        i += 1
    base = re.sub(r"\s+", " ", "".join(out)).strip()
    return base, annots


def parse_values_list(arg: str) -> list[str]:
    """Parse ``@values("a", "b", ...)`` or unquoted literal arguments."""
    vals: list[str] = []
    i = 0
    n = len(arg)
    while i < n:
        while i < n and arg[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break
        quote = arg[i]
        if quote in ('"', "'"):
            i += 1
            buf: list[str] = []
            esc = False
            while i < n:
                ch = arg[i]
                if esc:
                    buf.append(ch)
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == quote:
                    i += 1
                    break
                else:
                    buf.append(ch)
                i += 1
            vals.append("".join(buf))
        else:
            j = i
            while j < n and arg[j] not in ",":
                j += 1
            tok = arg[i:j].strip()
            if tok:
                vals.append(tok)
            i = j
    return vals


@dataclass
class TypeState:
    name: str
    kind: str  # "entity" | "relation" | "attribute"
    supertype: str | None = None
    abstract: bool = False
    independent: bool = False
    value_type: str | None = None
    values: list[str] | None = None
    regex: str | None = None
    range_val: str | None = None
    owns: dict[str, dict[str, Any]] = field(default_factory=dict)
    relates: dict[str, dict[str, Any]] = field(default_factory=dict)
    plays: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    defined_in: str = ""
    last_changed_in: str = ""
    supertype_loc: str = ""
    value_type_loc: str = ""
    values_loc: str = ""
    regex_loc: str = ""
    range_loc: str = ""
    annotations_raw: dict[str, Any] = field(default_factory=dict)


class SchemaSimulator:
    """Sequential TypeQL 3.x state simulator across ``define``, ``redefine``, and ``undefine``."""

    def __init__(self) -> None:
        self.types: dict[str, TypeState] = {}
        self.funs: dict[str, dict[str, Any]] = {}
        self.structs: dict[str, dict[str, Any]] = {}
        self.removed_types: dict[str, list[str]] = defaultdict(list)
        self.removed_caps: list[dict[str, Any]] = []
        self.issues: list[dict[str, Any]] = []
        self.overwrites: list[dict[str, Any]] = []
        self._block_pre: dict[str, tuple[str, str]] = {}
        self._block_pre_roles: dict[str, set[str]] = defaultdict(set)

    def log_issue(self, kind: str, loc: str, target: str, detail: str) -> None:
        self.issues.append({"kind": kind, "loc": loc, "target": target, "detail": detail})

    def log_overwrite(self, kind: str, prev_loc: str, new_loc: str, target: str, detail: str) -> None:
        self.overwrites.append({
            "kind": kind,
            "prev_loc": prev_loc,
            "new_loc": new_loc,
            "target": target,
            "detail": detail,
        })

    def find_role_owner(self, rel_name: str, role_name: str) -> tuple[str | None, dict[str, Any] | None]:
        """Walk the supertype chain of ``rel_name`` to see if ``role_name`` is an active (unshadowed) role."""
        cur: str | None = rel_name
        visited: set[str] = set()
        shadowed: set[str] = set()
        while cur and cur not in visited:
            visited.add(cur)
            t = self.types.get(cur)
            if not t:
                return None, None
            if role_name in t.relates and role_name not in shadowed:
                return cur, t.relates[role_name]
            for info in t.relates.values():
                ov = info.get("as")
                if ov:
                    shadowed.add(ov)
            cur = t.supertype
        return None, None

    def check_not_removed_ref(self, ref_name: str, loc: str, context: str) -> None:
        if ref_name in self.removed_types and ref_name not in self.types:
            self.log_issue(
                "ref_after_undefine",
                loc,
                ref_name,
                f"Reference to type removed at {self.removed_types[ref_name][-1]} in {context}",
            )

    def predeclare_define_block(self, stmts: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
        """Pre-register type kinds and roles declared in a single ``define`` block for forward refs."""
        pre: dict[str, tuple[str, str]] = {}
        pre_roles: dict[str, set[str]] = defaultdict(set)
        for st in stmts:
            text = st["text"]
            loc = f"{st['file']}:{st['start_line']}"
            if text.startswith("fun ") or text.startswith("struct "):
                continue
            parts = split_top_level_commas(text)
            head_base, _ = parse_annotations(parts[0])
            toks = head_base.split()
            if toks and toks[0] in ("entity", "relation", "attribute") and len(toks) >= 2:
                kind, name = toks[0], toks[1]
                if name not in self.types and name not in pre:
                    pre[name] = (kind, loc)
                if kind == "relation":
                    for cl in parts:
                        c_base, _ = parse_annotations(cl)
                        ctoks = c_base.split()
                        if "relates" in ctoks:
                            idx = ctoks.index("relates")
                            if idx + 1 < len(ctoks):
                                r_clean, _ = _strip_list_suffix(ctoks[idx + 1])
                                pre_roles[name].add(r_clean)
        self._block_pre = pre
        self._block_pre_roles = pre_roles
        return pre

    def apply_statement(self, mode: str, stmt: dict[str, Any]) -> None:
        text = stmt["text"]
        loc = f"{stmt['file']}:{stmt['start_line']}"

        # Function definition / undefinition
        if text.startswith("fun "):
            if mode == "undefine":
                m = re.match(rf"^fun\s+({IDENT_RE})$", text.strip())
                if not m:
                    raise ValueError(f"{loc}: Cannot parse undefine fun in {text!r}")
                fname = m.group(1)
                if fname not in self.funs:
                    self.log_issue("undefine_missing", loc, fname, f"undefine fun {fname}: function does not exist")
                else:
                    del self.funs[fname]
                    self.removed_caps.append({"kind": "fun", "target": fname, "loc": loc})
                return
            m = re.match(rf"^fun\s+({IDENT_RE})\s*\(", text)
            if not m:
                raise ValueError(f"{loc}: Cannot parse fun name in {text!r}")
            fname = m.group(1)
            if fname in self.funs:
                self.log_overwrite("fun_redef", self.funs[fname]["loc"], loc, fname, "Function redefined")
            self.funs[fname] = {"loc": loc, "text": text}
            return

        # Struct definition / undefinition (TypeQL 3 struct types)
        if text.startswith("struct "):
            if mode == "undefine":
                m = re.match(rf"^struct\s+({IDENT_RE})$", text.strip())
                if m:
                    sname = m.group(1)
                    self.structs.pop(sname, None)
                    self.removed_caps.append({"kind": "struct", "target": sname, "loc": loc})
                return
            m = re.match(rf"^struct\s+({IDENT_RE})\b", text)
            if m:
                sname = m.group(1)
                self.structs[sname] = {"loc": loc, "text": text}
            return

        if mode == "undefine":
            self._apply_undefine(text, loc)
            return

        # define or redefine
        parts = split_top_level_commas(text)
        head = parts[0]
        head_base, head_annots = parse_annotations(head)
        tokens = head_base.split()
        if not tokens:
            raise ValueError(f"{loc}: Empty statement")

        kind: str | None = None
        name: str | None = None
        supertype: str | None = None

        if tokens[0] in ("entity", "relation", "attribute"):
            if len(tokens) < 2:
                raise ValueError(f"{loc}: Missing type name after {tokens[0]!r} in {head_base!r}")
            kind = tokens[0]
            name = tokens[1]
            rest_tokens = tokens[2:]
        else:
            name = tokens[0]
            if name in self.types:
                kind = self.types[name].kind
            elif mode == "define" and name in self._block_pre:
                kind = self._block_pre[name][0]
                self.log_overwrite(
                    "forward_ref_in_define",
                    loc,
                    self._block_pre[name][1],
                    name,
                    f"Forward reference to {name} within the same define block",
                )
            else:
                raise ValueError(f"{loc}: Unknown type {name!r} without kind keyword in {text!r}")
            rest_tokens = tokens[1:]

        value_type_head: str | None = None
        inline_cap: str | None = None
        i = 0
        while i < len(rest_tokens):
            tok = rest_tokens[i]
            if tok == "sub":
                if i + 1 >= len(rest_tokens):
                    raise ValueError(f"{loc}: Missing supertype after sub in {head_base!r}")
                supertype = rest_tokens[i + 1]
                i += 2
            elif tok == "value":
                if i + 1 >= len(rest_tokens):
                    raise ValueError(f"{loc}: Missing value type after value in {head_base!r}")
                value_type_head = rest_tokens[i + 1]
                i += 2
            elif tok in ("owns", "plays", "relates"):
                inline_cap = " ".join(rest_tokens[i:])
                break
            else:
                raise ValueError(f"{loc}: Unexpected head token {tok!r} in {head_base!r}")

        if mode == "redefine":
            if name not in self.types:
                self.log_issue("redefine_missing", loc, name, f"redefine on non-existent type {name}")
                return
            t = self.types[name]
            if t.kind != kind:
                self.log_issue("kind_mismatch", loc, name, f"redefine as {kind}, existing is {t.kind}")
        else:
            if name not in self.types:
                t = TypeState(name=name, kind=kind, defined_in=loc, last_changed_in=loc)
                self.types[name] = t
            else:
                t = self.types[name]
                if t.kind != kind:
                    self.log_issue(
                        "duplicate_conflict_kind",
                        loc,
                        name,
                        f"Duplicate definition with conflicting kind: was {t.kind} ({t.defined_in}), now {kind}",
                    )

        if supertype is not None:
            self._apply_supertype(t, supertype, mode, loc)

        if inline_cap is None:
            self._apply_type_annots_and_value(t, value_type_head, head_annots, mode, loc)
            extra_clauses = parts[1:]
        else:
            rebuilt_cap = inline_cap
            for ak, av in head_annots.items():
                rebuilt_cap += f" @{ak}" if av is True else f" @{ak}({av})"
            extra_clauses = [rebuilt_cap] + parts[1:]

        for clause in extra_clauses:
            c_base, c_annots = parse_annotations(clause)
            c_toks = c_base.split()
            if not c_toks:
                if c_annots:
                    self._apply_type_annots_and_value(t, None, c_annots, mode, loc)
                    continue
                raise ValueError(f"{loc}: Empty clause in {text!r}")

            if c_toks[0] == "sub":
                if len(c_toks) != 2:
                    raise ValueError(f"{loc}: Unexpected sub clause {clause!r}")
                self._apply_supertype(t, c_toks[1], mode, loc)
                if c_annots:
                    self._apply_type_annots_and_value(t, None, c_annots, mode, loc)
            elif c_toks[0] == "value":
                if len(c_toks) != 2:
                    raise ValueError(f"{loc}: Unexpected value clause {clause!r}")
                self._apply_type_annots_and_value(t, c_toks[1], c_annots, mode, loc)
            elif c_toks[0] == "owns":
                if len(c_toks) != 2:
                    raise ValueError(f"{loc}: Unexpected owns clause {clause!r}")
                attr_name, is_list = _strip_list_suffix(c_toks[1])
                self._apply_owns(t, attr_name, c_annots, mode, loc, is_list=is_list)
            elif c_toks[0] == "relates":
                if len(c_toks) == 2:
                    r_name, is_list = _strip_list_suffix(c_toks[1])
                    r_as = None
                elif len(c_toks) == 4 and c_toks[2] == "as":
                    r_name, is_list = _strip_list_suffix(c_toks[1])
                    r_as, _ = _strip_list_suffix(c_toks[3])
                else:
                    raise ValueError(f"{loc}: Unexpected relates clause {clause!r}")
                self._apply_relates(t, r_name, r_as, c_annots, mode, loc, is_list=is_list)
            elif c_toks[0] == "plays":
                if len(c_toks) != 2 or ":" not in c_toks[1]:
                    raise ValueError(f"{loc}: Unexpected plays clause {clause!r}")
                rel_name, role_name = c_toks[1].split(":", 1)
                role_clean, _ = _strip_list_suffix(role_name)
                self._apply_plays(t, rel_name, role_clean, c_annots, mode, loc)
            else:
                raise ValueError(f"{loc}: Unknown clause {clause!r} in {text!r}")

    def _apply_supertype(self, t: TypeState, supertype: str, mode: str, loc: str) -> None:
        if supertype not in self.types:
            if mode == "define" and supertype in self._block_pre:
                if self._block_pre[supertype][0] != t.kind:
                    self.log_issue(
                        "supertype_kind_mismatch",
                        loc,
                        t.name,
                        f"Supertype {supertype} has kind {self._block_pre[supertype][0]}, expected {t.kind}",
                    )
                self.log_overwrite(
                    "forward_ref_in_define",
                    loc,
                    self._block_pre[supertype][1],
                    f"{t.name}.sub.{supertype}",
                    f"Forward reference within define block to supertype {supertype}",
                )
            else:
                self.check_not_removed_ref(supertype, loc, f"{t.name} sub {supertype}")
                self.log_issue("missing_supertype", loc, t.name, f"Supertype {supertype} is not yet defined")
        else:
            if self.types[supertype].kind != t.kind:
                self.log_issue(
                    "supertype_kind_mismatch",
                    loc,
                    t.name,
                    f"Supertype {supertype} has kind {self.types[supertype].kind}, expected {t.kind}",
                )
        if t.supertype is not None and t.supertype != supertype:
            self.log_overwrite(
                "supertype_changed",
                t.supertype_loc or t.last_changed_in,
                loc,
                t.name,
                f"Supertype changed from {t.supertype} to {supertype}",
            )
        elif t.supertype == supertype and mode == "define":
            self.log_overwrite(
                "duplicate_supertype_same",
                t.supertype_loc,
                loc,
                t.name,
                f"Duplicate identical sub declaration ({supertype})",
            )
        t.supertype = supertype
        t.supertype_loc = loc
        t.last_changed_in = loc

    def _apply_type_annots_and_value(
        self, t: TypeState, vtype: str | None, annots: dict[str, Any], mode: str, loc: str
    ) -> None:
        if vtype is not None:
            if t.kind != "attribute":
                self.log_issue("value_on_non_attr", loc, t.name, f"value {vtype} declared on {t.kind}")
            if t.value_type is not None and t.value_type != vtype:
                self.log_overwrite(
                    "value_type_changed",
                    t.value_type_loc or t.last_changed_in,
                    loc,
                    t.name,
                    f"Value type changed from {t.value_type} to {vtype}",
                )
            t.value_type = vtype
            t.value_type_loc = loc
            t.last_changed_in = loc

        for k, v in annots.items():
            if k == "abstract":
                if not t.abstract:
                    t.abstract = True
                    t.last_changed_in = loc
            elif k == "independent":
                t.independent = True
                t.last_changed_in = loc
            elif k == "values":
                vals = parse_values_list(str(v))
                if t.values is not None and t.values != vals:
                    if mode == "define":
                        self.log_issue(
                            "define_overwrites_values",
                            loc,
                            t.name,
                            f"define overwrites @values without redefine (previously at {t.values_loc})",
                        )
                    self.log_overwrite(
                        "values_changed",
                        t.values_loc,
                        loc,
                        t.name,
                        f"@values changed ({len(t.values)} -> {len(vals)} values)",
                    )
                t.values = vals
                t.values_loc = loc
                t.last_changed_in = loc
            elif k == "regex":
                if t.regex is not None and t.regex != v:
                    if mode == "define":
                        self.log_issue(
                            "define_overwrites_regex",
                            loc,
                            t.name,
                            f"define overwrites @regex without redefine (previously at {t.regex_loc})",
                        )
                    self.log_overwrite(
                        "regex_changed",
                        t.regex_loc,
                        loc,
                        t.name,
                        f"@regex changed from {t.regex} to {v}",
                    )
                t.regex = str(v)
                t.regex_loc = loc
                t.last_changed_in = loc
            elif k == "range":
                if t.range_val is not None and t.range_val != v:
                    self.log_overwrite(
                        "range_changed",
                        t.range_loc,
                        loc,
                        t.name,
                        f"@range changed from {t.range_val} to {v}",
                    )
                t.range_val = str(v)
                t.range_loc = loc
                t.last_changed_in = loc
            elif k not in KNOWN_TYPE_ANNOTATIONS:
                self.log_overwrite(
                    "unknown_type_annotation",
                    loc,
                    loc,
                    t.name,
                    f"Unhandled type annotation @{k} stored verbatim",
                )
            t.annotations_raw[k] = v

    def _has_inherited_owns(self, t: TypeState, attr_name: str) -> tuple[str | None, dict[str, Any] | None]:
        cur = t.supertype
        seen: set[str] = set()
        while cur and cur not in seen:
            seen.add(cur)
            pt = self.types.get(cur)
            if not pt:
                break
            if attr_name in pt.owns:
                return cur, pt.owns[attr_name]
            cur = pt.supertype
        return None, None

    def _apply_owns(
        self, t: TypeState, attr_name: str, annots: dict[str, Any], mode: str, loc: str, *, is_list: bool = False
    ) -> None:
        if attr_name not in self.types:
            if mode == "define" and attr_name in self._block_pre:
                if self._block_pre[attr_name][0] != "attribute":
                    self.log_issue(
                        "owns_non_attr",
                        loc,
                        f"{t.name}.owns.{attr_name}",
                        f"{attr_name} is {self._block_pre[attr_name][0]}",
                    )
                self.log_overwrite(
                    "forward_ref_in_define",
                    loc,
                    self._block_pre[attr_name][1],
                    f"{t.name}.owns.{attr_name}",
                    f"Forward reference within define block to attribute {attr_name}",
                )
            else:
                self.check_not_removed_ref(attr_name, loc, f"{t.name} owns {attr_name}")
                self.log_issue("missing_owned_attr", loc, f"{t.name}.owns.{attr_name}", f"Attribute {attr_name} is not defined")
        elif self.types[attr_name].kind != "attribute":
            self.log_issue(
                "owns_non_attr",
                loc,
                f"{t.name}.owns.{attr_name}",
                f"{attr_name} is {self.types[attr_name].kind}",
            )

        card = annots.get("card")
        is_key = "key" in annots
        is_unique = "unique" in annots
        owns_values = parse_values_list(str(annots["values"])) if "values" in annots else None
        owns_regex = str(annots["regex"]) if "regex" in annots else None
        owns_range = str(annots["range"]) if "range" in annots else None

        for ak in annots:
            if ak not in KNOWN_OWNS_ANNOTATIONS:
                self.log_overwrite(
                    "unknown_owns_annotation",
                    loc,
                    loc,
                    f"{t.name}.owns.{attr_name}",
                    f"Unhandled owns annotation @{ak}",
                )

        if attr_name in t.owns:
            prev = t.owns[attr_name]
            if mode == "define":
                if prev["card"] is not None and card is not None and prev["card"] != card:
                    self.log_issue(
                        "define_modifies_owns",
                        loc,
                        f"{t.name}.owns.{attr_name}",
                        f"define modifies explicit owns {attr_name} without redefine",
                    )
                elif prev["card"] != card or prev["key"] != is_key or prev["unique"] != is_unique:
                    self.log_overwrite(
                        "owns_extended_via_define",
                        prev["loc"],
                        loc,
                        f"{t.name}.owns.{attr_name}",
                        f"owns extended via define: card {prev['card']}->{card}",
                    )
                else:
                    self.log_overwrite(
                        "duplicate_owns_same",
                        prev["loc"],
                        loc,
                        f"{t.name}.owns.{attr_name}",
                        f"Duplicate identical owns declaration on {t.name} for {attr_name}",
                    )
                if card is None:
                    card = prev["card"]
                is_key = is_key or prev["key"]
                is_unique = is_unique or prev["unique"]
            elif prev["card"] != card or prev["key"] != is_key or prev["unique"] != is_unique:
                self.log_overwrite(
                    "owns_redefined",
                    prev["loc"],
                    loc,
                    f"{t.name}.owns.{attr_name}",
                    f"owns redefined: card {prev['card']}->{card}",
                )
        else:
            inh_owner, inh_info = self._has_inherited_owns(t, attr_name)
            if inh_owner is not None and inh_info is not None:
                self.log_overwrite(
                    "owns_overrides_inherited",
                    inh_info["loc"],
                    loc,
                    f"{t.name}.owns.{attr_name}",
                    f"Subtype {t.name} redeclares owns {attr_name} inherited from {inh_owner}",
                )

        prev_entry = t.owns.get(attr_name, {})
        t.owns[attr_name] = {
            "card": card,
            "key": is_key,
            "unique": is_unique,
            "is_list": is_list or bool(prev_entry.get("is_list")),
            "loc": loc,
        }
        if owns_values is None and mode == "define" and "values" in prev_entry:
            owns_values = prev_entry["values"]
        if owns_regex is None and mode == "define" and "regex" in prev_entry:
            owns_regex = prev_entry["regex"]
        if owns_range is None and mode == "define" and "range" in prev_entry:
            owns_range = prev_entry["range"]
        if owns_values is not None:
            t.owns[attr_name]["values"] = owns_values
        if owns_regex is not None:
            t.owns[attr_name]["regex"] = owns_regex
        if owns_range is not None:
            t.owns[attr_name]["range"] = owns_range
        t.last_changed_in = loc

    def _apply_relates(
        self,
        t: TypeState,
        role_name: str,
        as_role: str | None,
        annots: dict[str, Any],
        mode: str,
        loc: str,
        *,
        is_list: bool = False,
    ) -> None:
        if t.kind != "relation":
            self.log_issue("relates_on_non_rel", loc, f"{t.name}.relates.{role_name}", f"relates declared on {t.kind}")
        card = annots.get("card")
        is_abs = "abstract" in annots
        for ak in annots:
            if ak not in KNOWN_RELATES_ANNOTATIONS:
                self.log_overwrite(
                    "unknown_relates_annotation",
                    loc,
                    loc,
                    f"{t.name}.relates.{role_name}",
                    f"Unhandled relates annotation @{ak}",
                )

        if as_role is not None:
            if not t.supertype:
                self.log_issue("relates_as_no_super", loc, f"{t.name}.{role_name}", "relates ... as without supertype")
            else:
                owner, _ = self.find_role_owner(t.supertype, as_role)
                if owner is None:
                    self.log_issue(
                        "relates_as_missing_parent_role",
                        loc,
                        f"{t.name}.{role_name}",
                        f"Overridden parent role {as_role} not found on ancestor chain of {t.supertype}",
                    )

        if role_name in t.relates:
            prev = t.relates[role_name]
            if mode == "define":
                conflict = (
                    (prev["as"] is not None and as_role is not None and prev["as"] != as_role)
                    or (prev["card"] is not None and card is not None and prev["card"] != card)
                )
                if conflict:
                    self.log_issue(
                        "define_modifies_relates",
                        loc,
                        f"{t.name}.relates.{role_name}",
                        f"define modifies explicit relates {role_name} without redefine",
                    )
                elif prev["as"] != as_role or prev["card"] != card or prev["abstract"] != is_abs:
                    self.log_overwrite(
                        "relates_extended_via_define",
                        prev["loc"],
                        loc,
                        f"{t.name}.relates.{role_name}",
                        f"relates extended via define: as {prev['as']}->{as_role}, card {prev['card']}->{card}",
                    )
                if as_role is None:
                    as_role = prev["as"]
                if card is None:
                    card = prev["card"]
                is_abs = is_abs or prev["abstract"]
            elif prev["as"] != as_role or prev["card"] != card or prev["abstract"] != is_abs:
                self.log_overwrite(
                    "relates_redefined",
                    prev["loc"],
                    loc,
                    f"{t.name}.relates.{role_name}",
                    f"relates redefined: as {prev['as']}->{as_role}, card {prev['card']}->{card}",
                )
        elif t.supertype:
            owner, _ = self.find_role_owner(t.supertype, role_name)
            if owner is not None and as_role is None:
                # Per TypeDB 3.14.1 (commit_time_validation.rs:327-345), redeclaring an inherited
                # role is valid when it specializes with different annotations (e.g. @card or @abstract).
                owner_rel = self.types[owner].relates.get(role_name) or {}
                has_annots = card is not None or is_abs
                same_as_owner = card == owner_rel.get("card") and is_abs == bool(owner_rel.get("abstract"))
                if not has_annots or same_as_owner:
                    self.log_issue(
                        "relates_redeclares_inherited_role",
                        loc,
                        f"{t.name}.relates.{role_name}",
                        f"Role {role_name} is already inherited from {owner}",
                    )

        t.relates[role_name] = {
            "as": as_role,
            "card": card,
            "abstract": is_abs,
            "is_list": is_list,
            "loc": loc,
        }
        t.last_changed_in = loc

    def _apply_plays(self, t: TypeState, rel_name: str, role_name: str, annots: dict[str, Any], mode: str, loc: str) -> None:
        if t.kind not in ("entity", "relation"):
            self.log_issue("plays_on_attr", loc, f"{t.name}.plays.{rel_name}:{role_name}", f"plays declared on {t.kind}")
        if rel_name not in self.types:
            if rel_name in self._block_pre and self._block_pre[rel_name][0] == "relation":
                self.log_overwrite(
                    "forward_ref_in_define",
                    loc,
                    self._block_pre[rel_name][1],
                    f"{t.name}.plays.{rel_name}:{role_name}",
                    f"Forward reference within define block to relation {rel_name}:{role_name}",
                )
                if role_name not in self._block_pre_roles.get(rel_name, set()):
                    self.log_issue(
                        "plays_missing_role",
                        loc,
                        f"{t.name}.plays.{rel_name}:{role_name}",
                        f"Role {role_name} not found on forward-referenced relation {rel_name}",
                    )
            else:
                self.check_not_removed_ref(rel_name, loc, f"{t.name} plays {rel_name}:{role_name}")
                self.log_issue(
                    "plays_missing_rel",
                    loc,
                    f"{t.name}.plays.{rel_name}:{role_name}",
                    f"Relation {rel_name} is not defined",
                )
        else:
            rt = self.types[rel_name]
            if rt.kind != "relation":
                self.log_issue(
                    "plays_non_relation",
                    loc,
                    f"{t.name}.plays.{rel_name}:{role_name}",
                    f"{rel_name} is {rt.kind}, not a relation",
                )
            else:
                owner, _ = self.find_role_owner(rel_name, role_name)
                if owner is None:
                    self.log_issue(
                        "plays_missing_role",
                        loc,
                        f"{t.name}.plays.{rel_name}:{role_name}",
                        f"Role {role_name} does not exist on {rel_name} (or its supertypes)",
                    )
        card = annots.get("card")
        for ak in annots:
            if ak not in KNOWN_PLAYS_ANNOTATIONS:
                self.log_overwrite(
                    "unknown_plays_annotation",
                    loc,
                    loc,
                    f"{t.name}.plays.{rel_name}:{role_name}",
                    f"Unhandled plays annotation @{ak}",
                )

        key = (rel_name, role_name)
        if key in t.plays:
            prev = t.plays[key]
            if mode == "define":
                if prev["card"] is not None and card is not None and prev["card"] != card:
                    self.log_issue(
                        "define_modifies_plays",
                        loc,
                        f"{t.name}.plays.{rel_name}:{role_name}",
                        f"define modifies existing plays {rel_name}:{role_name} without redefine",
                    )
                elif prev["card"] != card:
                    self.log_overwrite(
                        "plays_extended_via_define",
                        prev["loc"],
                        loc,
                        f"{t.name}.plays.{rel_name}:{role_name}",
                        f"plays extended via define: card {prev['card']}->{card}",
                    )
                else:
                    self.log_overwrite(
                        "duplicate_plays",
                        prev["loc"],
                        loc,
                        f"{t.name}.plays.{rel_name}:{role_name}",
                        f"Duplicate plays declaration on {t.name} for {rel_name}:{role_name}",
                    )
                if card is None:
                    card = prev["card"]
            else:
                self.log_overwrite(
                    "duplicate_plays",
                    prev["loc"],
                    loc,
                    f"{t.name}.plays.{rel_name}:{role_name}",
                    f"Duplicate plays declaration on {t.name} for {rel_name}:{role_name}",
                )
        t.plays[key] = {"card": card, "loc": loc}
        t.last_changed_in = loc

    def _apply_undefine(self, text: str, loc: str) -> None:
        s = re.sub(r"\s+", " ", text).strip()

        m = re.match(rf"^owns\s+({IDENT_OR_LIST_RE})\s+from\s+({IDENT_RE})$", s)
        if m:
            attr_name, _ = _strip_list_suffix(m.group(1))
            tname = m.group(2)
            t = self.types.get(tname)
            if not t:
                self.log_issue("undefine_missing_type", loc, tname, f"undefine owns {attr_name} from {tname}: type missing")
                return
            if attr_name not in t.owns:
                inh, _ = self._has_inherited_owns(t, attr_name)
                if inh:
                    self.log_issue(
                        "undefine_inherited_owns",
                        loc,
                        f"{tname}.owns.{attr_name}",
                        f"undefine owns {attr_name} from {tname} targets inherited owns (from {inh})",
                    )
                else:
                    self.log_issue(
                        "undefine_missing_owns",
                        loc,
                        f"{tname}.owns.{attr_name}",
                        f"undefine owns {attr_name} from {tname}: owns clause not found",
                    )
                return
            del t.owns[attr_name]
            t.last_changed_in = loc
            self.removed_caps.append({"kind": "owns", "target": f"{tname}.{attr_name}", "loc": loc})
            return

        m = re.match(rf"^plays\s+({IDENT_RE}):({IDENT_OR_LIST_RE})\s+from\s+({IDENT_RE})$", s)
        if m:
            rel_name = m.group(1)
            role_name, _ = _strip_list_suffix(m.group(2))
            tname = m.group(3)
            t = self.types.get(tname)
            if not t:
                self.log_issue(
                    "undefine_missing_type",
                    loc,
                    tname,
                    f"undefine plays {rel_name}:{role_name} from {tname}: type missing",
                )
                return
            key = (rel_name, role_name)
            if key not in t.plays:
                self.log_issue(
                    "undefine_missing_plays",
                    loc,
                    f"{tname}.plays.{rel_name}:{role_name}",
                    f"undefine plays {rel_name}:{role_name} from {tname}: direct plays clause not found",
                )
                return
            del t.plays[key]
            t.last_changed_in = loc
            self.removed_caps.append({"kind": "plays", "target": f"{tname} plays {rel_name}:{role_name}", "loc": loc})
            return

        m = re.match(rf"^relates\s+({IDENT_OR_LIST_RE})\s+from\s+({IDENT_RE})$", s)
        if m:
            role_name, _ = _strip_list_suffix(m.group(1))
            rel_name = m.group(2)
            t = self.types.get(rel_name)
            if not t or role_name not in t.relates:
                self.log_issue(
                    "undefine_missing_relates",
                    loc,
                    f"{rel_name}.{role_name}",
                    f"undefine relates {role_name} from {rel_name}: role missing",
                )
                return
            dangling = [tn for tn, tt in self.types.items() if (rel_name, role_name) in tt.plays]
            if dangling:
                self.log_issue(
                    "undefine_relates_with_players",
                    loc,
                    f"{rel_name}.{role_name}",
                    f"undefine relates {role_name} from {rel_name} while players remain: {dangling}",
                )
            del t.relates[role_name]
            t.last_changed_in = loc
            self.removed_caps.append({"kind": "relates", "target": f"{rel_name}:{role_name}", "loc": loc})
            return

        m = re.match(rf"^@({IDENT_RE})\s+from\s+(.+)$", s)
        if m:
            annot = m.group(1)
            target_expr = m.group(2).strip()
            m_owns = re.match(rf"^({IDENT_RE})\s+owns\s+({IDENT_OR_LIST_RE})$", target_expr)
            if m_owns:
                tname = m_owns.group(1)
                aname, _ = _strip_list_suffix(m_owns.group(2))
                t = self.types.get(tname)
                if not t or aname not in t.owns:
                    self.log_issue("undefine_annot_missing", loc, target_expr, f"@{annot} from {target_expr}: missing")
                    return
                if annot == "key":
                    t.owns[aname]["key"] = False
                elif annot == "unique":
                    t.owns[aname]["unique"] = False
                elif annot == "card":
                    t.owns[aname]["card"] = None
                elif annot in ("values", "regex", "range"):
                    t.owns[aname].pop(annot, None)
                else:
                    raise ValueError(f"{loc}: Unhandled @{annot} from {target_expr}")
                t.last_changed_in = loc
                self.removed_caps.append({"kind": f"@{annot}", "target": target_expr, "loc": loc})
                return

            m_relates = re.match(rf"^({IDENT_RE})\s+relates\s+({IDENT_OR_LIST_RE})$", target_expr)
            if m_relates:
                tname = m_relates.group(1)
                rname, _ = _strip_list_suffix(m_relates.group(2))
                t = self.types.get(tname)
                if not t or rname not in t.relates:
                    self.log_issue("undefine_annot_missing", loc, target_expr, f"@{annot} from {target_expr}: missing")
                    return
                if annot == "card":
                    t.relates[rname]["card"] = None
                elif annot == "abstract":
                    t.relates[rname]["abstract"] = False
                else:
                    raise ValueError(f"{loc}: Unhandled @{annot} from {target_expr}")
                t.last_changed_in = loc
                self.removed_caps.append({"kind": f"@{annot}", "target": target_expr, "loc": loc})
                return

            m_plays = re.match(rf"^({IDENT_RE})\s+plays\s+({IDENT_RE}):({IDENT_OR_LIST_RE})$", target_expr)
            if m_plays:
                tname = m_plays.group(1)
                rel_n = m_plays.group(2)
                role_n, _ = _strip_list_suffix(m_plays.group(3))
                t = self.types.get(tname)
                if not t or (rel_n, role_n) not in t.plays:
                    self.log_issue("undefine_annot_missing", loc, target_expr, f"@{annot} from {target_expr}: missing")
                    return
                if annot == "card":
                    t.plays[(rel_n, role_n)]["card"] = None
                else:
                    raise ValueError(f"{loc}: Unhandled @{annot} from {target_expr}")
                t.last_changed_in = loc
                self.removed_caps.append({"kind": f"@{annot}", "target": target_expr, "loc": loc})
                return

            m_val = re.match(rf"^({IDENT_RE})\s+value\s+([a-z-]+)$", target_expr)
            tname = m_val.group(1) if m_val else target_expr
            t = self.types.get(tname)
            if not t:
                self.log_issue("undefine_annot_missing", loc, tname, f"@{annot} from {tname}: type missing")
                return
            if annot == "abstract":
                t.abstract = False
            elif annot == "independent":
                t.independent = False
            elif annot == "values":
                t.values = None
            elif annot == "regex":
                t.regex = None
            elif annot == "range":
                t.range_val = None
            else:
                raise ValueError(f"{loc}: Unhandled @{annot} from {tname}")
            t.last_changed_in = loc
            self.removed_caps.append({"kind": f"@{annot}", "target": tname, "loc": loc})
            return

        m = re.match(rf"^(?:(?:entity|relation|attribute)\s+)?({IDENT_RE})$", s)
        if m:
            tname = m.group(1)
            if tname not in self.types:
                self.log_issue("undefine_missing_type", loc, tname, f"undefine {tname}: type does not exist")
                return
            subs = [n for n, tt in self.types.items() if tt.supertype == tname]
            if subs:
                self.log_issue(
                    "undefine_type_has_subtypes",
                    loc,
                    tname,
                    f"undefine {tname} still has direct subtypes: {subs}",
                )
            if self.types[tname].kind == "attribute":
                owners = [n for n, tt in self.types.items() if tname in tt.owns]
                if owners:
                    self.log_issue(
                        "undefine_attr_still_owned",
                        loc,
                        tname,
                        f"undefine {tname} is still owned by: {owners}",
                    )
            if self.types[tname].kind == "relation":
                players = [n for n, tt in self.types.items() if any(r == tname for r, _ in tt.plays)]
                if players:
                    self.log_issue(
                        "undefine_rel_still_played",
                        loc,
                        tname,
                        f"undefine {tname} is still played by: {players}",
                    )
            del self.types[tname]
            self.removed_types[tname].append(loc)
            self.removed_caps.append({"kind": "type", "target": tname, "loc": loc})
            return

        raise ValueError(f"{loc}: Unparsed undefine statement: {text!r}")


def parse_schema_files(files: list[SchemaFile]) -> SchemaSimulator:
    """Parse an ordered list of ``SchemaFile`` objects sequentially into a ``SchemaSimulator``."""
    sim = SchemaSimulator()
    for sf in files:
        clean, _ = strip_comments_preserve_lines(sf.content)
        for block in split_blocks(clean):
            stmts = split_statements(block["lines"], sf.path)
            if block["mode"] == "define":
                sim.predeclare_define_block(stmts)
            else:
                sim._block_pre = {}
                sim._block_pre_roles = defaultdict(set)
            for st in stmts:
                sim.apply_statement(block["mode"], st)
    return sim
