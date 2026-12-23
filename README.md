# typedb-schema-validator

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![TypeDB 3.x / TypeQL 3](https://img.shields.io/badge/TypeDB-3.x%20%7C%20TypeQL%203-blueviolet.svg)](https://typedb.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Verification: 5-Layer Formal + Live](https://img.shields.io/badge/Verification-5--Layer%20Formal%20%2B%20Live-brightgreen.svg)](#everything-tested--and-how)

A general-purpose, multi-layer **formal & live validator** for **TypeDB 3.x (TypeQL 3)** schemas.

Instead of trusting a single parser, `typedb-schema-validator` verifies your `.tql` schema across **five complementary formalisms and a disposable TypeDB 3.x container** before any data ingestion happens—catching ontological contradictions, unreachable roles, cardinality conflicts, ungroundable reification cycles, broken `@regex` patterns, and runtime engine rejections in one automated pipeline.

![TypeDB Schema Validator (TSV) Pipeline](docs/tsv_pipeline_linkedin.png)

> **Scope Note — Native TypeDB Checks vs. Meta-Invariants Beyond TypeDB:**
> TypeDB itself natively validates TypeQL 3 syntax, **inheritance cycles**, unknown supertypes, and cross-kind inheritance at `define` commit time. Layers 1 and 3a still include fast offline checks for those only so schemas can be pre-flighted without booting TypeDB (`--live`). The core value of `typedb-schema-validator` lies in checking **formal meta-invariants that TypeDB cannot enforce at schema-commit time** — such as Z3 cardinality contradictions across inherited/overridden roles (e.g., `@card(2)` overriding implicit `@card(0..1)`), mandatory-role grounding cycles, Clingo/MUS unplayable roles on concrete relations, `interegular` DFA `@regex` proofs (including static `@regex` ∩ `@values`, stacked `@regex` ∩ `@regex`, and `@values` ∩ `@values` domain satisfiability), orphaned types/attributes, optional OWL 2 DL / BFO 2020 + RO ontological reasoning, and exhaustive live instantiation.

---

## Everything Tested — And How

| Layer | Engine / Formalism | What Is Tested | How It Is Proven | Examples of Defects Caught |
| :--- | :--- | :--- | :--- | :--- |
| **Layer 1**<br>Grammar & State | Built-in TypeQL 3 parser + **`typeql-check`** | `define` / `redefine` / `undefine` evolution, declaration kinds, `fun` & `rule` lifecycle | Sequential block-by-block state simulation + official TypeQL 3 Rust PEST grammar + raw-vs-endstate cross-check | Syntax errors, kind mismatches (`entity` redeclared as `relation`), stale references after `undefine`, missing definitions *(offline pre-commit + Rust AST check)* |
| **Layer 2**<br>OWL 2 DL & RO *(optional `--owl` + `--anchors`)* | **`owlready2`** + **HermiT** (Java 11+) | Entity taxonomy soundness, sibling disjointness, RO/ObjectProperty domain/range, property axioms, **OWL/OBO import-trap metadata & 23-form (30-key) fail-closed axiom census** | Projects entities into OWL 2 DL against BFO 2020 or custom OWL with automatic sibling `owl:AllDisjoint`, HermiT class-intersection probes, XML property-characteristic checks, plus zero-JVM `extract_owl_import_guards` (tree-wide `root.iter()` census incl. `rdf:nodeID` GCIs, nested anonymous fillers, cardinalities, `hasValue`/`hasSelf`, `complementOf`/`unionOf`/`oneOf`, `annotated_axioms`, all 7 property characteristics, `property_disjoint_with`, `negative_property_assertions`, `has_key`, `object_inverse_of`, and Form 23 `unrecognized_owl_elements`; `null` without `--owl`, hard error on missing or non-RDF/XML files) exported into `policy_bundle.json` for TGV | Disjoint ontological inheritance (e.g., continuant under occurrent), domain/range violations on roles, `SymmetricProperty` with asymmetric player sets, `TransitiveProperty` with disjoint ends, OWL 2 punning warnings (`owl_punning_detected`), unrecognized OWL elements |
| **Layer 3a**<br>ASP & MUS | **Clingo** + **`clingexplaid`** | Closed-world structural invariants, role overrides (`as`), custom project policies | Encodes types, roles, `owns`, and `plays` as logic-program facts; checks integrity constraints; extracts **Minimal Unsatisfiable Subsets (MUS)** on failure | Concrete relations with unplayable or zero roles, bad `relates ... as ...` overrides, `owns` shadowing, keyless concrete types, custom forbidden players via YAML *(plus offline pre-commit inheritance cycles, unknown parents, cross-kind inheritance)* |
| **Layer 3b**<br>SMT & Grounding | **Z3 SMT** (`unsat_core`) | `@card`, `@key`, inherited `owns`, ancestor-role `@card` bounds, relation satisfiability, multi-level reification grounding | Linear integer arithmetic constraint solving per concrete type & relation (including grouped ancestor `as` overrides) with `unsat_core` tracking + fixpoint grounding depth analysis | `min > max` bounds, conflicting inherited `@card`/`@key` bounds, `@card(2)` overriding `@card(0..1)` (`[CNT5]`), unsatisfiable relations, under-constrained core roles (`min == 0`), ungroundable mandatory-role cycles |
| **Layer 4**<br>DFA & Topology | **`interegular`** + schema topology | Unknown supertypes, dead types/attributes, `@values` hygiene, `@regex` automata, value-domain satisfiability | Supertype reachability + regex-to-DFA compilation, empty-language & complement checks, whitespace probes, pairwise branch intersection, `@regex` ∩ `@values` & stacked DFA/enum intersections (incl. `owns` overrides), A\* DFA sample synthesis | Abstract types without concrete subtypes, unused attributes, duplicate/empty/case-colliding `@values`, uncompilable/empty/whitespace-matching `@regex`, overlapping regex alternatives, unsatisfiable `@regex` × `@values`, disjoint inherited `@regex` or `@values` |
| **Schema Diff & Evolution**<br>*(optional `--diff-base-commit`)* | Endstate comparator | `added_types`, `added_owns`, `added_roles`, `added_plays`, `relaxed`, tightening/removals, `min == 0` on existing types | Compares resolved end-state schemas across commits/paths; classifies changes as relaxing (`@values`/`@card`/`@range` widening, `@regex`/`@abstract` removal) vs. tightening/removal (`@key -> @unique` rejected); `--require-additive` & `--require-new-owns-min-zero` / `--require-new-min-zero` | Non-additive type/attribute/role removals or tightenings, disallowed `@key -> @unique` identity changes, breaking non-zero `min_card` on new `owns`, `relates`, or `plays` added to existing types |
| **Layer 5**<br>Live TypeDB 3.x *(optional `--live`)* | Disposable Docker **`typedb/typedb:<version>`** | Real engine commit, catalog census, exhaustive instantiation, native Rust `@regex`, new-`owns` `min=0` & negative probes | Boots an ephemeral container (forbidding ports `1728–1732`), commits `.tql` files in order, seeds **every** concrete entity & relation (including `@card(2..)` and reifications), runs A\*-synthesized positive & `[CNT6]` negative `@regex` inserts, probes newly added `min=0` `owns` WITH & WITHOUT values (seeding fresh players under finite `plays @card(..hi)`), and verifies paired twin negative probes with query-echo stripping | Engine-only rejections (`[TQL03]`, `[INF11]`, `[CNT5]`, `[CNT6]`, `[CNT8]`, `[CNT9]`), Rust regex mismatches, `@card(2..)` distinct-player failures, failed `min=0` omit/insert probes, silent false-reason rejections |

---

## Verification Assurance: Accountability, Confidence, Completeness & Gaps

### Accountability
- **Traceable diagnostics:** Every finding reports a deterministic `check` ID, severity (`ERROR` / `WARNING` / `INFO`), target (`type.owns.attr`, `rel.relates.role`, file:line), and formalism-native evidence — **`clingexplaid` MUS** (Layer 3a), **Z3 `unsat_core`** (Layer 3b), **DFA counterexamples / branch-intersection witnesses** (Layer 4), or **verbatim TypeDB engine codes** with query-echo stripping (Layer 5).
- **Read-only provenance:** `--git-repo` / `--commit` reads strictly via `git --no-optional-locks` (`ls-tree`, `show`, `cat-file`, `rev-parse`) without touching working trees or `.git` locks.
- **Fail-closed Policy Bundle emission:** `policy_bundle.json` is pinned by a deterministic `schema_hash` and is **not written** when TBox validation fails (or on warnings under `--strict`). Missing or non-RDF/XML OWL files raise hard errors (exit `2`), manual `owl_axiom_census` without `--owl` is forced to `null` with a warning, and partial `property_relation_map` coverage / unresolved guard attributes are surfaced explicitly in `bundle_warnings` and `owl_import_guards_unresolved`.
- **Explicit missing-tool reporting:** Missing `typeql-check`, Java 11+, or Docker emits a named `WARNING` during install and runtime instead of silently claiming coverage.

### Confidence
- **Automated suite:** **`83` pytest cases** (`79` offline `-m "not live"` + `4` `@pytest.mark.live` Docker TypeDB `3.14.1` tests) exercising real Clingo + `clingexplaid`, Z3 SMT, `interegular`, Owlready2/HermiT, and temporary Git repositories.
- **Engine-verified semantics:** Inherited `@card` intersection (`min = max(lo_i)`, `max = min(hi_i)`), `AllInstancesOfSiblingTypeOrSubtypes` (`concept/type_/constraint.rs:156`), `[SVL7]` rejection of same-name `relates` redeclaration in subtypes (requiring `relates <new_role> as <parent_role>`), unannotated `owns` defaults (`0..1` unordered, `0..` ordered `owns attr[]`), and `role_ancestor_groups` export are pinned to TypeDB `3.14.1` source citations and regression tests.
- **Real-world calibration:** Backchecked line-by-line against 8 official `typedb/typedb-examples` schemas (confirming real upstream `[CNT5]` and unplayable-role defects live) plus a 32-file / 620-type biomedical hypergraph schema (`0` errors across Layers 1, 3a, 3b, 4, and 5).

### Completeness
- **Offline static + formal coverage (TBox):** Block-by-block `define`/`redefine`/`undefine` evolution and Rust PEST grammar (`typeql-check`), closed-world structural invariants & custom YAML policies (Clingo + MUS), optional OWL 2 DL / BFO 2020 + RO taxonomy/property checks (HermiT), zero-JVM 23-form (30-key) fail-closed `owl_axiom_census` (incl. `rdf:nodeID` GCIs, nested anonymous fillers, cardinalities, `hasValue`/`hasSelf`, `complementOf`/`unionOf`/`oneOf`, `annotated_axioms`, all 7 property characteristics, `property_disjoint_with`, `negative_property_assertions`, `has_key`, `object_inverse_of`, and Form 23 `unrecognized_owl_elements`), Z3 `@card`/`@key`/grounding-cycle solving, `interegular` DFA hygiene + static `@regex` ∩ `@values` / `@regex` ∩ `@regex` / `@values` ∩ `@values` satisfiability, and additive/relaxing Schema Diff (`min == 0` checks on new `owns`, `relates`, and `plays` on existing types).
- **Live engine coverage (`--live`):** Full sequential schema commit, catalog census, exhaustive concrete entity/relation instantiation (incl. `@card(2..)` and reifications), A\*-synthesized `@regex` positive/negative probes, new-`owns` `min=0` omit/insert probes, and paired twin negative probes.

### Known Gaps & Explicit Boundaries
- **Non-regular regex constructs:** Features outside regular languages (e.g., backreferences `\1`, lookarounds) cannot be compiled by `interegular` and fall back to Layer 5 (`--live`) for engine-level checks.
- **TypeQL 3 `fun` bodies & inference semantics:** Functions are checked for syntax/lifecycle evolution, not formally verified for termination, semantic equivalence, or runtime query performance.
- **OWL parser format limit:** `extract_owl_import_guards` accepts RDF/XML `.owl` files only; OBO, Turtle, and OWL/XML inputs fail closed (exit `2`, no bundle). Non-OWL vocabularies (e.g., SNOMED, RxNorm, OHDSI) must supply predicate mappings via YAML rather than automatic RDF/XML extraction.
- **TBox-only scope:** TSV validates schemas and schema diffs; continuous ABox/RBox ingestion validation, out-of-order `DEFER`/replay, and instance-level DAG/conflict checks belong to the companion runtime validator **[TGV](https://github.com/drpaur/TGV---TypeDB-Graph-Validator)**.
- **Live tests require Docker:** The `4` `@pytest.mark.live` tests (`tests/test_layer5_live.py::test_live_docker_simple_social_and_bfo`, `tests/test_layer5_live.py::test_live_docker_new_owns_relation_with_plays_card_0_1`, `tests/test_owl_import_guards.py::test_live_owl_import_traps_schema_passes_tsv_layers_1_to_5`, `tests/test_policy_bundle.py::test_live_biomedical_clinical_example_passes_tsv_layers_1_to_5`) are deselected in offline `-m "not live"` runs.

---

## Verified Real-World Benchmarks

Tested end-to-end across official [`typedb/typedb-examples`](https://github.com/typedb/typedb-examples) schemas and a large multi-module biomedical schema (using `typeql-check` + Clingo + Z3 + `interegular` + disposable **TypeDB 3.14.1** Docker container):

> **Ontology-Agnostic Verification Note:** None of the `typedb/typedb-examples` schemas use BFO or RO. **Layer 2 (OWL 2 DL / BFO 2020 / RO)** is strictly opt-in and was automatically skipped (`SKIP`) on those schemas, ensuring no ontology assumptions are forced onto plain TypeDB 3 schemas. Layer 2 runs only when `--owl` / `--anchors` are supplied (e.g., [examples/bfo_biomedical](examples/bfo_biomedical)).

| Schema | Scope | Static Verification (Layers 1, 3a, 3b, 4) | Live TypeDB 3.14.1 Verification (Layer 5) | Exit Code |
| :--- | :--- | :--- | :--- | :---: |
| **`bookstore-schema.tql`** (`typedb-examples`) | 1 file · 300 lines · 56 types (`19` E / `12` R / `25` A) | `1/1` block `typeql-check` · `12/12` Z3 sat · 0 errors | `16/16` entities · `12/12` relations · 0 findings | **`0`** |
| **`iam-schema.tql`** (`typedb-examples`) | 1 file · 399 lines · 55 types (`25` E / `16` R / `14` A) | `1/1` block `typeql-check` · `13/13` Z3 sat · 0 errors | `18/18` entities · `13/13` relations (incl. `@card(2)`) · 0 findings | **`0`** |
| **`agentic-finance`** (`typedb-examples`) | 1 file · 168 lines · 30 types (`10` E / `7` R / `13` A) | `1/1` block `typeql-check` · `7/7` Z3 sat · 0 errors | `9/9` entities (incl. `plays @card(1)` co-instantiation) · `7/7` relations · 0 findings | **`0`** |
| **`fraud-detection`** (`typedb-examples`) | 1 file · 117 lines · 27 types (`6` E / `4` R / `17` A) | `1/1` block `typeql-check` · `4/4` Z3 sat · `1/1` DFA regex · 0 errors | `6/6` entities · `4/4` relations · `1/1` `@regex` pos & neg · 0 findings | **`0`** |
| **`supply-chain`** (`typedb-examples`) | 1 file · 109 lines · 25 types (`10` E / `3` R / `12` A) | `1/1` block `typeql-check` · `3/3` Z3 sat · 0 errors | `7/7` entities · `3/3` relations · 0 findings | **`0`** |
| **`social-network`** (`typedb-examples`) | 1 file · 394 lines · 103 types (`26` E / `28` R / `49` A) | `1/1` block `typeql-check` · `25/25` Z3 sat · `6/6` DFA regexes · 0 errors | `22/22` entities (incl. `@abstract` attr subtypes) · `25/25` relations · `6/6` `@regex` pos & neg · 0 findings | **`0`** |
| **`drug-discovery`** (`typedb-examples`) | 1 file · 568 lines · 102 types (`15` E / `33` R / `54` A) | `1/1` block `typeql-check` · Caught upstream defects: `4` `unplayable_role` (Clingo + MUS) + `3` Z3 UNSAT (`29/32` sat: `gene-relation` + `[CNT5]` `@card(2)` vs `@card(0..1)` contradiction on `gene-coexistance` & `gene-similarity`) | `14/14` entities · `29/32` relations (`gene-coexistance` & `gene-similarity` rejected live with `[CNT5]`; `gene-relation` unplayable) | **`1`** *(upstream schema defects caught)* |
| **`cyber-threat-intelligence`** (`typedb-examples`) | 1 file · 2,351 lines · 437 types (`65` E / `79` R / `293` A) | `1/1` block `typeql-check` · Caught upstream defects: `27` `unplayable_role` (Clingo + MUS) + `8` Z3 UNSAT/ungroundable (`71/79` sat) + `20` `unused_attribute` (Layer 4) | `61/61` entities · `71/79` relations (exact 8 Z3-UNSAT base & concrete relations failed live) | **`1`** *(upstream schema defects caught)* |
| **Multi-Module Biomedical Hypergraph Schema** | 32 files · 5,253 lines · 620 types (`59` E / `159` R / `402` A) | `173/173` blocks `typeql-check` · `153/153` Z3 sat (`305` `@card(1..)`, `3` reifications) · `52/52` DFA regexes · 0 errors | `32/32` files · `48/48` entities · `153/153` relations · `52/52` DFA `@regex` pos passed · `52/52` neg rejected · 0 findings | **`0`** |

### Backchecked Upstream Schema Defects

Every defect reported on [`typedb/typedb-examples`](https://github.com/typedb/typedb-examples/tree/026ee58f11d73b953e4b99ba496276e36a41687f) (`026ee58`) was line-by-line backchecked against the raw `.tql` files and cross-verified in live TypeDB `3.14.1` — see **[`docs/UPSTREAM_DEFECTS.md`](docs/UPSTREAM_DEFECTS.md)** for verbatim TypeQL snippets, exact Z3 `unsat_core` proofs, `[CNT5]` engine diagnostics, and fixes:

- **`use-cases/drug-discovery/schema.tql`** (3 confirmed defect groups):
  - **DD-1 (Uninstantiable `[CNT5]` cardinality contradiction — Layer 3b Z3 + Layer 5 Live):** `gene-relation` ([L189–191](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L189-L191)) leaves `passive-gene` unannotated (TypeDB 3 default `@card(0..1)`), yet `gene-coexistance` ([L207–208](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L207-L208)) and `gene-similarity` ([L240–241](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L240-L241)) specialize it with `@card(2)`. TypeDB `3.14.1` rejects every insert with `[CNT5] Constraint '@card(0..1)' has been violated`.
  - **DD-2 (Missing `@abstract` on `gene-relation` — Layers 3a, 3b, 5):** [L189–191](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L189-L191) omits `@abstract` with 0 role players.
  - **DD-3 (Unplayable inherited `active-gene` — Layer 3a):** Inherited on symmetric `gene-coexistance` and `gene-similarity` with 0 players.
- **`use-cases/cyber-threat-intelligence/schema.tql`** (8 confirmed defect groups):
  - **CTI-1 (`granular-marking` copy-paste bug — Layers 3a, 3b, 5):** `marking-definition` plays `granular-marking:object` ([L2305](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L2305)) instead of `:marking`, leaving mandatory `marking @card(1)` unplayable.
  - **CTI-2 (`pdf-document-info-dict-entry` — Layers 3a, 3b, 5):** `entity pdf` ([L1862–1873](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1862-L1873)) omits `plays pdf-document-info-dict-entry:info-owner`.
  - **CTI-3 (`variant-of` — Layers 3a, 3b, 5):** `malware` plays `:varying-source` ([L1440](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1440)), but no type plays mandatory `:varied-target`.
  - **CTI-4 (`meta-object-reference` — Layers 3a, 3b, 5):** `# plays meta-object-reference:object` is commented out & misnamed on `language-content` ([L2290](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L2290)).
  - **CTI-5 (`reference` — Layers 3a, 3b, 5):** Orphan concrete relation ([L852–855](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L852-L855)) with 0 players.
  - **CTI-6 (`dictionary-entry`, `stix-relationship-object`, `embedded-relationship` — Layers 3a, 3b, 5):** 3 abstract base relations missing `@abstract` ([L692](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L692), [L753](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L753), [L1004](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1004)).
  - **CTI-7 (`analysis-of` + 3 subtypes — Layer 3a):** `16` leftover `# TODO` unplayable roles ([L963–980](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L963-L980)).
  - **CTI-8 (20 unused attributes — Layer 4):** Orphaned STIX `*-ref` / `environment-variables` attributes never owned by any type.

---

## Installation & Mandatory External Prerequisites

All Python solver and driver packages (`clingo`, `clingexplaid`, `z3-solver`, `interegular`, `PyYAML`, `owlready2`, `typedb-driver`) are installed automatically as core dependencies.

Install directly from GitHub:

```bash
pip install git+https://github.com/drpaur/TSV---TypeDB-Schema-Validator.git
```

Or clone and install in editable development mode:

```bash
git clone https://github.com/drpaur/TSV---TypeDB-Schema-Validator.git
cd TSV---TypeDB-Schema-Validator
pip install -e ".[dev]"
```

### Mandatory External Prerequisites

For full 5-layer verification, the following external tools are **mandatory**. During installation (`setup.py`) and at runtime, `typedb-schema-validator` checks for them and emits an explicit **WARNING** naming any missing layer if one is unavailable:

- **Layer 1 (`typeql-check`)**: External TypeQL 3 Rust grammar binary (`typeql-check` on `PATH`, `TYPEQL_CHECK_BIN` env var, or `--typeql-check-bin`). If missing, Layer 1 emits a `WARNING` (`typeql_check_not_found`) and falls back to the built-in Python parser.
  - *Setup:* Build from TypeDB's Rust `typeql` crate (`cargo build --release` in `typedb/typeql`) or place a prebuilt `typeql-check` binary on `PATH` / set `TYPEQL_CHECK_BIN=/path/to/typeql-check`.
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

Compare against a baseline commit enforcing purely additive/relaxing evolution (`@values`/`@card`/`@range`/`@abstract`/`@regex` relaxations allowed, removals/tightening rejected) and requiring `min == 0` for new `owns`, `relates`, and `plays` on existing types:

```bash
typeql-validator --git-repo /path/to/repo --commit feature --git-path schema/ \
  --diff-base-commit main --require-additive --require-new-owns-min-zero
```

*(Alias: `--require-new-min-zero` is accepted identically to `--require-new-owns-min-zero`.)*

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

### 5. Export a Policy Bundle for Companion Runtime Validation (TGV)

Once schema validation passes, emit a `schema_hash`-pinned **Policy Bundle** for the companion runtime pipeline **[`typedb-graph-validator` (TGV)](https://github.com/drpaur/TGV---TypeDB-Graph-Validator)** *(beta — continuous import validation, 5-way issue triage, and resolution reporting, including `effective_plays_max_cards`, `effective_plays_min_cards`, declarative `forbidden_values`, `asp_rules` string-literal validation, `property_relation_map` auto-translation of `inverse_pairs`/`transitive_properties`, the 6 OWL/OBO import-trap guards, and the 23-form (30-key) fail-closed `owl_axiom_census`)*:

```bash
typeql-validator examples/simple_social \
  --rbox-rules examples/simple_social/rbox_rules.yaml \
  --emit-policy-bundle policy_bundle.json
```

The bundle is **only written when TBox and policy-bundle validation pass** (no errors; and no warnings with `--strict`). Unknown top-level `rbox_rules` keys, unmapped OWL `inverse_pairs`/`transitive_properties`, and unresolved guard attributes are surfaced explicitly in `bundle_warnings` / `owl_import_guards_unresolved` and block emission under `--strict`.

> **TypeDB 3.14 Inherited `@card` Semantics:** TypeDB `3.14.1` disables commit-time capability narrowing checks (`concept/type_/type_manager/validation/commit_time_validation.rs:127-136, 210-219, 222-231` in `typedb/typedb` tag `3.14.1`), so a subtype can commit a wider `@card` annotation, while data commit time validates **all** inherited and subtype `@card` constraints simultaneously (`concept/type_/type_manager/type_reader.rs:755-814`, `concept/thing/thing_manager/validation/cardinality_validation.rs:96-114`, constraint scope `AllInstancesOfSiblingTypeOrSubtypes` at `concept/type_/constraint.rs:156`). Note that TypeDB `3.14.1` rejects same-name `relates` redeclaration in a subtype (`[SVL7]`); role specialization must use `relates <new_role> as <parent_role>`. Both `TypeSchema.effective_owns_map` and `compile_policy_bundle` emit the **intersection** (`min = max(lo_i)`, `max = min(hi_i)`) for `owns`, `relates`, and `plays` (defaulting unannotated unordered `owns` to `0..1` and ordered `owns attr[]` to `0..`), and export `role_ancestor_groups` so sibling `as` splits enforce ancestor sum bounds without weakening parent constraints.

When TGV detects systematic schema gaps during import and emits `proposed_schema_patch.tql`, validate that patch back through TSV before applying it:

```bash
typeql-validator examples/simple_social triage_out/proposed_schema_patch.tql \
  --diff-base-path examples/simple_social \
  --require-additive --require-new-min-zero
```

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

`84` total tests: `80` offline tests (`-m "not live"`) and `4` `@pytest.mark.live` TypeDB `3.14.1` tests.

```bash
pytest -v
pytest -v -m "not live"
```

### Running Live Tests Without Local Docker

Docker is **not required** for local live checks. You have two low-RAM options:

1. **GitHub Actions (0 MB local RAM):** CI automatically runs both `offline-tests` (Python 3.11 & 3.12) and `live-tests` against `typedb/typedb:3.14.1` on `ubuntu-latest`.
2. **Local native TypeDB 3.x binary (disposable low-RAM server on `127.0.0.1:1799`):**
   - CLI: `typeql-validator path/to/schema --live --typedb-server-bin path/to/typedb-all-windows-3.14.1 --port 1799`
   - Pytest: set `TYPEDB_SERVER_BIN=path/to/typedb-all-windows-3.14.1` (or `TYPEDB_LIVE_EXTERNAL=1` / CLI `--no-docker` to reuse an already-running instance on `127.0.0.1:1799`, ports `1728–1732` forbidden) and run `pytest -v -m live`.

See the full step-by-step guide in **[`docs/LIVE_TESTS.md`](docs/LIVE_TESTS.md)**.

---

## Contributors

- **Robert Paur** — Author, Architecture & Domain Design
- **Gemini (Google DeepMind / Antigravity)** — AI Engineering, Implementation & Verification
- **Claude (Anthropic)** — AI Architecture Review & Formal Design Feedback
