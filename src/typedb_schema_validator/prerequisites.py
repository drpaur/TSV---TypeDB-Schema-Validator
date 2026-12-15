"""External prerequisite checks and warning formatting for typedb-schema-validator."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class PrerequisiteStatus:
    """Availability status of an external runtime prerequisite."""

    name: str
    layer: str
    available: bool
    detail: str
    install_hint: str

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "layer": self.layer,
            "available": self.available,
            "detail": self.detail,
            "install_hint": self.install_hint,
        }


def parse_java_major_version(version_output: str) -> int | None:
    """Parse major Java version from ``java -version`` output (handling ``1.8`` -> 8 and ``11+``)."""
    m = re.search(r'version\s+"(\d+)(?:\.(\d+))?', version_output)
    if not m:
        return None
    major = int(m.group(1))
    if major == 1 and m.group(2):
        return int(m.group(2))
    return major


def check_typeql_check(explicit_path: str | Path | None = None) -> PrerequisiteStatus:
    """Check whether the ``typeql-check`` external binary is available."""
    hint = "Place the 'typeql-check' binary on PATH or set TYPEQL_CHECK_BIN / --typeql-check-bin."
    if explicit_path is not None:
        p = Path(explicit_path)
        if p.exists() and p.is_file():
            return PrerequisiteStatus(
                name="typeql-check",
                layer="Layer 1",
                available=True,
                detail=str(p),
                install_hint=hint,
            )
        return PrerequisiteStatus(
            name="typeql-check",
            layer="Layer 1",
            available=False,
            detail=f"Configured binary not found: {p}",
            install_hint=hint,
        )

    env_val = os.environ.get("TYPEQL_CHECK_BIN", "").strip()
    if env_val:
        p = Path(env_val)
        if p.exists() and p.is_file():
            return PrerequisiteStatus(
                name="typeql-check",
                layer="Layer 1",
                available=True,
                detail=str(p),
                install_hint=hint,
            )

    on_path = shutil.which("typeql-check")
    if on_path:
        return PrerequisiteStatus(
            name="typeql-check",
            layer="Layer 1",
            available=True,
            detail=on_path,
            install_hint=hint,
        )

    return PrerequisiteStatus(
        name="typeql-check",
        layer="Layer 1",
        available=False,
        detail="Not found on PATH or TYPEQL_CHECK_BIN",
        install_hint=hint,
    )


def check_java(min_major: int = 11) -> PrerequisiteStatus:
    """Check whether a Java Runtime Environment >= ``min_major`` is available on PATH."""
    hint = f"Install OpenJDK / Eclipse Temurin JRE {min_major}+ and ensure 'java' is on PATH."
    java_exe = shutil.which("java")
    if not java_exe:
        return PrerequisiteStatus(
            name=f"java (>={min_major})",
            layer="Layer 2",
            available=False,
            detail="'java' executable not found on PATH",
            install_hint=hint,
        )

    try:
        proc = subprocess.run(
            [java_exe, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
        out = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
        major = parse_java_major_version(out)
        if major is None:
            return PrerequisiteStatus(
                name=f"java (>={min_major})",
                layer="Layer 2",
                available=False,
                detail=f"Could not parse version from '{java_exe} -version'",
                install_hint=hint,
            )
        if major < min_major:
            return PrerequisiteStatus(
                name=f"java (>={min_major})",
                layer="Layer 2",
                available=False,
                detail=f"Found Java {major} at {java_exe}, but JRE {min_major}+ is required",
                install_hint=hint,
            )
        return PrerequisiteStatus(
            name=f"java (>={min_major})",
            layer="Layer 2",
            available=True,
            detail=f"Java {major} ({java_exe})",
            install_hint=hint,
        )
    except Exception as exc:  # noqa: BLE001
        return PrerequisiteStatus(
            name=f"java (>={min_major})",
            layer="Layer 2",
            available=False,
            detail=f"Failed to run '{java_exe} -version': {exc}",
            install_hint=hint,
        )


def check_docker(check_daemon: bool = True) -> PrerequisiteStatus:
    """Check whether Docker CLI is on PATH and (optionally) the daemon is reachable."""
    hint = "Install Docker Desktop / Docker Engine, ensure 'docker' is on PATH, and start the daemon."
    docker_exe = shutil.which("docker")
    if not docker_exe:
        return PrerequisiteStatus(
            name="docker",
            layer="Layer 5",
            available=False,
            detail="'docker' executable not found on PATH",
            install_hint=hint,
        )

    if not check_daemon:
        return PrerequisiteStatus(
            name="docker",
            layer="Layer 5",
            available=True,
            detail=docker_exe,
            install_hint=hint,
        )

    try:
        proc = subprocess.run(
            [docker_exe, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip().replace("\n", " ")
            return PrerequisiteStatus(
                name="docker",
                layer="Layer 5",
                available=False,
                detail=f"Docker daemon unreachable: {err[:200] or 'docker info failed'}",
                install_hint=hint,
            )
        ver = proc.stdout.strip() or "running"
        return PrerequisiteStatus(
            name="docker",
            layer="Layer 5",
            available=True,
            detail=f"Docker {ver} ({docker_exe})",
            install_hint=hint,
        )
    except Exception as exc:  # noqa: BLE001
        return PrerequisiteStatus(
            name="docker",
            layer="Layer 5",
            available=False,
            detail=f"Failed to query Docker daemon: {exc}",
            install_hint=hint,
        )


def check_all_prerequisites(
    *,
    typeql_check_bin: str | Path | None = None,
    check_docker_daemon: bool = True,
) -> list[PrerequisiteStatus]:
    """Check all mandatory external prerequisites for Layers 1, 2, and 5."""
    return [
        check_typeql_check(typeql_check_bin),
        check_java(min_major=11),
        check_docker(check_daemon=check_docker_daemon),
    ]


def format_prerequisite_warnings(statuses: Sequence[PrerequisiteStatus]) -> list[str]:
    """Format human-readable warning lines for missing prerequisites."""
    warnings_out: list[str] = []
    for st in statuses:
        if not st.available:
            warnings_out.append(
                f"Missing external prerequisite '{st.name}' ({st.layer} unavailable/degraded): "
                f"{st.detail}. {st.install_hint}"
            )
    return warnings_out


def format_prerequisite_table(statuses: Sequence[PrerequisiteStatus]) -> str:
    """Format a plain-text status table for ``typeql-validator --check-env``."""
    lines = [
        "External Prerequisites Status:",
        "-" * 78,
        f"{'Prerequisite':<16} {'Layer':<10} {'Status':<10} Detail",
        "-" * 78,
    ]
    for st in statuses:
        tag = "OK" if st.available else "MISSING"
        lines.append(f"{st.name:<16} {st.layer:<10} {tag:<10} {st.detail}")
    lines.append("-" * 78)
    warns = format_prerequisite_warnings(statuses)
    if warns:
        lines.append("")
        for w in warns:
            lines.append(f"WARNING: {w}")
    else:
        lines.append("All external prerequisites are available.")
    return "\n".join(lines)
