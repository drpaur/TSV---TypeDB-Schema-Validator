# Backchecked Upstream Schema Defects (`typedb/typedb-examples`)

Every finding below was line-by-line backchecked against the raw upstream `.tql` files in [`typedb/typedb-examples`](https://github.com/typedb/typedb-examples) at commit [`026ee58f11d73b953e4b99ba496276e36a41687f`](https://github.com/typedb/typedb-examples/tree/026ee58f11d73b953e4b99ba496276e36a41687f) and cross-verified across static formal solvers (**Clingo + clingexplaid MUS**, **Z3 SMT (`unsat_core`)**, **Layer 4 schema topology**) and a disposable **TypeDB 3.14.1** Docker container (`typedb/typedb:3.14.1`).

---

## Summary Table

| ID | Schema | Affected Type(s) | Upstream Line(s) | Defect Category | Layers That Caught It | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **DD-1** | `use-cases/drug-discovery/schema.tql` | `gene-coexistance`, `gene-similarity` | [L189–191](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L189-L191), [L207–208](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L207-L208), [L240–241](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L240-L241) | Uninstantiable `@card(2)` overriding implicit `@card(0..1)` (`[CNT5]`) | **Layer 3b (Z3)**, **Layer 5 (Live TypeDB 3.14.1)** | Confirmed upstream defect |
| **DD-2** | `use-cases/drug-discovery/schema.tql` | `gene-relation` | [L189–191](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L189-L191) | Missing `@abstract` on base relation with 0 role players | **Layer 3a (Clingo/MUS)**, **Layer 3b (Z3)**, **Layer 5** | Confirmed upstream defect |
| **DD-3** | `use-cases/drug-discovery/schema.tql` | `gene-coexistance`, `gene-similarity` | [L189–191](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L189-L191), [L207–208](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L207-L208), [L240–241](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L240-L241) | Unplayable inherited role `active-gene` on symmetric subrelations | **Layer 3a (Clingo/MUS)** | Confirmed upstream defect |
| **CTI-1** | `use-cases/cyber-threat-intelligence/schema.tql` | `granular-marking`, `marking-definition` | [L1019–1026](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1019-L1026), [L2304–2305](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L2304-L2305) | Copy-paste role bug (`plays granular-marking:object` instead of `:marking`) | **Layer 3a**, **Layer 3b**, **Layer 5** | Confirmed upstream defect |
| **CTI-2** | `use-cases/cyber-threat-intelligence/schema.tql` | `pdf-document-info-dict-entry`, `pdf` | [L1862–1873](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1862-L1873) | Missing `plays pdf-document-info-dict-entry:info-owner` on `entity pdf` | **Layer 3a**, **Layer 3b**, **Layer 5** | Confirmed upstream defect |
| **CTI-3** | `use-cases/cyber-threat-intelligence/schema.tql` | `variant-of`, `malware` | [L952–955](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L952-L955), [L1440](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1440) | Symmetric/reflexive target `plays variant-of:varied-target` omitted | **Layer 3a**, **Layer 3b**, **Layer 5** | Confirmed upstream defect |
| **CTI-4** | `use-cases/cyber-threat-intelligence/schema.tql` | `meta-object-reference`, `language-content` | [L1033–1037](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1033-L1037), [L2290](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L2290) | Commented-out & misnamed `# plays meta-object-reference:object` | **Layer 3a**, **Layer 3b**, **Layer 5** | Confirmed upstream defect |
| **CTI-5** | `use-cases/cyber-threat-intelligence/schema.tql` | `reference` | [L852–855](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L852-L855) | Orphan concrete relation with 0 players & 0 subtypes | **Layer 3a**, **Layer 3b**, **Layer 5** | Confirmed upstream defect |
| **CTI-6** | `use-cases/cyber-threat-intelligence/schema.tql` | `dictionary-entry`, `stix-relationship-object`, `embedded-relationship` | [L692–693](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L692-L693), [L753–755](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L753-L755), [L1004–1006](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1004-L1006) | 3 abstract base relations missing `@abstract` (0 players) | **Layer 3a**, **Layer 3b**, **Layer 5** | Confirmed upstream defect |
| **CTI-7** | `use-cases/cyber-threat-intelligence/schema.tql` | `analysis-of`, `av-analysis-of`, `static-analysis-of`, `dynamic-analysis-of` | [L963–980](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L963-L980) | Leftover `# TODO` roles (`host-vm`, `operating-system`, `installed-software`, `captured-sco`) (`16` findings) | **Layer 3a (Clingo/MUS)** | Confirmed upstream defect |
| **CTI-8** | `use-cases/cyber-threat-intelligence/schema.tql` | 20 STIX `*-ref` / `environment-variables` attributes | [L10](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L10)–[L523](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L523) | Dead / orphaned attribute declarations never owned by any type | **Layer 4 (schema topology)** | Confirmed upstream warning |

---

## 1. `use-cases/drug-discovery/schema.tql`

- **Source:** [`use-cases/drug-discovery/schema.tql`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql) (568 lines · 102 types: 15 E / 33 R / 54 A)
- **Solver & Live Summary:** Layer 3a `4` `unplayable_role` errors · Layer 3b `29/32` Z3 SAT (`3` UNSAT, `1` ungroundable) · Layer 5 live **TypeDB 3.14.1** `14/14` entities & `29/32` relations instantiated (`3` failed).

### DD-1: Uninstantiable `@card(2)` Overriding Implicit `@card(0..1)` (`[CNT5]`)

- **Affected types:** `gene-coexistance`, `gene-similarity` (parent `gene-relation`)
- **Lines:** [`L189–191`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L189-L191), [`L207–208`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L207-L208), [`L240–241`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L240-L241)

```typeql
# L189-191
relation gene-relation sub bio-relation,
    relates passive-gene,
    relates active-gene;

# L207-210
relation gene-coexistance sub gene-relation,
    relates coexisting-gene as passive-gene @card(2);

gene plays gene-coexistance:coexisting-gene;

# L240-243
relation gene-similarity sub gene-relation,
    relates similar-gene as passive-gene @card(2);

gene plays gene-similarity:similar-gene;
```

- **Why this fails:** In TypeDB 3, an unannotated `relates passive-gene` declaration carries an implicit default cardinality of `@card(0..1)` on `gene-relation:passive-gene`. `gene-coexistance` and `gene-similarity` specialize `passive-gene` with `@card(2)` (`2..2`), making it impossible for any single instance to simultaneously satisfy `passive-gene <= 1` and `coexisting-gene >= 2` (or `similar-gene >= 2`). TypeDB `3.14.1` commits `define` silently without warning, then rejects every runtime insert.
- **Exact Z3 UNSAT cores (Layer 3b):**
  - `gene-coexistance`: `['role_min_coexisting-gene_2', 'ancestor_role_max_gene-relation:passive-gene_1']`
  - `gene-similarity`: `['role_min_similar-gene_2', 'ancestor_role_max_gene-relation:passive-gene_1']`
- **Exact TypeDB 3.14.1 runtime rejections (Layer 5):**
  - `gene-coexistance`: `[CNT5] Constraint '@card(0..1)' has been violated: found 2 instances. Caused: [DVL11] Instance ... of relation type 'gene-coexistance' has a relates constraint violation for role type 'gene-relation:passive-gene'.`
  - `gene-similarity`: `[CNT5] Constraint '@card(0..1)' has been violated: found 2 instances. Caused: [DVL11] Instance ... of relation type 'gene-similarity' has a relates constraint violation for role type 'gene-relation:passive-gene'.`
- **Minimal fix:** Declare `relates passive-gene @card(0..2);` (or `@card(0..)`) on `gene-relation`.

### DD-2: Missing `@abstract` on Base Relation `gene-relation`

- **Lines:** [`L189–191`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L189-L191) (contrast `relation bio-relation @abstract;` at [`L91`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L91))
- **Why this fails:** `gene-relation` is not marked `@abstract`, yet no type in the schema declares `plays gene-relation:passive-gene` or `plays gene-relation:active-gene`. Every role is unplayable (`2` Clingo `unplayable_role` findings), Z3 reports UNSAT (`['at_least_one_player_in_relation', 'no_concrete_player_active-gene', 'no_concrete_player_passive-gene']`) + ungroundable, and TypeDB 3.14.1 cannot instantiate `gene-relation`.
- **Minimal fix:** `relation gene-relation @abstract, sub bio-relation,`

### DD-3: Unplayable Inherited Role `active-gene` on `gene-coexistance` and `gene-similarity`

- **Lines:** [`L189–191`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L189-L191), [`L207–208`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L207-L208), [`L240–241`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/drug-discovery/schema.tql#L240-L241)
- **Why this fails:** All directional subrelations of `gene-relation` override both `passive-gene` and `active-gene`. Symmetric `gene-coexistance` and `gene-similarity` inherit `active-gene` directly with zero players anywhere in the schema, flagged by Clingo + MUS (`unplayable_role(gene-coexistance, active-gene)` and `unplayable_role(gene-similarity, active-gene)`).
- **Minimal fix:** Introduce a separate `symmetric-gene-relation @abstract` (without `active-gene`) or split into symmetric pair roles (`coexisting-gene as passive-gene` + partner role, or `@card(0..2)` as fixed in DD-1).

---

## 2. `use-cases/cyber-threat-intelligence/schema.tql`

- **Source:** [`use-cases/cyber-threat-intelligence/schema.tql`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql) (2,351 lines · 437 types: 65 E / 79 R / 293 A)
- **Solver & Live Summary:** Layer 3a `27` `unplayable_role` errors · Layer 3b `71/79` Z3 SAT (`8` UNSAT + `8` ungroundable) · Layer 4 `20` `unused_attribute` warnings · Layer 5 live **TypeDB 3.14.1** `61/61` entities & `71/79` relations instantiated (`8` failed — exact match with Z3).

### CTI-1: Copy-Paste Role Typo on `marking-definition` (`granular-marking`)

- **Lines:** [`L1019–1026`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1019-L1026), [`L2304–2305`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L2304-L2305)

```typeql
# L2295-2306
entity marking-definition ,
  sub stix-meta-object,
  ...
  # embedded relationships
  plays object-marking:marking,
  plays granular-marking:object,
```

- **Why this fails:** Compare `plays object-marking:marking` at L2304 with `plays granular-marking:object` at L2305. Because `granular-marking` (L1019–1022) inherits `relates marking as embedded @card(1)`, no type in the entire schema plays `granular-marking:marking`. Caught by Clingo (`unplayable_role`), Z3 (`['role_min_marking_1', 'no_concrete_player_marking']`), and Layer 5 (`granular-marking` uninstantiable).
- **Minimal fix:** Change `L2305` to `plays granular-marking:marking,`.

### CTI-2: Missing `plays` on `entity pdf` (`pdf-document-info-dict-entry`)

- **Lines:** [`L1862–1873`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1862-L1873)

```typeql
# L1862-1873 (contrast entity raster-image L1883 right below it)
entity pdf,
  sub file,
  owns version,
  owns is-optimized,
  owns pdfid0,
  owns pdfid1;

relation pdf-document-info-dict-entry,
  sub dictionary-entry,
  relates info-owner as owner,
  owns key-string @card(1),
  owns value-string @card(1);
```

- **Why this fails:** Unlike `raster-image` (L1883: `plays exif-tags-dict-entry:tags-owner`), `pdf` never declares `plays pdf-document-info-dict-entry:info-owner`. Since `owner` is `@card(1)`, `pdf-document-info-dict-entry` has zero valid instantiations (Clingo `unplayable_role`, Z3 `['no_concrete_player_info-owner', 'role_min_info-owner_1']`, Layer 5 failed).
- **Minimal fix:** Add `plays pdf-document-info-dict-entry:info-owner;` on `entity pdf`.

### CTI-3: Missing Target Player `plays variant-of:varied-target` on `entity malware`

- **Lines:** [`L952–955`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L952-L955), [`L1440`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1440)
- **Why this fails:** `entity malware` plays `variant-of:varying-source` (L1440), while zero types anywhere in the schema play `variant-of:varied-target` (mandatory `as target @card(1)`). Caught by Clingo, Z3 (`['role_min_varied-target_1', 'no_concrete_player_varied-target']`), and Layer 5.
- **Minimal fix:** Add `plays variant-of:varied-target,` on `entity malware` (and/or sibling families).

### CTI-4: Commented-Out & Misnamed `plays` (`meta-object-reference`)

- **Lines:** [`L1033–1037`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1033-L1037), [`L2290`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L2290)
- **Why this fails:** At L2290 inside `entity language-content`, `# plays meta-object-reference:object` is commented out (and references the parent role `object` instead of the overriding role `meta-object` declared at L1035). Mandatory `@card(1)` from `embedded-relationship:owner` makes `meta-object-reference` uninstantiable in Clingo, Z3, and Layer 5.
- **Minimal fix:** Uncomment and fix to `plays meta-object-reference:meta-object`.

### CTI-5: Orphan Concrete Relation `reference`

- **Lines:** [`L852–855`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L852-L855)
- **Why this fails:** `relation reference sub stix-relationship-object, relates referencing-source as source, relates referenced-target as target;` has zero subtypes and zero types playing either role, making it completely uninstantiable across Clingo, Z3, and Layer 5.

### CTI-6: Three Abstract Base Relations Missing `@abstract`

- **Affected types:**
  1. `dictionary-entry` ([`L692–693`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L692-L693)) — `owner @card(1)`, 0 players
  2. `stix-relationship-object` ([`L753–755`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L753-L755)) — `source @card(1), target @card(1)`, 0 players
  3. `embedded-relationship` ([`L1004–1006`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L1004-L1006)) — `owner @card(1), embedded @card(1)`, 0 players
- **Why this fails:** Unlike `entity stix-object @abstract`, `entity stix-domain-object @abstract`, and `entity stix-meta-object @abstract`, these three relation supertypes omit `@abstract`. Clingo flags all `5` role declarations (`unplayable_role`), Z3 proves all `3` UNSAT + ungroundable, and Layer 5 fails to instantiate them.
- **Minimal fix:** Add `@abstract` to each base relation declaration.

### CTI-7: Leftover `# TODO` Unplayable Roles on `analysis-of` & 3 Subtypes

- **Lines:** [`L963–980`](https://github.com/typedb/typedb-examples/blob/026ee58f11d73b953e4b99ba496276e36a41687f/use-cases/cyber-threat-intelligence/schema.tql#L963-L980)
- **Why this fails:** `analysis-of` (under `# TODO`) declares four optional roles (`host-vm`, `operating-system`, `installed-software`, `captured-sco`) that were never assigned `plays` anywhere because they were modeled instead as standalone `embedded-relationship` subrelations at L1039–1057. Clingo + MUS reports `16` `unplayable_role` errors (`4` roles × `4` relations: `analysis-of`, `av-analysis-of`, `static-analysis-of`, `dynamic-analysis-of`).

### CTI-8: 20 Orphaned (`unused_attribute`) Declarations

- **Layer 4 (schema topology) warnings (`20` attributes defined, never owned directly or via inheritance):**
  - `created-by-ref` (`L10`), `host-vm-ref` (`L119`), `operating-system-ref` (`L122`), `installed-software-ref` (`L125`), `analysis-sco-ref` (`L154`), `sample-ref` (`L157`), `contains-ref` (`L200`), `from-ref` (`L233`), `sender-ref` (`L236`), `to-ref` (`L239`), `cc-ref` (`L242`), `bcc-ref` (`L245`), `parent-directory-ref` (`L279`), `content-ref` (`L282`), `environment-variables` (`L508`), `opened-connection-refs` (`L511`), `creator-user-ref` (`L514`), `image-ref` (`L517`), `parent-ref` (`L520`), `child-refs` (`L523`).
- Many of these correspond to STIX JSON `-ref` fields converted to relations (leaving unused attributes behind) or `# owns ...` TODOs commented out in `entity process` (L2096–2101).
