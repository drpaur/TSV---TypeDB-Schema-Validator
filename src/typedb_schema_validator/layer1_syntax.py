"""Layer 1 Validator: TypeQL 3.x grammar & parser/end-state cross-check."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from typedb_schema_validator.models import Finding, LayerResult, TypeSchema
from typedb_schema_validator.parser import IDENT_RE

DECL_RE = re.compile(rf"^\s*(entity|relation|attribute)\s+({IDENT_RE})\b")
FUN_OR_RULE_RE = re.compile(rf"^\s*(fun|rule)\s+({IDENT_RE})")


def strip_comment(line: str) -> str:
    """Strip a ``#`` comment outside single- and double-quoted string literals."""
    in_str: str | None = None
    esc = False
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
        elif ch == "#" and in_str is None:
            return line[:i]
    return line


def split_tql_blocks(text: str) -> list[tuple[str, int, str]]:
    """Split a ``.tql`` file into ``(mode, start_line, block_text)`` top-level blocks."""
    blocks: list[tuple[str, int, list[str]]] = []
    cur_mode: str | None = None
    cur_start = 1
    cur_lines: list[str] = []

    for idx, raw_line in enumerate(text.splitlines(), start=1):
        code = strip_comment(raw_line).strip()
        if code in ("define", "undefine", "redefine"):
            if cur_mode is not None:
                blocks.append((cur_mode, cur_start, cur_lines))
            cur_mode = code
            cur_start = idx
            cur_lines = [raw_line]
        elif cur_mode is not None:
            cur_lines.append(raw_line)

    if cur_mode is not None:
        blocks.append((cur_mode, cur_start, cur_lines))

    return [(m, s, "\n".join(ls)) for m, s, ls in blocks]


def find_typeql_check_binary(explicit_path: str | Path | None = None) -> Path | None:
    """Locate the optional ``typeql-check`` binary via explicit path, env var, or PATH."""
    if explicit_path is not None:
        p = Path(explicit_path)
        if p.exists() and p.is_file():
            return p
        raise ValueError(f"Configured typeql-check binary does not exist: {p}")

    env_val = os.environ.get("TYPEQL_CHECK_BIN", "").strip()
    if env_val:
        p = Path(env_val)
        if p.exists() and p.is_file():
            return p

    on_path = shutil.which("typeql-check")
    if on_path:
        return Path(on_path)
    return None


def classify_fun_or_rule_events(
    events: list[tuple[str, str, str, str, int]],
    *,
    disallow_functions: bool = False,
) -> list[Finding]:
    """Classify ``fun`` / ``rule`` declarations by end-state survival (post-undefine)."""
    active_defs: dict[tuple[str, str], tuple[str, int]] = {}
    removed_defs: dict[tuple[str, str], tuple[str, int, str, int]] = {}
    findings: list[Finding] = []

    for mode, kw, name, rel_path, idx in events:
        key = (kw, name)
        if mode in ("define", "redefine"):
            active_defs[key] = (rel_path, idx)
            removed_defs.pop(key, None)
        elif mode == "undefine":
            if key in active_defs:
                def_file, def_line = active_defs.pop(key)
                removed_defs[key] = (def_file, def_line, rel_path, idx)
            else:
                removed_defs[key] = (rel_path, idx, rel_path, idx)

    for (kw, name), (def_file, def_line, rem_file, rem_line) in sorted(removed_defs.items()):
        findings.append(Finding(
            check="schema_function_or_rule_removed",
            severity="INFO",
            target=f"{def_file}:{def_line}",
            detail=f"'{kw} {name}' removed in final schema state (undefined at {rem_file}:{rem_line}).",
        ))

    sev = "WARNING" if disallow_functions else "INFO"
    for (kw, name), (def_file, def_line) in sorted(active_defs.items()):
        findings.append(Finding(
            check="schema_function_or_rule_active",
            severity=sev,
            target=f"{def_file}:{def_line}",
            detail=f"Active '{kw} {name}' present in final schema state.",
        ))

    return findings


