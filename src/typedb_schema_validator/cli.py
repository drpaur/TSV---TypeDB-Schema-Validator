"""Command-line interface and orchestration pipeline for typedb-schema-validator."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

from typedb_schema_validator import __version__
from typedb_schema_validator.layer1_syntax import run_layer1_syntax
from typedb_schema_validator.layer2_owl import run_layer2_owl
from typedb_schema_validator.layer3a_asp import run_layer3a_asp
from typedb_schema_validator.layer3b_smt import run_layer3b_smt
from typedb_schema_validator.layer4_dfa_graph import run_layer4_dfa_graph
from typedb_schema_validator.layer5_live import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_TYPEDB_VERSION,
    run_layer5_live,
    validate_port,
    validate_typedb_version,
)
from typedb_schema_validator.loader import load_schema
from typedb_schema_validator.models import LayerResult
from typedb_schema_validator.policy_bundle import compile_policy_bundle, save_policy_bundle
from typedb_schema_validator.prerequisites import (
    check_all_prerequisites,
    format_prerequisite_table,
    format_prerequisite_warnings,
)
from typedb_schema_validator.reporting import ValidationReport, render_json, render_markdown
from typedb_schema_validator.schema_diff import run_schema_diff


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="typeql-validator",
        description="General-purpose multi-layer formal and live validator for TypeDB 3.x (TypeQL 3) schemas.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="One or more local .tql schema files or directories containing .tql files.",
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="Recursively scan directories for .tql files.",
    )
    parser.add_argument(
        "--git-repo",
        default=None,
        help="Read .tql files read-only from a local git repository instead of working-tree paths.",
    )
    parser.add_argument(
        "--commit",
        default="HEAD",
        help="Git commit/ref to validate when using --git-repo (default: HEAD).",
    )
    parser.add_argument(
        "--git-path",
        default=None,
        help="Subdirectory or single .tql file inside --git-repo (default: entire repo).",
    )
    parser.add_argument(
        "--include-pattern",
        default=None,
        help="Optional regex matched against .tql file basenames to include when loading directories/git.",
    )
    parser.add_argument(
        "--exclude-pattern",
        default=None,
        help="Optional regex matched against .tql file basenames to exclude when loading directories/git.",
    )
    parser.add_argument(
        "--diff-base-commit",
        default=None,
        help="Optional base git commit/ref (with --git-repo) to diff against current --commit.",
    )
    parser.add_argument(
        "--diff-base-path",
        action="append",
        default=[],
        help="Optional local base schema file/directory to diff against positional target paths.",
    )
    parser.add_argument(
        "--require-additive",
        action="store_true",
        help="Fail with ERROR if any type, role, plays, or owns constraint was removed or modified vs base.",
    )
    parser.add_argument(
        "--require-new-owns-min-zero",
        "--require-new-min-zero",
        dest="require_new_owns_min_zero",
        action="store_true",
        help=(
            "Fail with ERROR if any newly added owns, relates, or plays capability on an "
            "existing type has minimum cardinality != 0 or @key."
        ),
    )
    parser.add_argument(
        "--check-env",
        action="store_true",
        help="Check mandatory external prerequisites (typeql-check, Java 11+, Docker) and exit.",
    )

    # Layer 1 options
    parser.add_argument(
        "--typeql-check-bin",
        default=None,
        help="Path to the optional external typeql-check binary (overrides TYPEQL_CHECK_BIN / PATH).",
    )
    parser.add_argument(
        "--disallow-functions",
        action="store_true",
        help="Emit WARNING for active 'fun'/'rule' blocks in the final schema state.",
    )

    # Layer 2 options (optional OWL + HermiT)
    parser.add_argument(
        "--owl",
        action="append",
        default=[],
        help="Path to an OWL 2 ontology file (e.g. bfo-core.owl) for Layer 2 (repeatable).",
    )
    parser.add_argument(
        "--ro-owl",
        action="append",
        default=[],
        help="Additional OWL/RO file parsed via XML for ObjectProperty domain/range checks (repeatable).",
    )
    parser.add_argument(
        "--anchors",
        default=None,
        help="Path to YAML mapping schema entities/relations to OWL classes/properties (enables Layer 2).",
    )

    # Layer 3 options
    parser.add_argument(
        "--asp-rules",
        default=None,
        help="Optional YAML file defining project-specific Clingo ASP rules, forbidden players, or allowlists.",
    )
    parser.add_argument(
        "--aux-role",
        action="append",
        default=[],
        help="Optional role name exempted from Z3 under-constrained core role warnings (repeatable).",
    )

    # Layer 5 options (optional live TypeDB Docker verification)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Enable Layer 5 live verification in a disposable typedb/typedb:<version> Docker container.",
    )
    parser.add_argument(
        "--typedb-version",
        default=DEFAULT_TYPEDB_VERSION,
        help=f"TypeDB 3.x Docker image tag for --live (default: {DEFAULT_TYPEDB_VERSION}).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Host port for disposable TypeDB container (default: {DEFAULT_PORT}; ports 1728-1732 forbidden).",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"Host address for live TypeDB connection (default: {DEFAULT_HOST}).",
    )
    parser.add_argument(
        "--no-docker",
        action="store_true",
        help="Connect to an already-running TypeDB 3.x instance on --host:--port instead of starting Docker.",
    )
    parser.add_argument(
        "--typedb-server-bin",
        default=os.environ.get("TYPEDB_SERVER_BIN") or None,
        help=(
            "Optional path to a local native TypeDB 3.x binary/distribution "
            "(typedb_server_bin, typedb.bat, or install dir) to run --live without Docker."
        ),
    )
    parser.add_argument(
        "--probes",
        default=None,
        help="Optional YAML file with user-defined positive-twin + negative TypeQL probes for --live.",
    )

    # Policy Bundle export for downstream graph / ingestion validator (TGV)
    parser.add_argument(
        "--rbox-rules",
        default=None,
        help="Optional YAML file defining RBox rules and schema-gap policies to embed in --emit-policy-bundle.",
    )
    parser.add_argument(
        "--emit-policy-bundle",
        default=None,
        help="Write a compiled, schema_hash-pinned Policy Bundle JSON after TBox validation succeeds.",
    )

    # Output options
    parser.add_argument(
        "--format",
        choices=("markdown", "json", "both"),
        default="markdown",
        help="Report output format (default: markdown).",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Write Markdown report to this file (stdout if omitted when format is markdown).",
    )
    parser.add_argument(
        "--json-output",
        default=None,
        help="Write JSON report to this file (stdout if omitted when format is json).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 if any WARNING is produced in addition to ERRORs.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress messages on stderr.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def run_validation(args: argparse.Namespace) -> ValidationReport:
    """Execute the configured validation pipeline and return a ``ValidationReport``."""
    if not args.paths and not args.git_repo:
        raise ValueError("Provide at least one .tql file/directory path or --git-repo.")
    if args.paths and args.git_repo:
        raise ValueError("Cannot combine positional local paths with --git-repo; choose one input mode.")

    if args.owl and not args.anchors:
        raise ValueError("--owl requires --anchors <anchors.yaml>.")
    if args.probes and not args.live:
        raise ValueError("--probes requires --live.")
    if args.diff_base_commit and not args.git_repo:
        raise ValueError("--diff-base-commit requires --git-repo.")
    if args.diff_base_path and args.git_repo:
        raise ValueError("Cannot combine --diff-base-path with --git-repo; use --diff-base-commit.")
    if (args.require_additive or args.require_new_owns_min_zero) and not (
        args.diff_base_commit or args.diff_base_path
    ):
        raise ValueError("--require-additive / --require-new-owns-min-zero requires --diff-base-commit or --diff-base-path.")

    if args.live:
        validate_port(args.port)
        validate_typedb_version(args.typedb_version)

    log = (lambda _msg: None) if args.quiet else (lambda msg: print(msg, file=sys.stderr))

    prereq_statuses = check_all_prerequisites(
        typeql_check_bin=args.typeql_check_bin,
        check_docker_daemon=bool(args.live and not args.no_docker and not args.typedb_server_bin),
    )
    for warn_msg in format_prerequisite_warnings(prereq_statuses):
        log(f"[WARNING] {warn_msg}")

    log("[LOAD] Loading TypeQL 3.x schema...")
    schema = load_schema(
        args.paths or None,
        git_repo=args.git_repo,
        commit=args.commit,
        git_path=args.git_path,
        recursive=args.recursive,
        include_pattern=args.include_pattern,
        exclude_pattern=args.exclude_pattern,
    )
    log(f"[LOAD] Loaded {len(schema.files)} file(s), {len(schema.types)} resolved type(s).")

    layers: list[LayerResult] = []

    log("[1] Running Layer 1: TypeQL 3 Grammar & Sequential State...")
    layers.append(run_layer1_syntax(
        schema,
        typeql_check_bin=args.typeql_check_bin,
        disallow_functions=args.disallow_functions,
    ))

    if args.anchors is not None:
        log("[2] Running Layer 2: OWL 2 DL & RO Semantics (Owlready2 + HermiT)...")
        layers.append(run_layer2_owl(
            schema,
            owl_files=args.owl,
            ro_owl_files=args.ro_owl,
            anchors_path=args.anchors,
        ))
    else:
        layers.append(LayerResult(
            id="layer2",
            name="Layer 2: OWL 2 DL & RO Semantics",
            tool="Owlready2 + HermiT",
            skipped=True,
            stats={"skipped": True, "reason": "Optional layer not enabled (pass --anchors / --owl)"},
        ))

    log("[3a] Running Layer 3a: Closed-World ASP & MUS (Clingo + clingexplaid)...")
    layers.append(run_layer3a_asp(schema, asp_rules_path=args.asp_rules))

    log("[3b] Running Layer 3b: SMT Cardinalities & Grounding (Z3)...")
    layers.append(run_layer3b_smt(schema, auxiliary_roles=args.aux_role))

    log("[4] Running Layer 4: Regex DFA & Schema Topology (interegular)...")
    layers.append(run_layer4_dfa_graph(schema))

    new_owns_pairs: list[tuple[str, str]] = []
    if args.diff_base_commit or args.diff_base_path:
        log("[DIFF] Loading base schema and running additive-evolution check...")
        base_schema = load_schema(
            args.diff_base_path or None,
            git_repo=args.git_repo,
            commit=args.diff_base_commit or "HEAD",
            git_path=args.git_path,
            recursive=args.recursive,
            include_pattern=args.include_pattern,
            exclude_pattern=args.exclude_pattern,
        )
        diff_res = run_schema_diff(
            base_schema,
            schema,
            require_additive=args.require_additive,
            require_new_owns_min_zero=args.require_new_owns_min_zero,
        )
        layers.append(diff_res)
        new_owns_pairs = [
            (item["owner"], item["attr"])
            for item in diff_res.extra.get("added_owns", [])
            if int(item.get("min_card", 0)) == 0
        ]

    if args.live:
        log(f"[5] Running Layer 5: Live TypeDB {args.typedb_version} on {args.host}:{args.port}...")
        layers.append(run_layer5_live(
            schema,
            typedb_version=args.typedb_version,
            host=args.host,
            port=args.port,
            manage_docker=not args.no_docker,
            typedb_server_bin=args.typedb_server_bin,
            probes_path=args.probes,
            auxiliary_roles=args.aux_role,
            new_owns_pairs=new_owns_pairs or None,
        ))
    else:
        layers.append(LayerResult(
            id="layer5",
            name="Layer 5: Live TypeDB",
            tool="Docker typedb/typedb",
            skipped=True,
            stats={"skipped": True, "reason": "Optional layer not enabled (pass --live)"},
        ))

    tbox_has_errors = any(lr.error_count > 0 for lr in layers if not lr.skipped)
    tbox_has_warnings = any(lr.warning_count > 0 for lr in layers if not lr.skipped)
    tbox_ok = (not tbox_has_errors) and (not args.strict or not tbox_has_warnings)

    if args.emit_policy_bundle or args.rbox_rules:
        owl_for_bundle = list(args.owl or []) + list(args.ro_owl or [])
        bundle = compile_policy_bundle(
            schema,
            rbox_path=args.rbox_rules,
            owl_files=owl_for_bundle or None,
        )
        if bundle.bundle_warnings:
            from typedb_schema_validator.models import Finding as _Finding

            pb_findings = [
                _Finding(
                    check="policy_bundle_warning",
                    severity="WARNING",
                    target="policy_bundle",
                    detail=wmsg,
                )
                for wmsg in bundle.bundle_warnings
            ]
            layers.append(LayerResult(
                id="policy_bundle",
                name="Policy Bundle Compilation",
                tool="TSV PolicyBundle compiler",
                stats={
                    "warnings": len(pb_findings),
                    "unresolved_owl_guards": len(bundle.owl_import_guards_unresolved),
                },
                findings=pb_findings,
            ))
            for wmsg in bundle.bundle_warnings:
                log(f"[WARNING] {wmsg}")

        tbox_has_errors = any(lr.error_count > 0 for lr in layers if not lr.skipped)
        tbox_has_warnings = any(lr.warning_count > 0 for lr in layers if not lr.skipped)
        tbox_ok = (not tbox_has_errors) and (not args.strict or not tbox_has_warnings)

        if args.emit_policy_bundle and tbox_ok:
            bpath = save_policy_bundle(bundle, args.emit_policy_bundle)
            log(f"[BUNDLE] Emitted Policy Bundle ({bundle.schema_hash[:12]}) -> {bpath}")
        elif args.emit_policy_bundle and not tbox_ok:
            log("[BUNDLE] Skipping Policy Bundle emission: schema/bundle validation did not pass.")
            if not tbox_has_errors and not args.strict:
                raise RuntimeError("Policy bundle emission refused due to validation failure.")
            if not any(lr.error_count > 0 for lr in layers if not lr.skipped) and args.strict:
                # Ensure report exit code is non-zero under --strict when warnings block bundle emission
                pass

    return ValidationReport(
        schema=schema,
        layers=layers,
        prerequisites=[st.to_dict() for st in prereq_statuses],
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.check_env:
        statuses = check_all_prerequisites(
            typeql_check_bin=args.typeql_check_bin,
            check_docker_daemon=True,
        )
        print(format_prerequisite_table(statuses))
        return 0 if all(st.available for st in statuses) else 1

    try:
        report = run_validation(args)
    except (ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    md_text: str | None = None
    json_text: str | None = None

    if args.format in ("markdown", "both"):
        md_text = render_markdown(report)
        if args.output:
            out_p = Path(args.output)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(md_text, encoding="utf-8")
        else:
            sys.stdout.write(md_text)

    if args.format in ("json", "both"):
        json_text = render_json(report)
        if args.json_output:
            j_p = Path(args.json_output)
            j_p.parent.mkdir(parents=True, exist_ok=True)
            j_p.write_text(json_text, encoding="utf-8")
        elif args.format == "json" or args.output:
            sys.stdout.write(json_text)
        else:
            # format == "both" with neither -o nor --json-output: emit JSON separator to stdout as well
            sys.stdout.write("\n" + json_text)

    return report.exit_code(strict=args.strict)


if __name__ == "__main__":
    raise SystemExit(main())
