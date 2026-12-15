# typedb-schema-validator

A general-purpose, multi-layer formal and live validator for **TypeDB 3.x (TypeQL 3)** schemas.

`typedb-schema-validator` combines complementary formal methods—grammar parsing, optional OWL 2 DL reasoning, Answer Set Programming (ASP) with Minimal Unsatisfiable Subsets (MUS), SMT cardinality & grounding verification, DFA regex analysis, graph topology checks, and optional disposable TypeDB 3.x Docker runtime testing—into a single CLI (`typeql-validator`) and Python library.

## Validation Layers

| Layer | Engine | Required? | What It Verifies |
| :--- | :--- | :--- | :--- |
| **Layer 1** | Built-in TypeQL 3 parser + optional `typeql-check` | Core | `define`/`redefine`/`undefine` sequential evolution, declaration kind consistency, `fun`/`rule` lifecycle, raw-vs-endstate parity |
| **Layer 2** | `owlready2` + **HermiT** (`--owl` & `--anchors`) | Optional (`[owl]`) | BFO 2020 / custom OWL 2 DL taxonomy consistency, automatic sibling `owl:AllDisjoint`, RO/ObjectProperty domain/range compatibility, `SymmetricProperty` & `TransitiveProperty` player checks |
| **Layer 3a** | **Clingo** + `clingexplaid` | Core | Closed-world structural invariants (cycles, unknown parents, cross-kind inheritance, bad role overrides, unplayable/roleless relations, `owns` shadowing, keyless concrete types), MUS extraction, optional YAML rules |
| **Layer 3b** | **Z3** SMT (`unsat_core`) | Core | Cardinality bounds (`@card`), inherited `owns`/`@key` compatibility, finite relation satisfiability, under-constrained core roles, multi-level reification grounding & mandatory-role cycle detection |
| **Layer 4** | `interegular` + `networkx` | Core | Inheritance DAG cycles, abstract types without concrete subtypes, unowned attributes, `@values` collisions/duplicates, `@regex` empty-string/whitespace/unsatisfiability/branch-overlap analysis |
| **Layer 5** | Docker `typedb/typedb:<version>` (`--live`) | Optional (`[live]`) | Disposable container schema load, catalog census, generic live instantiation of every concrete entity & relation (including multi-level reification), automatic DFA-driven live `@regex` positive/negative probes, optional YAML negative probes |

---

## Installation

### Core (Layers 1, 3a, 3b, 4)

```bash
pip install typedb-schema-validator
```

### With Optional OWL 2 DL (Layer 2) and Live TypeDB (Layer 5) Extras

```bash
pip install "typedb-schema-validator[all]"
```

From source in editable mode:

```bash
pip install -e ".[all,dev]"
```

**External prerequisites for optional layers:**
- **Layer 1 (`typeql-check`)**: Optional external binary (`TYPEQL_CHECK_BIN` or on `PATH`).
- **Layer 2 (`[owl]`)**: Java Runtime Environment (JRE 11+) on `PATH` for HermiT.
- **Layer 5 (`[live]`)**: Docker daemon running locally (`typedb/typedb:<version>`, e.g. `3.14.1`).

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
typeql-validator --git-repo /path/to/repo --commit main --git-path schema/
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
| `0` | Validation passed (`0` errors; and `0` warnings when `--strict` is set) |
| `1` | Validation failed (`>= 1` `ERROR`, or `>= 1` `WARNING` with `--strict`) |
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