def run_layer1_syntax(
    schema: TypeSchema,
    *,
    typeql_check_bin: str | Path | None = None,
    disallow_functions: bool = False,
) -> LayerResult:
    """Run Layer 1 syntax, grammar (optional ``typeql-check``), and raw-vs-endstate checks."""
    findings: list[Finding] = []
    for iss in schema.parser_issues:
        findings.append(Finding(
            check=f"parser_{iss['kind']}",
            severity="ERROR",
            target=str(iss["target"]),
            detail=f"{iss['loc']}: {iss['detail']}",
        ))

    check_bin = find_typeql_check_binary(typeql_check_bin)
    defined_types: dict[str, tuple[str, str, int]] = {}
    undefine_blocks: list[tuple[str, int]] = []
    fun_rule_events: list[tuple[str, str, str, str, int]] = []
    total_lines = 0
    total_blocks = 0
    blocks_passed = 0
    blocks_failed = 0

    for sf in schema.files:
        lines = sf.content.splitlines()
        total_lines += len(lines)

        blocks = split_tql_blocks(sf.content)
        for mode, start_line, block_text in blocks:
            total_blocks += 1
            if check_bin is not None:
                proc = subprocess.run(
                    [str(check_bin)],
                    input=block_text,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                if proc.returncode == 0:
                    blocks_passed += 1
                else:
                    blocks_failed += 1
                    err_msg = (proc.stderr or proc.stdout).strip().replace("\n", " | ")
                    findings.append(Finding(
                        check="typeql_check_syntax_error",
                        severity="ERROR",
                        target=f"{sf.path}:{start_line}",
                        detail=f"typeql-check ({mode} block): {err_msg[:300]}",
                    ))

        mode = "none"
        for idx, raw_line in enumerate(lines, start=1):
            code = strip_comment(raw_line)
            stripped = code.strip()
            if not stripped:
                continue

            if stripped == "define":
                mode = "define"
                continue
            if stripped == "undefine":
                mode = "undefine"
                undefine_blocks.append((sf.path, idx))
                continue
            if stripped == "redefine":
                mode = "redefine"
                continue

            m_fr = FUN_OR_RULE_RE.match(code)
            if m_fr:
                fun_rule_events.append((mode, m_fr.group(1), m_fr.group(2), sf.path, idx))

            m_decl = DECL_RE.match(code)
            if m_decl and mode in ("define", "redefine"):
                kind, tname = m_decl.group(1), m_decl.group(2)
                if tname not in defined_types:
                    defined_types[tname] = (kind, sf.path, idx)
                else:
                    prev_kind, prev_file, prev_line = defined_types[tname]
                    if prev_kind != kind:
                        findings.append(Finding(
                            check="redeclared_with_different_kind",
                            severity="ERROR",
                            target=f"{sf.path}:{idx}",
                            detail=f"Type '{tname}' declared as {kind}, previously {prev_kind} at {prev_file}:{prev_line}.",
                        ))

    if check_bin is None:
        findings.append(Finding(
            check="typeql_check_not_found",
            severity="WARNING",
            target="typeql-check",
            detail=(
                "External prerequisite 'typeql-check' not found on PATH or TYPEQL_CHECK_BIN; "
                "official TypeQL 3 Rust grammar verification is unavailable (falling back to built-in parser)."
            ),
        ))

    findings.extend(classify_fun_or_rule_events(fun_rule_events, disallow_functions=disallow_functions))

    endstate_names = set(schema.types.keys())
    raw_names = set(defined_types.keys())
    for t in sorted(endstate_names - raw_names):
        findings.append(Finding(
            check="in_endstand_but_not_raw_tql",
            severity="ERROR",
            target=t,
            detail=f"Type exists in resolved schema state but no entity/relation/attribute declaration was found in {len(schema.files)} .tql file(s).",
        ))

    removed_types = sorted(raw_names - endstate_names)

    stats: dict[str, Any] = {
        "typeql_check_binary": str(check_bin) if check_bin is not None else "not_found",
        "tql_files_scanned": len(schema.files),
        "total_tql_lines": total_lines,
        "tql_blocks_checked": total_blocks,
        "tql_blocks_passed": blocks_passed,
        "tql_blocks_failed": blocks_failed,
        "raw_defined_types": len(raw_names),
        "endstate_types": len(endstate_names),
        "removed_via_undefine_count": len(removed_types),
        "undefine_blocks": len(undefine_blocks),
        "findings_count": len(findings),
    }

    return LayerResult(
        id="layer1",
        name="Layer 1: TypeQL 3 Grammar & Sequential State",
        tool="Built-in TypeQL 3 parser" + (" + typeql-check" if check_bin else ""),
        stats=stats,
        findings=findings,
        extra={"removed_types": removed_types},
    )
