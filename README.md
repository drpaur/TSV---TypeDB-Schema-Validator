# typedb-schema-validator

A general-purpose, multi-layer formal and live validator for **TypeDB 3.x (TypeQL 3)** schemas.

## What It Does

`typedb-schema-validator` verifies TypeDB 3.x schemas across **five complementary formal and runtime verification layers** before data ingestion, catching syntax defects, ontological contradictions, unreachable roles, cardinality conflicts, broken `@regex` constraints, and engine-level runtime rejections in one automated pipeline:

1. **Sequential TypeQL 3 State & Grammar (Layer 1):** Simulates `define`, `redefine`, and `undefine` blocks in load order, cross-checks declarations against the resolved end-state, tracks `fun`/`rule` lifecycles, and runs the official `typeql-check` Rust grammar parser when installed.
2. **OWL 2 DL Ontological Reasoning (Layer 2, `--owl` + `--anchors`):** Projects entity hierarchies (with automatic sibling `owl:AllDisjoint` axioms) and anchored relations into OWL 2 DL and proves consistency, domain/range compatibility, symmetry, and transitivity using `owlready2` + **HermiT** (e.g., against BFO 2020 and OBO RO, or any custom OWL ontology).
3. **Closed-World ASP Invariants & MUS (Layer 3a, Clingo + `clingexplaid`):** Verifies closed-world structural rules (inheritance cycles, cross-kind inheritance, bad `relates ... as ...` role overrides, unplayable/roleless relations, `owns` shadowing, keyless concrete types), supports custom YAML rules, and extracts Minimal Unsatisfiable Subsets (MUS) when hard constraints fail.
4. **SMT Cardinalities & Multi-Level Grounding (Layer 3b, Z3):** Proves arithmetic satisfiability of `@card`/`@key` constraints across inheritance and relation roles (`unsat_core`), flags under-constrained core roles, and checks well-founded grounding depth to detect ungroundable mandatory-role cycles across reified relations.
5. **Automata & Graph Topology (Layer 4, `interegular` + `networkx`) + Live TypeDB Verification (Layer 5, `--live`):** Analyzes `@regex` patterns as DFAs (empty language, empty-string/whitespace acceptance, overlapping branches), validates the inheritance DAG, and—with `--live`—spins up a disposable `typedb/typedb:<version>` Docker container to commit the schema, instantiate **every** concrete entity and relation, run automatically synthesized DFA positive/negative `@regex` probes, and execute user-defined paired negative probes.

Outputs clean **English Markdown** and **JSON** reports (`--format markdown|json|both`) with CI-friendly exit codes (`0` pass, `1` validation failure, `2` configuration/CLI error).

---

## Validation Layers Overview

| Layer | Engine | Trigger | What It Verifies |
| :--- | :--- | :--- | :--- |
| **Layer 1** | Built-in TypeQL 3 parser + `typeql-check` | Always | `define`/`redefine`/`undefine` evolution, kind consistency, `fun`/`rule` lifecycle, official Rust grammar |
| **Layer 2** | `owlready2` + **HermiT** | `--owl` + `--anchors` | OWL 2 DL / BFO 2020 consistency, sibling `owl:AllDisjoint`, RO domain/range, symmetry & transitivity |
| **Layer 3a** | **Clingo** + `clingexplaid` | Always | Closed-world invariants, MUS extraction, optional YAML `forbidden_players` / `asp_rules` / `allowlist` |
| **Layer 3b** | **Z3** SMT (`unsat_core`) | Always | `@card`/`@key` compatibility, finite relation satisfiability, under-constrained roles, reification grounding & cycles |
| **Layer 4** | `interegular` + `networkx` | Always | Inheritance DAG cycles, abstract without concrete, unowned attributes, `@values` collisions, `@regex` DFA analysis |
| **Layer 5** | Docker `typedb/typedb:<version>` | `--live` | Disposable container schema load, catalog census, exhaustive concrete entity/relation instantiation, automatic DFA `@regex` live tests, YAML negative probes |

---

## Installation & Mandatory External Prerequisites

All Python solver and driver packages (`clingo`, `clingexplaid`, `z3-solver`, `interegular`, `networkx`, `PyYAML`, `owlready2`, `typedb-driver`) are installed automatically as core dependencies:

```bash
pip install typedb-schema-validator
```

From source in editable mode:

```bash
pip install -e ".[dev]"
```

### Mandatory External Prerequisites

For full 5-layer verification, the following external tools are **mandatory**. During installation (`setup.py`) and at runtime, `typedb-schema-validator` checks for them and emits an explicit **WARNING** naming any missing layer if one is unavailable:

