"""English Markdown and JSON report formatters for typedb-schema-validator."""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass, field
from typing import Any

from typedb_schema_validator.models import LayerResult, TypeSchema


@dataclass
class ValidationReport:
    """Aggregated multi-layer validation report."""

    schema: TypeSchema
    layers: list[LayerResult]
    generated_at: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    prerequisites: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_errors(self) -> int:
        return sum(layer.error_count for layer in self.layers)

    @property
    def total_warnings(self) -> int:
        return sum(layer.warning_count for layer in self.layers)

    @property
    def total_info(self) -> int:
        return sum(layer.info_count for layer in self.layers)

    @property
    def overall_status(self) -> str:
        if self.total_errors > 0:
            return "FAIL"
        if self.total_warnings > 0:
            return "WARN"
        return "PASS"

    def exit_code(self, *, strict: bool = False) -> int:
        if self.total_errors > 0:
            return 1
        if strict and self.total_warnings > 0:
            return 1
        return 0

    def to_dict(self) -> dict[str, Any]:
        entities = sum(1 for v in self.schema.types.values() if v["kind"] == "entity")
        relations = sum(1 for v in self.schema.types.values() if v["kind"] == "relation")
        attributes = sum(1 for v in self.schema.types.values() if v["kind"] == "attribute")
        return {
            "report_format_version": "1.0",
            "generated_at": self.generated_at,
            "source": {
                "location": self.schema.source,
                "git_commit": self.schema.git_commit,
                "files": [f.path for f in self.schema.files],
                "type_counts": {
                    "total": len(self.schema.types),
                    "entities": entities,
                    "relations": relations,
                    "attributes": attributes,
                },
            },
            "summary": {
                "overall_status": self.overall_status,
                "errors": self.total_errors,
                "warnings": self.total_warnings,
                "info": self.total_info,
            },
            "prerequisites": self.prerequisites,
            "layers": [layer.to_dict() for layer in self.layers],
        }


def _fmt_findings_table(layer: LayerResult) -> list[str]:
    if not layer.findings:
        return ["_No findings (0 errors / 0 warnings)._"]
    lines = ["| Severity | Check | Target | Detail |", "| :--- | :--- | :--- | :--- |"]
    for f in layer.findings:
        tgt = f.target.replace("|", "\\|")
        det = f.detail.replace("|", "\\|")
        lines.append(f"| `{f.severity}` | `{f.check}` | `{tgt}` | {det} |")
    return lines


def _fmt_probe_results(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return []
    lines = [
        "**Custom Negative Probes:**",
        "",
        "| Probe | Expected Code | Measured Codes | Query Echo | Twin Result | Verdict |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for r in rows:
        exp_c = str(r.get("expected_code", "-")).replace("|", "\\|")
        got_c = str(r.get("measured_codes", "-")).replace("|", "\\|")
        echo_s = str(r.get("has_query_echo", "-"))
        twin = str(r.get("twin_result", "-")).replace("|", "\\|")
        lines.append(f"| `{r['name']}` | `{exp_c}` | `{got_c}` | {echo_s} | {twin} | **{r['verdict']}** |")
    lines.append("")
    return lines


def render_markdown(report: ValidationReport) -> str:
    """Render a ``ValidationReport`` as a clean English Markdown document."""
    schema = report.schema
    entities = sum(1 for v in schema.types.values() if v["kind"] == "entity")
    relations = sum(1 for v in schema.types.values() if v["kind"] == "relation")
    attributes = sum(1 for v in schema.types.values() if v["kind"] == "attribute")

    md: list[str] = [
        f"# TypeDB 3.x Schema Validation Report (`{report.overall_status}`)",
        "",
        f"- **Generated:** {report.generated_at}",
        f"- **Source:** `{schema.source}`",
    ]
    if schema.git_commit:
        md.append(f"- **Git Commit:** `{schema.git_commit}`")
    md.extend([
        f"- **Schema Files:** {len(schema.files)}",
        f"- **Resolved Types:** {len(schema.types)} ({entities} entities, {relations} relations, {attributes} attributes)",
        f"- **Totals:** {report.total_errors} error(s), {report.total_warnings} warning(s), {report.total_info} info",
    ])
    missing_prereqs = [p for p in report.prerequisites if not p.get("available", True)]
    if missing_prereqs:
        md.append(
            "- **Missing External Prerequisites:** "
            + ", ".join(f"`{p['name']}` ({p['layer']})" for p in missing_prereqs)
        )
    md.extend([
        "",
        "## Layer Summary",
        "",
        "| Layer | Tool | Errors | Warnings | Info | Status |",
        "| :--- | :--- | ---: | ---: | ---: | :--- |",
    ])

    for layer in report.layers:
        md.append(
            f"| {layer.name} | {layer.tool} | {layer.error_count} | {layer.warning_count} | {layer.info_count} | **{layer.status}** |"
        )

    for layer in report.layers:
        md.extend(["", "---", f"## {layer.name} ({layer.tool})", ""])
        if layer.skipped:
            reason = layer.stats.get("reason", "Skipped")
            md.append(f"_Skipped: {reason}._")
            if layer.findings:
                md.append("")
                md.extend(_fmt_findings_table(layer))
            continue

        md.append("**Statistics:**")
        for k, v in layer.stats.items():
            md.append(f"- `{k}`: `{v}`")
        md.append("")

        probe_rows = layer.extra.get("probe_results") or []
        if probe_rows:
            md.extend(_fmt_probe_results(probe_rows))

        md.extend(_fmt_findings_table(layer))

        removed = layer.extra.get("removed_types") or []
        if removed:
            md.append("")
            md.append(
                f"**Types removed via `undefine` ({len(removed)}):** "
                + ", ".join(f"`{t}`" for t in removed)
            )

        mus_list = layer.extra.get("mus") or []
        if mus_list:
            md.append("")
            md.append("**Minimal Unsatisfiable Subsets (MUS):**")
            for mus in mus_list[:5]:
                md.append(f"- `{mus}`")

    md.append("")
    return "\n".join(md)


def render_json(report: ValidationReport) -> str:
    """Render a ``ValidationReport`` as formatted JSON."""
    return json.dumps(report.to_dict(), indent=2) + "\n"
