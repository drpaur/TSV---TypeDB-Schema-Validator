# Live TypeDB 3.x Verification Guide (TSV)

`typedb-schema-validator` (TSV) runs **80 offline tests** with `-m "not live"` and **4 live integration tests** marked `@pytest.mark.live` against a real **TypeDB 3.14.1** server.

Docker Desktop is **not required** locally. You can choose whichever backend fits your machine and RAM budget.

## What the 4 Live Tests Verify

| Test ID | What It Checks |
| :--- | :--- |
| `tests/test_layer5_live.py::test_live_docker_simple_social_and_bfo` | Commits `simple_social` (with custom negative probes) and `bfo_biomedical` schemas, instantiates all concrete entities & relations, and verifies positive/negative `@regex` probes |
| `tests/test_layer5_live.py::test_live_docker_new_owns_relation_with_plays_card_0_1` | Verifies additive `owns` probes (with and without value) on relations whose players carry `@card(0..1)` |
| `tests/test_owl_import_guards.py::test_live_owl_import_traps_schema_passes_tsv_layers_1_to_5` | End-to-end CLI run of `examples/owl_import_traps` through Layers 1–5 and Policy Bundle export |
| `tests/test_policy_bundle.py::test_live_biomedical_clinical_example_passes_tsv_layers_1_to_5` | End-to-end CLI run of `examples/biomedical_clinical` through Layers 1–5 and Policy Bundle export |

All live tests create and delete a disposable database named `typeql_val_tmp`.

## Port Safety Guard

- Default port: **`1799`** (bind address `127.0.0.1`)
- Forbidden reserved ports: **`1728–1732`** (always rejected with `ValueError` / exit code `2` so running production or development instances on standard TypeDB ports are never touched)
- Override port via CLI `--port <N>` or env var `TYPEDB_LIVE_PORT=<N>` (must be in `1024..65535` and outside `1728–1732`).

## Mode 1 — GitHub Actions CI (0 MB Local RAM, Recommended)

Every push/PR to `main` (and manual `workflow_dispatch`) runs both:

- `offline-tests` on Python `3.11` and `3.12` (`pytest -v -m "not live"`)
- `live-tests` on `ubuntu-latest` against `typedb/typedb:3.14.1` (`pytest -v -m live`)

You do not need Docker running locally to get full live verification.

## Mode 2 — Local Native TypeDB 3.x Binary (Low RAM, No Docker)

TypeDB 3.x is a Rust binary. Running it natively avoids the multi-GB Docker Desktop / WSL2 VM overhead.

Download and extract the official TypeDB 3.14.1 archive for your OS (e.g., `typedb-all-windows-3.14.1.zip` or the Linux/macOS archive). You can point TSV at:

- the extracted distribution directory (preferred — TSV automatically picks `server/typedb_server_bin[.exe]` directly so shutdown leaves no orphan processes on Windows),
- the wrapper script (`typedb.bat` / `typedb`), or
- the direct `typedb_server_bin[.exe]` executable.

**CLI:**

```powershell
# PowerShell
typeql-validator path\to\schema --live --typedb-server-bin C:\path\to\typedb-all-windows-3.14.1 --port 1799
```

```bash
# Bash
typeql-validator path/to/schema --live --typedb-server-bin /path/to/typedb-all-linux-3.14.1 --port 1799
```

**Pytest (all 4 live tests):**

```powershell
# PowerShell
$env:TYPEDB_SERVER_BIN = "C:\path\to\typedb-all-windows-3.14.1"
pytest -v -m live
```

```bash
# Bash
TYPEDB_SERVER_BIN=/path/to/typedb-all-linux-3.14.1 pytest -v -m live
```

### Low-RAM & Isolation Flags Applied Automatically

When `TYPEDB_SERVER_BIN` / `--typedb-server-bin` is used, TSV spawns the disposable server in a temporary `data/` + `logs/` directory (deleted automatically on exit) with:

```text
--server.listen-address=127.0.0.1:1799
--server.http.enabled=false
--server.admin.enabled=false
--diagnostics.monitoring.enabled=false
--diagnostics.reporting.metrics=false
--diagnostics.reporting.errors=false
--storage.data-directory=<temp>/data
--logging.directory=<temp>/logs
--storage.rocksdb.cache-size=64mb
--storage.rocksdb.write-buffers-limit=32mb
```

## Mode 3 — External Already-Running TypeDB Instance

If you prefer to start one lightweight native TypeDB server manually and reuse it across multiple runs:

```powershell
# Terminal 1 (PowerShell): start a tiny disposable instance on 127.0.0.1:1799
.\server\typedb_server_bin.exe `
  --server.listen-address=127.0.0.1:1799 `
  --server.http.enabled=false `
  --server.admin.enabled=false `
  --diagnostics.monitoring.enabled=false `
  --storage.data-directory=$env:TEMP\typedb_test_data `
  --logging.directory=$env:TEMP\typedb_test_logs `
  --storage.rocksdb.cache-size=64mb `
  --storage.rocksdb.write-buffers-limit=32mb

# Terminal 2 (PowerShell): run live tests or CLI against it
$env:TYPEDB_LIVE_EXTERNAL = "1"
pytest -v -m live
typeql-validator path\to\schema --live --no-docker --port 1799
```

```bash
# Bash
TYPEDB_LIVE_EXTERNAL=1 pytest -v -m live
typeql-validator path/to/schema --live --no-docker --port 1799
```

## Mode 4 — Local Docker (Default Fallback)

When neither `TYPEDB_SERVER_BIN` nor `TYPEDB_LIVE_EXTERNAL=1` is set and Docker is running locally:

```bash
pytest -v -m live
typeql-validator path/to/schema --live --typedb-version 3.14.1 --port 1799
```

TSV starts a disposable `typedb/typedb:3.14.1` container mapped to `127.0.0.1:1799:1729` and removes it automatically with `docker rm -f` when finished.

## Troubleshooting

- **`Native TypeDB server exited prematurely`:** Check the stderr included in the error message — most commonly port `1799` is already in use, or the server path points to a wrapper script without a matching TypeDB version.
- **`Refusing TypeDB port 1729`:** Ports `1728–1732` are intentionally blocked. Pick `1799` (default) or another free port in `1024..65535`.
- **`Layer 5 skipped: docker_prerequisite_missing`:** Expected on the CLI when neither Docker nor `--typedb-server-bin` / `--no-docker` is configured. Run `typeql-validator --check-env` to inspect available prerequisites.