- **Layer 1 (`typeql-check`)**: External TypeQL 3 Rust grammar binary (`typeql-check` on `PATH`, `TYPEQL_CHECK_BIN` env var, or `--typeql-check-bin`). If missing, Layer 1 emits a `WARNING` (`typeql_check_not_found`) and falls back to the built-in Python parser.
- **Layer 2 (`java >= 11`)**: Java Runtime Environment (**JRE 11+**) on `PATH` for HermiT. If missing when `--anchors`/`--owl` is used, Layer 2 emits a `WARNING` (`java_prerequisite_missing`) and is skipped instead of crashing.
- **Layer 5 (`docker`)**: Docker CLI on `PATH` with a running **Docker daemon** (`typedb/typedb:<version>`, e.g. `3.14.1`). If missing or unreachable when `--live` is used, Layer 5 emits a `WARNING` (`docker_prerequisite_missing`) and is skipped cleanly.

Verify your environment at any time with:

```bash
typeql-validator --check-env
```

---

## Quick Start

### 1. Validate a Plain TypeQL 3 Schema (No Ontology Required)

```bash
typeql-validator examples/simple_social
```

With custom ASP rules and JSON + Markdown reports:

```bash
typeql-validator examples/simple_social \
  --asp-rules examples/simple_social/custom_asp_rules.yaml \
  --format both \
  -o report.md \
  --json-output report.json
```

### 2. Validate from a Local Git Repository (Strictly Read-Only)

```bash
typeql-validator --git-repo /path/to/repo --commit main --git-path schema/ \
  --include-pattern "^(0[1-9]|N\d+)_.*\.tql$"
```

### 3. Validate with BFO 2020 + RO OWL 2 DL Reasoning (Layer 2)

```bash
typeql-validator examples/bfo_biomedical/schema.tql \
  --owl examples/bfo_biomedical/mini_bfo_ro.owl \
  --anchors examples/bfo_biomedical/anchors.yaml
```

### 4. Live TypeDB 3.x Container Verification (Layer 5)

```bash
typeql-validator examples/simple_social \
  --live \
  --typedb-version 3.14.1 \
  --port 1799 \
  --probes examples/simple_social/negative_probes.yaml
```

> **Note:** Ports `1728`–`1732` are reserved and strictly forbidden by the live runner to prevent accidental interference with local TypeDB installations.

---

## YAML Configuration Formats

### OWL Anchors (`--anchors anchors.yaml`)

```yaml
owl_files:
  - bfo-core.owl
ro_owl_files:
  - ro.owl
sibling_disjointness: true
auxiliary_roles:
  - context_role
entities:
  person: BFO_0000040
  process_event: BFO_0000015
relations:
  participates_in:
    property: RO_0000056
    domain_role: participant
    range_role: process
    severity: ERROR
```

### Custom ASP Rules (`--asp-rules custom_asp_rules.yaml`)

```yaml
forbidden_players:
  - name: org_cannot_be_admin
    severity: ERROR
    relation: admin_membership
    role: admin
    player: organization
    include_subtypes: false
    message: "Organizations cannot directly play admin."

asp_rules: |
  info(reified_relation, R, Rel) :-
      type(R, relation, 0),
      eff_plays(R, Rel, _).

allowlist:
  - check: keyless_concrete_type
    target: helper_entity -> entity
    reason: "Transient value holder"
```

### Live Negative Probes (`--probes negative_probes.yaml`)

```yaml
setup_queries:
  - |
    insert $p isa person, has user_id "U1", has created_at 2026-01-01T00:00:00, has handle "@u1";

negative_probes:
  - name: reject_abstract_actor
    expected_code: "[INF11]"
    expected_pattern: "(?is)\\[INF11\\].*actor"
    twin_query: |
      insert $p isa person, has user_id "T1", has created_at 2026-01-01T00:00:00, has handle "@t1";
    neg_query: |
      insert $a isa actor, has user_id "B1", has created_at 2026-01-01T00:00:00;
```

---

## Exit Codes

| Exit Code | Meaning |
| :--- | :--- |
| `0` | Validation passed (`0` errors; and `0` warnings when `--strict` is set; or all prerequisites present for `--check-env`) |
| `1` | Validation failed (`>= 1` `ERROR`, or `>= 1` `WARNING` with `--strict`; or missing prerequisite for `--check-env`) |
| `2` | Invalid CLI arguments, missing files/dependencies, or forbidden port |

---

## Development & Testing

```bash
pytest -v
```

Skip live Docker tests in offline environments:

```bash
pytest -v -m "not live"
```
