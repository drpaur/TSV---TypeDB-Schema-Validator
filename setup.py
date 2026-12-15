"""Setuptools hook that checks mandatory external prerequisites at install time."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import warnings

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.develop import develop
from setuptools.command.egg_info import egg_info
from setuptools.command.install import install


def _warn_missing_external_prerequisites() -> None:
    missing: list[str] = []

    tql_env = os.environ.get("TYPEQL_CHECK_BIN", "").strip()
    has_tql = bool(
        (tql_env and os.path.isfile(tql_env)) or shutil.which("typeql-check")
    )
    if not has_tql:
        missing.append(
            "typeql-check (Layer 1 official TypeQL 3 Rust grammar check will be unavailable; "
            "place 'typeql-check' on PATH or set TYPEQL_CHECK_BIN)"
        )

    java_exe = shutil.which("java")
    java_ok = False
    if java_exe:
        try:
            res = subprocess.run(
                [java_exe, "-version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            out = (res.stderr or "") + "\n" + (res.stdout or "")
            m = re.search(r'version\s+"(\d+)(?:\.(\d+))?', out)
            if m:
                major = int(m.group(1))
                if major == 1 and m.group(2):
                    major = int(m.group(2))
                java_ok = major >= 11
        except Exception:  # noqa: BLE001
            java_ok = False
    if not java_ok:
        missing.append(
            "Java JRE 11+ (Layer 2 OWL 2 DL / HermiT reasoning will be unavailable; "
            "install Temurin/OpenJDK 11+ on PATH)"
        )

    if not shutil.which("docker"):
        missing.append(
            "Docker CLI (Layer 5 live TypeDB 3.x container verification will be unavailable; "
            "install Docker Desktop / Docker Engine on PATH)"
        )

    if missing:
        lines = [
            "",
            "WARNING [typedb-schema-validator]: Missing mandatory external prerequisite(s):",
            *[f"  - {item}" for item in missing],
            "Run 'typeql-validator --check-env' after installation for full diagnostics.",
            "",
        ]
        msg = "\n".join(lines)
        warnings.warn(msg, UserWarning, stacklevel=2)
        sys.stderr.write(msg)


def _with_check(cmd_cls: type) -> type:
    class _CheckedCommand(cmd_cls):
        def run(self) -> None:
            _warn_missing_external_prerequisites()
            super().run()

    return _CheckedCommand


setup(
    cmdclass={
        "egg_info": _with_check(egg_info),
        "build_py": _with_check(build_py),
        "develop": _with_check(develop),
        "install": _with_check(install),
    }
)
