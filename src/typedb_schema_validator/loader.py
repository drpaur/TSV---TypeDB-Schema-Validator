"""Generic schema loader for local .tql files, directories, and read-only git repositories."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Sequence

from typedb_schema_validator.models import SchemaFile, TypeSchema
from typedb_schema_validator.parser import parse_schema_files


def _natural_sort_key(path_str: str) -> tuple[Any, ...]:
    """Natural sort key splitting numeric chunks so ``02_a.tql < 10_b.tql`` and ``N2 < N10``."""
    normalized = path_str.replace("\\", "/")
    parts: list[Any] = []
    for seg in normalized.split("/"):
        seg_parts: list[Any] = []
        for chunk in re.split(r"(\d+)", seg):
            if chunk.isdigit():
                seg_parts.append((0, int(chunk), chunk))
            else:
                seg_parts.append((1, 0, chunk.lower()))
        parts.append(tuple(seg_parts))
    return tuple(parts)


def _strip_outer_quotes(rx: str | None) -> str | None:
    if rx is None:
        return None
    s = rx.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1]
    return s


def _matches_filters(
    filename: str,
    include_re: re.Pattern[str] | None,
    exclude_re: re.Pattern[str] | None,
) -> bool:
    if include_re is not None and not include_re.search(filename):
        return False
    if exclude_re is not None and exclude_re.search(filename):
        return False
    return True


def _compile_filter(pattern: str | None, flag_name: str) -> re.Pattern[str] | None:
    if not pattern:
        return None
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"Invalid {flag_name} regex {pattern!r}: {exc}") from exc


def load_local_paths(
    paths: Sequence[str | Path],
    *,
    recursive: bool = False,
    include_pattern: str | None = None,
    exclude_pattern: str | None = None,
) -> tuple[str, list[SchemaFile]]:
    """Load one or more local ``.tql`` files and/or directories in natural sorted order."""
    if not paths:
        raise ValueError("At least one schema file or directory path is required.")

    inc_re = _compile_filter(include_pattern, "--include-pattern")
    exc_re = _compile_filter(exclude_pattern, "--exclude-pattern")

    collected: list[Path] = []
    seen_resolved: set[Path] = set()
    source_labels: list[str] = []

    for raw in paths:
        p = Path(raw)
        if not p.exists():
            raise ValueError(f"Schema path does not exist: {p}")
        source_labels.append(str(p))
        if p.is_file():
            rp = p.resolve()
            if rp not in seen_resolved:
                seen_resolved.add(rp)
                collected.append(p)
        elif p.is_dir():
            pattern_iter = p.rglob("*.tql") if recursive else p.glob("*.tql")
            dir_files = sorted(
                (
                    f for f in pattern_iter
                    if f.is_file() and _matches_filters(f.name, inc_re, exc_re)
                ),
                key=lambda f: _natural_sort_key(str(f.relative_to(p))),
            )
            if not dir_files:
                raise ValueError(f"No matching .tql files found in directory: {p}")
            for f in dir_files:
                rp = f.resolve()
                if rp not in seen_resolved:
                    seen_resolved.add(rp)
                    collected.append(f)
        else:
            raise ValueError(f"Unsupported schema path type: {p}")

    if not collected:
        raise ValueError("No .tql files loaded.")

    schema_files = [
        SchemaFile(path=str(f).replace("\\", "/"), content=f.read_text(encoding="utf-8"))
        for f in collected
    ]
    return ", ".join(source_labels), schema_files


def _git_run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def load_git_paths(
    repo_root: str | Path,
    commit: str = "HEAD",
    git_path: str | None = None,
    *,
    recursive: bool = True,
    include_pattern: str | None = None,
    exclude_pattern: str | None = None,
) -> tuple[str, str, list[SchemaFile]]:
    """Read ``.tql`` schema files from a git repository at ``commit`` strictly read-only."""
    repo = Path(repo_root)
    if not repo.exists():
        raise ValueError(f"Git repository path does not exist: {repo}")

    inc_re = _compile_filter(include_pattern, "--include-pattern")
    exc_re = _compile_filter(exclude_pattern, "--exclude-pattern")

    target = f"{commit.strip()}^{{commit}}"
    chk = _git_run(repo, "cat-file", "-e", target)
    if chk.returncode != 0:
        err = (chk.stderr or chk.stdout).strip()
        raise ValueError(f"Commit {commit!r} not found in {repo}: {err or 'git cat-file failed'}")

    rev = _git_run(repo, "rev-parse", "--verify", target)
    if rev.returncode != 0:
        raise ValueError(f"Could not resolve commit {commit!r} in {repo}: {(rev.stderr or rev.stdout).strip()}")
    full_sha = rev.stdout.strip()

    ls_args = ["ls-tree", "--name-only"]
    if recursive:
        ls_args.append("-r")
    ls_args.append(full_sha)
    clean_git_path = (git_path or "").strip().strip("/")
    if clean_git_path and clean_git_path != ".":
        # Check whether git_path points directly to a blob (single file)
        blob_chk = _git_run(repo, "cat-file", "-t", f"{full_sha}:{clean_git_path}")
        if blob_chk.returncode == 0 and blob_chk.stdout.strip() == "blob":
            show_res = _git_run(repo, "show", f"{full_sha}:{clean_git_path}")
            if show_res.returncode != 0:
                raise ValueError(f"Failed to read {clean_git_path} at {full_sha}: {show_res.stderr.strip()}")
            label = f"git:{repo}@{full_sha[:8]}:{clean_git_path}"
            return label, full_sha, [SchemaFile(path=clean_git_path, content=show_res.stdout)]
        ls_args.append(f"{clean_git_path}/")

    ls_res = _git_run(repo, *ls_args)
    if ls_res.returncode != 0:
        raise ValueError(f"git ls-tree failed in {repo}: {(ls_res.stderr or ls_res.stdout).strip()}")

    rel_paths = sorted(
        (
            ln.strip()
            for ln in ls_res.stdout.splitlines()
            if ln.strip().endswith(".tql")
            and _matches_filters(ln.strip().rsplit("/", 1)[-1], inc_re, exc_re)
        ),
        key=_natural_sort_key,
    )
    if not rel_paths:
        raise ValueError(f"No matching .tql files found in {repo} at {full_sha[:8]} (path={git_path!r})")

    schema_files: list[SchemaFile] = []
    for rp in rel_paths:
        show_res = _git_run(repo, "show", f"{full_sha}:{rp}")
        if show_res.returncode != 0:
            raise ValueError(f"Failed to read {rp} at {full_sha}: {show_res.stderr.strip()}")
        schema_files.append(SchemaFile(path=rp, content=show_res.stdout))

    label = f"git:{repo}@{full_sha[:8]}" + (f":{clean_git_path}" if clean_git_path and clean_git_path != "." else "")
    return label, full_sha, schema_files


def load_schema(
    paths: Sequence[str | Path] | None = None,
    *,
    git_repo: str | Path | None = None,
    commit: str = "HEAD",
    git_path: str | None = None,
    recursive: bool = False,
    include_pattern: str | None = None,
    exclude_pattern: str | None = None,
) -> TypeSchema:
    """Load and parse a TypeQL 3.x schema from local files/directories or a git commit."""
    git_commit: str | None = None
    if git_repo is not None:
        source_label, git_commit, schema_files = load_git_paths(
            git_repo,
            commit=commit,
            git_path=git_path,
            recursive=recursive if git_path else True,
            include_pattern=include_pattern,
            exclude_pattern=exclude_pattern,
        )
    else:
        source_label, schema_files = load_local_paths(
            paths or [],
            recursive=recursive,
            include_pattern=include_pattern,
            exclude_pattern=exclude_pattern,
        )

    sim = parse_schema_files(schema_files)

    types_dict: dict[str, dict[str, Any]] = {}
    owns_list: list[tuple[str, str, dict[str, Any]]] = []
    plays_list: list[tuple[str, str, str]] = []
    plays_cards_list: list[tuple[str, str, str, str | None]] = []
    relates_dict: dict[str, dict[str, str | None]] = {}
    role_cards_list: list[tuple[str, str, str]] = []
    relates_locs: dict[tuple[str, str], str] = {}
    plays_locs: dict[tuple[str, str, str], str] = {}

    for name, t in sorted(sim.types.items()):
        types_dict[name] = {
            "kind": t.kind,
            "sub": t.supertype,
            "abstract": bool(t.abstract),
            "independent": bool(t.independent),
            "value_type": t.value_type,
            "regex": _strip_outer_quotes(t.regex),
            "values": list(t.values) if t.values is not None else None,
            "range_val": t.range_val,
            "defined_in": t.defined_in,
            "last_changed_in": t.last_changed_in,
        }
        for attr, info in sorted(t.owns.items()):
            entry: dict[str, Any] = {
                "card": info.get("card"),
                "unique": bool(info.get("unique")),
                "key": bool(info.get("key")),
            }
            if info.get("loc"):
                entry["loc"] = info["loc"]
            if info.get("is_list"):
                entry["is_list"] = True
            if "values" in info:
                entry["values"] = list(info["values"])
            if "regex" in info:
                entry["regex"] = _strip_outer_quotes(info["regex"])
            if "range" in info:
                entry["range"] = info["range"]
            owns_list.append((name, attr, entry))

        for (rel, role), info in sorted(t.plays.items()):
            plays_list.append((name, rel, role))
            plays_cards_list.append((name, rel, role, info.get("card")))
            if info.get("loc"):
                plays_locs[(name, rel, role)] = str(info["loc"])

        if t.relates:
            rel_map: dict[str, str | None] = {}
            for role, info in t.relates.items():
                rel_map[role] = info.get("as")
                if info.get("card") is not None:
                    role_cards_list.append((name, role, str(info["card"])))
                if info.get("loc"):
                    relates_locs[(name, role)] = str(info["loc"])
            relates_dict[name] = rel_map

    return TypeSchema(
        source=source_label,
        files=schema_files,
        types=types_dict,
        owns=owns_list,
        plays=plays_list,
        plays_cards=plays_cards_list,
        relates=relates_dict,
        role_cards=role_cards_list,
        funs=dict(sim.funs),
        parser_issues=list(sim.issues),
        parser_overwrites=list(sim.overwrites),
        removed_types={k: list(v) for k, v in sim.removed_types.items()},
        git_commit=git_commit,
        relates_locs=relates_locs,
        plays_locs=plays_locs,
    )
