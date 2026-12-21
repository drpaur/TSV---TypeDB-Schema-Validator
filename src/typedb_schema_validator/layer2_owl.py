"""Layer 2 Validator (Optional): OWL 2 DL Consistency & Relation Domain/Range (Owlready2 + HermiT).

Triggered only when OWL ontology files and an anchor mapping YAML are provided via
``--owl`` / ``--anchors``.
"""

from __future__ import annotations

import types
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Sequence

import yaml

from typedb_schema_validator.models import Finding, LayerResult, TypeSchema
from typedb_schema_validator.prerequisites import check_java

NS = {
    "owl": "http://www.w3.org/2002/07/owl#",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
}

DEFAULT_EXTERNAL_CLASS_MAP: dict[str, str] = {
    "OBI_0000070": "BFO_0000015",    # assay -> process
    "COB_0000035": "BFO_0000015",    # completely planned process -> process
    "UBERON_0000465": "BFO_0000040", # material anatomical entity -> material_entity
    "UBERON_0000061": "BFO_0000040", # anatomical structure -> material_entity
    "UBERON_0000122": "BFO_0000040", # neuron -> material_entity
    "PATO_0000001": "BFO_0000019",   # quality
    "CHEBI_23367": "BFO_0000040",    # molecular entity -> material_entity
    "IAO_0000030": "BFO_0000031",    # information content entity -> generically dependent continuant
}


def _normalize_owl_id(raw: str) -> str:
    s = raw.strip()
    if "#" in s and s.startswith(("http://", "https://")):
        s = s.rsplit("#", 1)[-1]
    elif "/" in s and s.startswith(("http://", "https://")):
        s = s.rsplit("/", 1)[-1]
    if ":" in s and not s.startswith(("http://", "https://")):
        s = s.replace(":", "_")
    return s


def load_anchors_config(anchors_path: str | Path) -> dict[str, Any]:
    """Load and validate an OWL anchor YAML configuration file."""
    path = Path(anchors_path)
    if not path.exists():
        raise ValueError(f"Anchors YAML file does not exist: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"Anchors YAML must be a mapping at top level: {path}")

    base_dir = path.parent

    def _resolve_paths(key: str) -> list[Path]:
        items = raw.get(key) or []
        if isinstance(items, str):
            items = [items]
        out: list[Path] = []
        for item in items:
            p = Path(str(item))
            if not p.is_absolute():
                p = (base_dir / p).resolve()
            out.append(p)
        return out

    entities_raw = raw.get("entities") or {}
    if not isinstance(entities_raw, dict):
        raise ValueError("Anchors YAML 'entities' must be a mapping.")
    entities: dict[str, str] = {}
    for ename, val in entities_raw.items():
        if isinstance(val, dict):
            cls_id = val.get("class") or val.get("owl_class") or val.get("bfo_class")
        else:
            cls_id = val
        if cls_id is not None and str(cls_id).strip() not in ("", "-", "None", "null"):
            entities[str(ename)] = _normalize_owl_id(str(cls_id))

    relations_raw = raw.get("relations") or {}
    if not isinstance(relations_raw, dict):
        raise ValueError("Anchors YAML 'relations' must be a mapping.")
    relations: dict[str, dict[str, Any]] = {}
    for rname, val in relations_raw.items():
        if isinstance(val, str):
            relations[str(rname)] = {"property": _normalize_owl_id(val), "severity": "ERROR"}
        elif isinstance(val, dict):
            prop = val.get("property") or val.get("owl_property") or val.get("ro_property")
            if prop:
                sev = str(val.get("severity", "ERROR")).upper()
                if sev not in ("ERROR", "WARNING", "INFO"):
                    sev = "ERROR"
                relations[str(rname)] = {
                    "property": _normalize_owl_id(str(prop)),
                    "domain_role": val.get("domain_role"),
                    "range_role": val.get("range_role"),
                    "severity": sev,
                }

    ext_map = dict(DEFAULT_EXTERNAL_CLASS_MAP)
    for k, v in (raw.get("external_class_map") or {}).items():
        ext_map[_normalize_owl_id(str(k))] = _normalize_owl_id(str(v))

    return {
        "owl_files": _resolve_paths("owl_files"),
        "ro_owl_files": _resolve_paths("ro_owl_files"),
        "sibling_disjointness": bool(raw.get("sibling_disjointness", True)),
        "auxiliary_roles": {str(r) for r in (raw.get("auxiliary_roles") or [])},
        "external_class_map": ext_map,
        "entities": entities,
        "relations": relations,
    }


def _parse_owl_xml_metadata(owl_path: Path) -> tuple[dict[str, dict[str, list[str]]], dict[str, list[str]]]:
    """Parse ``owl:ObjectProperty`` and ``owl:Class`` hierarchy from RDF/XML without JVM memory overhead."""
    tree = ET.parse(str(owl_path))
    root = tree.getroot()
    props: dict[str, dict[str, list[str]]] = {}

    def _local_id(uri: str) -> str:
        if "#" in uri:
            return uri.rsplit("#", 1)[-1]
        return uri.rsplit("/", 1)[-1]

    for p in root.findall("owl:ObjectProperty", NS):
        about = p.attrib.get(f"{{{NS['rdf']}}}about", "")
        ab = _local_id(about)
        if not ab:
            continue
        doms = [
            _local_id(d.attrib[f"{{{NS['rdf']}}}resource"])
            for d in p.findall("rdfs:domain", NS)
            if f"{{{NS['rdf']}}}resource" in d.attrib
        ]
        rngs = [
            _local_id(r.attrib[f"{{{NS['rdf']}}}resource"])
            for r in p.findall("rdfs:range", NS)
            if f"{{{NS['rdf']}}}resource" in r.attrib
        ]
        subs = [
            _local_id(s.attrib[f"{{{NS['rdf']}}}resource"])
            for s in p.findall("rdfs:subPropertyOf", NS)
            if f"{{{NS['rdf']}}}resource" in s.attrib
        ]
        chars = [
            _local_id(t.attrib[f"{{{NS['rdf']}}}resource"])
            for t in p.findall("rdf:type", NS)
            if f"{{{NS['rdf']}}}resource" in t.attrib
            and _local_id(t.attrib[f"{{{NS['rdf']}}}resource"])
            in ("TransitiveProperty", "SymmetricProperty", "AsymmetricProperty", "IrreflexiveProperty")
        ]
        props[ab] = {"doms": doms, "rngs": rngs, "subs": subs, "chars": chars}

    cls_parents: dict[str, list[str]] = {}
    for c in root.findall("owl:Class", NS):
        about = c.attrib.get(f"{{{NS['rdf']}}}about", "")
        ab = _local_id(about)
        if not ab:
            continue
        ps = [
            _local_id(s.attrib[f"{{{NS['rdf']}}}resource"])
            for s in c.findall("rdfs:subClassOf", NS)
            if f"{{{NS['rdf']}}}resource" in s.attrib
        ]
        if ps:
            cls_parents[ab] = ps
    return props, cls_parents


def _owl_local_id(uri: str) -> str:
    s = (uri or "").strip()
    if "#" in s:
        return s.rsplit("#", 1)[-1]
    if "/" in s:
        return s.rsplit("/", 1)[-1]
    if ":" in s:
        return s.replace(":", "_")
    return s


def _collect_rdf_list(elem: ET.Element | None) -> list[str]:
    """Extract local IDs from an ``rdf:parseType='Collection'`` element."""
    if elem is None:
        return []
    out: list[str] = []
    rdf_about = f"{{{NS['rdf']}}}about"
    rdf_res = f"{{{NS['rdf']}}}resource"
    for child in list(elem):
        val = child.attrib.get(rdf_about) or child.attrib.get(rdf_res)
        if val:
            lid = _owl_local_id(val)
            if lid:
                out.append(lid)
    return out


def _validate_rdfxml_owl_file(p: Path, rdf_root_tag: str = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF") -> ET.Element:
    """Ensure ``p`` exists and is a parseable RDF/XML document before XML/owlready2 parsing."""
    if not p.exists():
        raise ValueError(f"OWL file does not exist: {p}")
    try:
        tree = ET.parse(str(p))
    except ET.ParseError as exc:
        raise ValueError(f"OWL file is not valid RDF/XML ({p}): {exc}") from exc
    root = tree.getroot()
    if root.tag != rdf_root_tag:
        raise ValueError(f"OWL file is not valid RDF/XML ({p}): expected root '{rdf_root_tag}', got '{root.tag}'.")
    return root


def extract_owl_import_guards(owl_files: Sequence[str | Path]) -> dict[str, Any]:
    """Extract DL import-trap metadata and a complete 23-form census from RDF/XML ``.owl`` files without starting a JVM.

    Raises ``ValueError`` if any listed file does not exist or is not valid RDF/XML.
    Every census key is always emitted (including ``0`` values), plus
    ``owl_axiom_census_unrecognized`` mapping any unknown ``owl:*`` local element names to counts.
    """
    rdf_ns_prefix = f"{{{NS['rdf']}}}"
    owl_ns_prefix = f"{{{NS['owl']}}}"
    rdf_root_tag = f"{rdf_ns_prefix}RDF"
    rdf_about = f"{rdf_ns_prefix}about"
    rdf_node_id = f"{rdf_ns_prefix}nodeID"
    rdf_res = f"{rdf_ns_prefix}resource"
    rdf_desc_tag = f"{rdf_ns_prefix}Description"
    rdf_type_tag = f"{rdf_ns_prefix}type"

    owl_class_tag = f"{owl_ns_prefix}Class"
    owl_ind_tag = f"{owl_ns_prefix}NamedIndividual"
    owl_prop_tag = f"{owl_ns_prefix}ObjectProperty"
    owl_all_disj_tag = f"{owl_ns_prefix}AllDisjointClasses"
    owl_all_disj_prop_tag = f"{owl_ns_prefix}AllDisjointProperties"
    owl_neg_prop_tag = f"{owl_ns_prefix}NegativePropertyAssertion"
    owl_restr_tag = f"{owl_ns_prefix}Restriction"
    owl_inter_tag = f"{owl_ns_prefix}intersectionOf"
    owl_eq_tag = f"{owl_ns_prefix}equivalentClass"
    owl_on_prop_tag = f"{owl_ns_prefix}onProperty"
    owl_some_tag = f"{owl_ns_prefix}someValuesFrom"
    owl_all_tag = f"{owl_ns_prefix}allValuesFrom"
    owl_chain_tag = f"{owl_ns_prefix}propertyChainAxiom"
    owl_inv_tag = f"{owl_ns_prefix}inverseOf"
    owl_obj_inv_tag = f"{owl_ns_prefix}ObjectInverseOf"
    owl_disj_tag = f"{owl_ns_prefix}disjointWith"
    owl_disj_union_tag = f"{owl_ns_prefix}disjointUnionOf"
    owl_prop_disj_tag = f"{owl_ns_prefix}propertyDisjointWith"
    owl_has_key_tag = f"{owl_ns_prefix}hasKey"
    owl_members_tag = f"{owl_ns_prefix}members"
    owl_has_value_tag = f"{owl_ns_prefix}hasValue"
    owl_has_self_tag = f"{owl_ns_prefix}hasSelf"
    owl_complement_tag = f"{owl_ns_prefix}complementOf"
    owl_union_tag = f"{owl_ns_prefix}unionOf"
    owl_one_of_tag = f"{owl_ns_prefix}oneOf"
    owl_axiom_tag = f"{owl_ns_prefix}Axiom"
    rdfs_subclass_tag = f"{{{NS['rdfs']}}}subClassOf"

    owl_card_tags = (
        f"{owl_ns_prefix}minCardinality",
        f"{owl_ns_prefix}maxCardinality",
        f"{owl_ns_prefix}cardinality",
        f"{owl_ns_prefix}minQualifiedCardinality",
        f"{owl_ns_prefix}maxQualifiedCardinality",
        f"{owl_ns_prefix}qualifiedCardinality",
    )

    known_owl_local_names: frozenset[str] = frozenset(
        {
            # Form elements (1-22)
            "cardinality",
            "minCardinality",
            "maxCardinality",
            "qualifiedCardinality",
            "minQualifiedCardinality",
            "maxQualifiedCardinality",
            "hasValue",
            "hasSelf",
            "complementOf",
            "unionOf",
            "oneOf",
            "Axiom",
            "equivalentClass",
            "disjointWith",
            "AllDisjointClasses",
            "disjointUnionOf",
            "inverseOf",
            "propertyChainAxiom",
            "propertyDisjointWith",
            "AllDisjointProperties",
            "NegativePropertyAssertion",
            "hasKey",
            "ObjectInverseOf",
            "TransitiveProperty",
            "SymmetricProperty",
            "AsymmetricProperty",
            "ReflexiveProperty",
            "IrreflexiveProperty",
            "FunctionalProperty",
            "InverseFunctionalProperty",
            # Structural OWL elements
            "Class",
            "ObjectProperty",
            "DatatypeProperty",
            "AnnotationProperty",
            "NamedIndividual",
            "Ontology",
            "Restriction",
            "onProperty",
            "someValuesFrom",
            "allValuesFrom",
            "intersectionOf",
            "onClass",
            "members",
            "versionIRI",
            "imports",
            "annotatedSource",
            "annotatedProperty",
            "annotatedTarget",
            "sourceIndividual",
            "assertionProperty",
            "targetIndividual",
            "targetValue",
            "distinctMembers",
        }
    )

    classes_seen: set[str] = set()
    individuals_seen: set[str] = set()
    inverse_pairs_set: set[tuple[str, str]] = set()
    transitive_set: set[str] = set()
    symmetric_set: set[str] = set()
    asymmetric_set: set[str] = set()
    reflexive_set: set[str] = set()
    irreflexive_set: set[str] = set()
    functional_set: set[str] = set()
    inv_functional_set: set[str] = set()
    property_chains: list[dict[str, Any]] = []
    chains_seen: set[tuple[str, tuple[str, ...]]] = set()
    disjoint_pairs_set: set[tuple[str, str]] = set()
    equiv_defs: list[dict[str, Any]] = []
    equiv_seen: set[str] = set()
    unrecognized_map: dict[str, int] = {}

    # Complete zero-inclusive OWL 2 axiom-form census (forms 1-23; every key always emitted even at 0)
    axiom_census: dict[str, int] = {
        "gci_axioms": 0,
        "nested_anonymous_fillers": 0,
        "cardinality_restrictions": 0,
        "has_value_restrictions": 0,
        "has_self_restrictions": 0,
        "complement_of_axioms": 0,
        "union_of_axioms": 0,
        "one_of_axioms": 0,
        "annotated_axioms": 0,
        "subclass_restrictions": 0,
        "equivalent_class_axioms": 0,
        "equivalent_named_class": 0,
        "disjoint_with_axioms": 0,
        "all_disjoint_classes": 0,
        "disjoint_union_of": 0,
        "punned_uris": 0,
        "inverse_of_axioms": 0,
        "transitive_properties": 0,
        "symmetric_properties": 0,
        "asymmetric_properties": 0,
        "reflexive_properties": 0,
        "irreflexive_properties": 0,
        "functional_properties": 0,
        "inverse_functional_properties": 0,
        "property_chain_axioms": 0,
        "property_disjoint_with": 0,
        "negative_property_assertions": 0,
        "has_key": 0,
        "object_inverse_of": 0,
        "unrecognized_owl_elements": 0,
    }

    for raw_path in owl_files:
        p = Path(raw_path)
        root = _validate_rdfxml_owl_file(p, rdf_root_tag)

        # Track element -> parent map for form 10 (subclass_restrictions on named classes) and form 22
        parent_map: dict[ET.Element, ET.Element] = {c: par for par in root.iter() for c in list(par)}

        for el in root.iter():
            tag = el.tag
            about = el.attrib.get(rdf_about, "")
            lid = _owl_local_id(about) if about else ""
            type_ids = {
                _owl_local_id(t.attrib[rdf_res])
                for t in el.findall(rdf_type_tag)
                if rdf_res in t.attrib
            }

            # Form 23: ANY unknown element in the OWL namespace
            if tag.startswith(owl_ns_prefix):
                local_name = tag[len(owl_ns_prefix) :]
                if local_name not in known_owl_local_names:
                    unrecognized_map[local_name] = unrecognized_map.get(local_name, 0) + 1
                    axiom_census["unrecognized_owl_elements"] += 1

            # Tree-wide form counters
            if tag == owl_complement_tag:
                axiom_census["complement_of_axioms"] += 1
            elif tag == owl_union_tag:
                axiom_census["union_of_axioms"] += 1
            elif tag == owl_one_of_tag:
                axiom_census["one_of_axioms"] += 1
            elif tag == owl_disj_tag:
                axiom_census["disjoint_with_axioms"] += 1
            elif tag == owl_disj_union_tag:
                axiom_census["disjoint_union_of"] += 1
            elif tag == owl_prop_disj_tag or tag == owl_all_disj_prop_tag or (tag == rdf_desc_tag and "AllDisjointProperties" in type_ids):
                axiom_census["property_disjoint_with"] += 1
            elif tag == owl_neg_prop_tag or (tag == rdf_desc_tag and "NegativePropertyAssertion" in type_ids):
                axiom_census["negative_property_assertions"] += 1
            elif tag == owl_has_key_tag:
                axiom_census["has_key"] += 1
            elif tag == owl_obj_inv_tag:
                axiom_census["object_inverse_of"] += 1
            elif tag == owl_all_disj_tag or (tag == rdf_desc_tag and "AllDisjointClasses" in type_ids):
                axiom_census["all_disjoint_classes"] += 1
                members = _collect_rdf_list(el.find(owl_members_tag))
                for i in range(len(members)):
                    for j in range(i + 1, len(members)):
                        if members[i] != members[j]:
                            a, b = sorted((members[i], members[j]))
                            disjoint_pairs_set.add((a, b))
            elif tag == owl_axiom_tag or (tag == rdf_desc_tag and "Axiom" in type_ids):
                axiom_census["annotated_axioms"] += 1
            elif tag == owl_eq_tag:
                axiom_census["equivalent_class_axioms"] += 1
                if rdf_res in el.attrib:
                    axiom_census["equivalent_named_class"] += 1
                else:
                    eq_child = el.find(owl_class_tag)
                    if (
                        eq_child is not None
                        and eq_child.attrib.get(rdf_about)
                        and eq_child.find(owl_inter_tag) is None
                        and eq_child.find(owl_union_tag) is None
                        and el.find(owl_restr_tag) is None
                    ):
                        axiom_census["equivalent_named_class"] += 1
            elif tag == owl_restr_tag:
                if any(el.find(ct) is not None for ct in owl_card_tags):
                    axiom_census["cardinality_restrictions"] += 1
                if el.find(owl_has_value_tag) is not None:
                    axiom_census["has_value_restrictions"] += 1
                if el.find(owl_has_self_tag) is not None:
                    axiom_census["has_self_restrictions"] += 1
                for q_tag in (owl_some_tag, owl_all_tag):
                    q_el = el.find(q_tag)
                    if q_el is not None and rdf_res not in q_el.attrib and (len(list(q_el)) > 0 or rdf_node_id in q_el.attrib):
                        axiom_census["nested_anonymous_fillers"] += 1
            elif tag == rdfs_subclass_tag:
                par = parent_map.get(el)
                if par is not None and par.attrib.get(rdf_about) and el.find(owl_restr_tag) is not None:
                    axiom_census["subclass_restrictions"] += 1

            # Class expressions (incl. blank-node & rdf:nodeID GCIs)
            if tag == owl_class_tag or (tag == rdf_desc_tag and "Class" in type_ids):
                if not about:
                    # Form 1: GCI axiom (anonymous class with subClassOf or equivalentClass; includes rdf:nodeID)
                    if el.find(rdfs_subclass_tag) is not None or el.find(owl_eq_tag) is not None:
                        axiom_census["gci_axioms"] += 1
                else:
                    if lid:
                        classes_seen.add(lid)
                        for d in el.findall(owl_disj_tag):
                            if rdf_res in d.attrib:
                                other = _owl_local_id(d.attrib[rdf_res])
                                if other and other != lid:
                                    a, b = sorted((lid, other))
                                    disjoint_pairs_set.add((a, b))
                        for eq in el.findall(owl_eq_tag):
                            eq_cls = eq.find(owl_class_tag)
                            if eq_cls is None:
                                continue
                            inter = eq_cls.find(owl_inter_tag)
                            if inter is None:
                                continue
                            genus: list[str] = []
                            restrictions: list[dict[str, str]] = []
                            for member in list(inter):
                                if member.tag == owl_restr_tag:
                                    op_el = member.find(owl_on_prop_tag)
                                    if op_el is None or rdf_res not in op_el.attrib:
                                        continue
                                    prop_id = _owl_local_id(op_el.attrib[rdf_res])
                                    some_el = member.find(owl_some_tag)
                                    all_el = member.find(owl_all_tag)
                                    if some_el is not None and rdf_res in some_el.attrib:
                                        restrictions.append({
                                            "property": prop_id,
                                            "target": _owl_local_id(some_el.attrib[rdf_res]),
                                            "quantifier": "some",
                                        })
                                    elif all_el is not None and rdf_res in all_el.attrib:
                                        restrictions.append({
                                            "property": prop_id,
                                            "target": _owl_local_id(all_el.attrib[rdf_res]),
                                            "quantifier": "only",
                                        })
                                else:
                                    m_about = member.attrib.get(rdf_about) or member.attrib.get(rdf_res)
                                    if m_about:
                                        g_id = _owl_local_id(m_about)
                                        if g_id and g_id not in genus:
                                            genus.append(g_id)
                            if (genus or restrictions) and lid not in equiv_seen:
                                equiv_seen.add(lid)
                                equiv_defs.append({
                                    "defined_class": lid,
                                    "genus": sorted(genus),
                                    "restrictions": restrictions,
                                })

            if tag == owl_ind_tag or "NamedIndividual" in type_ids:
                if lid:
                    individuals_seen.add(lid)

            if tag == owl_prop_tag or "ObjectProperty" in type_ids or (tag == rdf_desc_tag and el.find(owl_inv_tag) is not None):
                if not lid:
                    # Form 22: anonymous inverseOf expression (e.g. inside onProperty)
                    if el.find(owl_inv_tag) is not None:
                        axiom_census["object_inverse_of"] += 1
                    continue
                if "TransitiveProperty" in type_ids:
                    transitive_set.add(lid)
                if "SymmetricProperty" in type_ids:
                    symmetric_set.add(lid)
                if "AsymmetricProperty" in type_ids:
                    asymmetric_set.add(lid)
                if "ReflexiveProperty" in type_ids:
                    reflexive_set.add(lid)
                if "IrreflexiveProperty" in type_ids:
                    irreflexive_set.add(lid)
                if "FunctionalProperty" in type_ids:
                    functional_set.add(lid)
                if "InverseFunctionalProperty" in type_ids:
                    inv_functional_set.add(lid)
                for inv in el.findall(owl_inv_tag):
                    if rdf_res in inv.attrib:
                        other = _owl_local_id(inv.attrib[rdf_res])
                        if other and other != lid:
                            a, b = sorted((lid, other))
                            inverse_pairs_set.add((a, b))
                for ch_el in el.findall(owl_chain_tag):
                    chain = _collect_rdf_list(ch_el)
                    if len(chain) >= 2:
                        sig = (lid, tuple(chain))
                        if sig not in chains_seen:
                            chains_seen.add(sig)
                            property_chains.append({"property": lid, "chain": chain})

    punned_list = sorted(classes_seen & individuals_seen)
    inverse_list = [list(p) for p in sorted(inverse_pairs_set)]
    transitive_list = sorted(transitive_set)
    disjoint_list = [list(p) for p in sorted(disjoint_pairs_set)]

    axiom_census["punned_uris"] = len(punned_list)
    axiom_census["inverse_of_axioms"] = len(inverse_list)
    axiom_census["transitive_properties"] = len(transitive_list)
    axiom_census["symmetric_properties"] = len(symmetric_set)
    axiom_census["asymmetric_properties"] = len(asymmetric_set)
    axiom_census["reflexive_properties"] = len(reflexive_set)
    axiom_census["irreflexive_properties"] = len(irreflexive_set)
    axiom_census["functional_properties"] = len(functional_set)
    axiom_census["inverse_functional_properties"] = len(inv_functional_set)
    axiom_census["property_chain_axioms"] = len(property_chains)

    return {
        "punned_uris": punned_list,
        "inverse_pairs": inverse_list,
        "transitive_properties": transitive_list,
        "property_chains": property_chains,
        "disjoint_pairs": disjoint_list,
        "equivalent_definitions": equiv_defs,
        "owl_axiom_census": axiom_census,
        "owl_axiom_census_unrecognized": dict(sorted(unrecognized_map.items())),
    }


def _collect_prop_dom_rng(
    pid: str,
    props: dict[str, dict[str, list[str]]],
    cls_parents: dict[str, list[str]],
    known_classes: set[str],
    external_map: dict[str, str],
) -> tuple[set[str], set[str]]:
    visited: set[str] = set()
    stack = [pid]
    raw_doms: set[str] = set()
    raw_rngs: set[str] = set()
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        info = props.get(cur)
        if not info:
            continue
        raw_doms.update(info["doms"])
        raw_rngs.update(info["rngs"])
        stack.extend(info["subs"])

    def resolve_classes(terms: set[str]) -> set[str]:
        out: set[str] = set()
        for t in terms:
            c_stack = [t]
            c_seen: set[str] = set()
            while c_stack:
                ct = c_stack.pop()
                if ct in c_seen:
                    continue
                c_seen.add(ct)
                if ct in known_classes:
                    out.add(ct)
                elif ct in external_map and external_map[ct] in known_classes:
                    out.add(external_map[ct])
                c_stack.extend(cls_parents.get(ct, []))
        return out

    return resolve_classes(raw_doms), resolve_classes(raw_rngs)


def _primary_roles_and_players(
    schema: TypeSchema,
    rel: str,
    aux_roles: set[str],
    domain_role: str | None = None,
    range_role: str | None = None,
) -> list[tuple[str, list[str]]]:
    eff = schema.effective_roles(rel)
    if domain_role and range_role and domain_role in eff and range_role in eff:
        selected = [(domain_role, eff[domain_role][0]), (range_role, eff[range_role][0])]
    else:
        selected = [
            (r, decl_rel)
            for r, (decl_rel, _ov) in eff.items()
            if r not in aux_roles
        ][:2]

    out: list[tuple[str, list[str]]] = []
    for role, decl_rel in selected:
        players: set[str] = set()
        for anc in schema.ancestors(rel):
            direct = {p for p, rl, ro in schema.plays if rl == anc and ro == role}
            if direct:
                players.update(direct)
            if anc == decl_rel:
                break
        out.append((role, sorted(players)))
    return out


def _player_owl_id(schema: TypeSchema, entity_name: str, entity_anchors: dict[str, str]) -> str | None:
    for anc in schema.ancestors(entity_name):
        if anc in entity_anchors:
            return entity_anchors[anc]
    return None


def run_layer2_owl(
    schema: TypeSchema,
    *,
    owl_files: Sequence[str | Path] | None = None,
    ro_owl_files: Sequence[str | Path] | None = None,
    anchors_path: str | Path | None = None,
) -> LayerResult:
    """Run Layer 2 OWL 2 DL consistency and RO domain/range/characteristic proofs via HermiT."""
    if anchors_path is None:
        return LayerResult(
            id="layer2",
            name="Layer 2: OWL 2 DL & RO Semantics",
            tool="Owlready2 + HermiT",
            skipped=True,
            stats={"skipped": True, "reason": "No --anchors configuration provided"},
        )

    cfg = load_anchors_config(anchors_path)
    all_owl_paths: list[Path] = [Path(p) for p in (owl_files or [])] + cfg["owl_files"]
    # Deduplicate preserving order
    seen_p: set[Path] = set()
    unique_owl_paths: list[Path] = []
    for p in all_owl_paths:
        rp = p.resolve()
        if rp not in seen_p:
            seen_p.add(rp)
            unique_owl_paths.append(p)

    if not unique_owl_paths:
        raise ValueError("Layer 2 requires at least one OWL file via --owl or 'owl_files' in anchors YAML.")
    for p in unique_owl_paths:
        if not p.exists():
            raise ValueError(f"OWL file does not exist: {p}")

    extra_ro_paths: list[Path] = [Path(p) for p in (ro_owl_files or [])] + cfg["ro_owl_files"]
    for p in extra_ro_paths:
        if not p.exists():
            raise ValueError(f"RO OWL file does not exist: {p}")

    java_status = check_java(min_major=11)
    if not java_status.available:
        return LayerResult(
            id="layer2",
            name="Layer 2: OWL 2 DL & RO Semantics",
            tool="Owlready2 + HermiT",
            skipped=True,
            stats={"skipped": True, "reason": java_status.detail},
            findings=[
                Finding(
                    check="java_prerequisite_missing",
                    severity="WARNING",
                    target="java",
                    detail=(
                        f"Layer 2 (HermiT OWL 2 DL reasoner) skipped: {java_status.detail}. "
                        f"{java_status.install_hint}"
                    ),
                )
            ],
        )

    try:
        import owlready2
    except ImportError as exc:
        raise RuntimeError(
            "owlready2 is required for Layer 2 OWL validation. "
            "Install with: pip install typedb-schema-validator[owl]"
        ) from exc

    findings: list[Finding] = []
    world = owlready2.World()
    loaded_classes: dict[str, Any] = {}
    for opath in unique_owl_paths:
        _validate_rdfxml_owl_file(opath)
        try:
            onto = world.get_ontology(str(opath.resolve())).load()
        except Exception as exc:
            raise ValueError(f"OWL file is not valid RDF/XML ({opath}): {exc}") from exc
        for cls in onto.classes():
            loaded_classes[cls.name] = cls

    # --- Layer 2a: Project entities & sibling AllDisjoint, run HermiT ---
    schema_onto = world.get_ontology("http://typedb-schema-validator.local/schema.owl")
    entities = {t: info for t, info in schema.types.items() if info["kind"] == "entity"}
    created: dict[str, Any] = {}
    visiting: set[str] = set()

    def get_or_create(tname: str) -> Any:
        if tname in created:
            return created[tname]
        if tname in visiting:
            # Cycle detected; fall back to Thing so HermiT can still check non-cyclic parts
            with schema_onto:
                cls = types.new_class(f"SCHEMA_{tname}", (owlready2.Thing,))
            created[tname] = cls
            return cls
        visiting.add(tname)
        info = entities[tname]
        parent_name = info.get("sub")
        bases: list[Any] = []
        if parent_name and parent_name in entities and parent_name not in visiting:
            bases.append(get_or_create(parent_name))

        anchor_cls_id = cfg["entities"].get(tname)
        if anchor_cls_id:
            owl_cls = loaded_classes.get(anchor_cls_id)
            if owl_cls is None:
                findings.append(Finding(
                    check="unknown_owl_class_in_anchor",
                    severity="ERROR",
                    target=tname,
                    detail=f"Anchor class '{anchor_cls_id}' was not found in loaded OWL ontologies.",
                ))
            else:
                bases.append(owl_cls)

        if not bases:
            bases = [owlready2.Thing]

        with schema_onto:
            cls = types.new_class(f"SCHEMA_{tname}", tuple(bases))
        visiting.discard(tname)
        created[tname] = cls
        return cls

    for ename in sorted(entities):
        get_or_create(ename)

    sibling_disjoint_groups = 0
    sibling_disjoint_pairs = 0
    if cfg["sibling_disjointness"]:
        children_by_parent: dict[str, list[Any]] = {}
        for ename in sorted(entities):
            parent_name = entities[ename].get("sub")
            if parent_name and parent_name in created:
                children_by_parent.setdefault(parent_name, []).append(created[ename])
        with schema_onto:
            for _pname, sibs in sorted(children_by_parent.items()):
                if len(sibs) >= 2:
                    owlready2.AllDisjoint(sibs)
                    sibling_disjoint_groups += 1
                    sibling_disjoint_pairs += len(sibs) * (len(sibs) - 1) // 2

    inconsistent_error: str | None = None
    unsatisfiable: list[str] = []
    try:
        with schema_onto:
            owlready2.sync_reasoner_hermit(world, infer_property_values=False)
        for cls in list(world.inconsistent_classes()):
            cname = getattr(cls, "name", str(cls))
            if cname.startswith("SCHEMA_"):
                unsatisfiable.append(cname[len("SCHEMA_"):])
            else:
                unsatisfiable.append(cname)
    except owlready2.OwlReadyInconsistentOntologyError as exc:
        inconsistent_error = str(exc)
        findings.append(Finding(
            check="owl_inconsistent_ontology",
            severity="ERROR",
            target="schema_ontology",
            detail=f"HermiT reported an inconsistent ontology: {exc}",
        ))

    for u in sorted(unsatisfiable):
        anc_id = cfg["entities"].get(u)
        findings.append(Finding(
            check="owl_unsatisfiable_class",
            severity="ERROR",
            target=u,
            detail=(
                f"Entity '{u}' (sub={entities.get(u, {}).get('sub')}, anchor={anc_id}) "
                f"is UNSATISFIABLE under OWL 2 DL + HermiT (disjointness violation)."
            ),
        ))

    # --- Layer 2b: Relation ObjectProperty Domain/Range & Characteristics ---
    merged_props: dict[str, dict[str, list[str]]] = {}
    merged_cls_parents: dict[str, list[str]] = {}
    for xml_path in unique_owl_paths + extra_ro_paths:
        props, cls_parents = _parse_owl_xml_metadata(xml_path)
        for pid, pinfo in props.items():
            prev = merged_props.setdefault(pid, {"doms": [], "rngs": [], "subs": [], "chars": []})
            for k in ("doms", "rngs", "subs", "chars"):
                prev[k] = list(dict.fromkeys(prev[k] + pinfo[k]))
        for cid, ps in cls_parents.items():
            prev_ps = merged_cls_parents.setdefault(cid, [])
            merged_cls_parents[cid] = list(dict.fromkeys(prev_ps + ps))

    probe_onto = world.get_ontology("http://typedb-schema-validator.local/ro_probe.owl")
    intersections: dict[tuple[str, str], Any] = {}
    planned_checks: list[tuple[str, str, str, str, str, str, str, str]] = []

    sym_checked = 0
    trans_checked = 0
    asym_checked = 0
    irrefl_checked = 0
    missing_in_owl = 0

    for rel_name, rcfg in sorted(cfg["relations"].items()):
        if rel_name not in schema.types or schema.types[rel_name]["kind"] != "relation":
            findings.append(Finding(
                check="owl_anchored_relation_missing_in_schema",
                severity="WARNING",
                target=rel_name,
                detail=f"Anchored relation '{rel_name}' does not exist as a relation in the TypeQL schema.",
            ))
            continue

        pid = rcfg["property"]
        if pid not in merged_props:
            missing_in_owl += 1
            findings.append(Finding(
                check="owl_relation_anchor_not_found",
                severity="ERROR",
                target=f"{rel_name} ({pid})",
                detail=f"ObjectProperty '{pid}' not found in provided OWL/RO files.",
            ))
            continue

        dom_cls_ids, rng_cls_ids = _collect_prop_dom_rng(
            pid, merged_props, merged_cls_parents, set(loaded_classes), cfg["external_class_map"]
        )
        prop_chars = set(merged_props[pid].get("chars", []))
        role_players = _primary_roles_and_players(
            schema,
            rel_name,
            cfg["auxiliary_roles"],
            domain_role=rcfg.get("domain_role"),
            range_role=rcfg.get("range_role"),
        )
        if len(role_players) < 2:
            continue

        if prop_chars and not schema.types[rel_name].get("abstract", False):
            concr_sides: list[set[str]] = []
            for _rname, pls in role_players[:2]:
                cset: set[str] = set()
                for pl in pls:
                    cset |= schema.concrete_subtypes_of(pl)
                concr_sides.append(cset)
            dom_concr, rng_concr = concr_sides[0], concr_sides[1]

            if "SymmetricProperty" in prop_chars:
                sym_checked += 1
                if dom_concr != rng_concr:
                    diff_players = sorted(dom_concr ^ rng_concr)
                    findings.append(Finding(
                        check="owl_symmetric_asymmetric_players",
                        severity="ERROR",
                        target=f"{rel_name} ({pid})",
                        detail=(
                            f"Symmetry violation: '{pid}' is owl:SymmetricProperty, "
                            f"but domain and range concrete player sets differ (diff={diff_players})."
                        ),
                    ))
            if "TransitiveProperty" in prop_chars:
                trans_checked += 1
                if dom_concr and rng_concr and not (dom_concr & rng_concr):
                    findings.append(Finding(
                        check="owl_transitive_disjoint_ends",
                        severity="WARNING",
                        target=f"{rel_name} ({pid})",
                        detail=(
                            f"Transitivity note: '{pid}' is owl:TransitiveProperty, "
                            f"but concrete domain and range players are disjoint ({sorted(dom_concr)} vs. {sorted(rng_concr)})."
                        ),
                    ))
            if "AsymmetricProperty" in prop_chars:
                asym_checked += 1
            if "IrreflexiveProperty" in prop_chars:
                irrefl_checked += 1

        sev = rcfg.get("severity", "ERROR")
        for side_idx, (side_name, expected_ids) in enumerate([("domain", dom_cls_ids), ("range", rng_cls_ids)]):
            role_name, players = role_players[side_idx]
            for player in players:
                p_owl = _player_owl_id(schema, player, cfg["entities"])
                if not p_owl or p_owl not in loaded_classes:
                    continue
                for exp_id in sorted(expected_ids):
                    if exp_id not in loaded_classes:
                        continue
                    pair = (p_owl, exp_id)
                    if pair not in intersections:
                        with probe_onto:
                            inter_cls = types.new_class(
                                f"PROBE_{p_owl}__AND__{exp_id}",
                                (loaded_classes[p_owl], loaded_classes[exp_id]),
                            )
                        intersections[pair] = inter_cls
                    planned_checks.append((rel_name, pid, side_name, role_name, player, p_owl, exp_id, sev))

    unsat_pairs: set[tuple[str, str]] = set()
    if intersections:
        try:
            with probe_onto:
                owlready2.sync_reasoner_hermit(world, infer_property_values=False)
            for cls in list(world.inconsistent_classes()):
                cname = getattr(cls, "name", "")
                if cname.startswith("PROBE_") and "__AND__" in cname:
                    left, right = cname[len("PROBE_"):].split("__AND__", 1)
                    unsat_pairs.add((left, right))
        except owlready2.OwlReadyInconsistentOntologyError as exc:
            findings.append(Finding(
                check="owl_probe_inconsistent",
                severity="ERROR",
                target="ro_probe",
                detail=f"HermiT raised ontology inconsistency while checking relation domain/range probes: {exc}",
            ))

    unsat_hits = 0
    for rel_name, pid, side_name, role_name, player, p_owl, exp_id, sev in planned_checks:
        if (p_owl, exp_id) in unsat_pairs:
            unsat_hits += 1
            findings.append(Finding(
                check="owl_relation_domain_range_unsat",
                severity=sev,
                target=f"{rel_name}:{role_name} ({player})",
                detail=(
                    f"HermiT UNSAT for {rel_name} ({pid}, {side_name}): player '{player}' ({p_owl}) "
                    f"is disjoint with OWL requirement {exp_id}."
                ),
            ))

    guard_meta = extract_owl_import_guards(list(unique_owl_paths) + list(extra_ro_paths))
    for pun_uri in guard_meta["punned_uris"]:
        findings.append(Finding(
            check="owl_punning_detected",
            severity="WARNING",
            target=pun_uri,
            detail=(
                f"OWL 2 punning detected: '{pun_uri}' is declared as both owl:Class and owl:NamedIndividual. "
                "Exported to policy_bundle.owl_import_guards for TGV runtime guarding."
            ),
        ))

    stats: dict[str, Any] = {
        "owl_classes_loaded": len(loaded_classes),
        "entities_projected": len(created),
        "sibling_disjoint_groups_added": sibling_disjoint_groups,
        "sibling_disjoint_pairs_added": sibling_disjoint_pairs,
        "unsatisfiable_classes": len(unsatisfiable),
        "ontology_consistent": inconsistent_error is None and len(unsatisfiable) == 0,
        "owl_object_properties_loaded": len(merged_props),
        "anchored_relations_checked": len(cfg["relations"]),
        "relation_anchors_missing_in_owl": missing_in_owl,
        "unique_hermit_intersections": len(intersections),
        "hermit_unsat_intersections": len(unsat_pairs),
        "role_player_unsat_violations": unsat_hits,
        "symmetric_properties_checked": sym_checked,
        "transitive_properties_checked": trans_checked,
        "asymmetric_properties_checked": asym_checked,
        "irreflexive_properties_checked": irrefl_checked,
        "owl_punned_uris_count": len(guard_meta["punned_uris"]),
        "owl_inverse_pairs_count": len(guard_meta["inverse_pairs"]),
        "owl_disjoint_pairs_count": len(guard_meta["disjoint_pairs"]),
        "owl_property_chains_count": len(guard_meta["property_chains"]),
        "owl_equivalent_definitions_count": len(guard_meta["equivalent_definitions"]),
        "owl_axiom_census": guard_meta["owl_axiom_census"],
        "owl_axiom_census_unrecognized": guard_meta["owl_axiom_census_unrecognized"],
        "findings_count": len(findings),
    }

    return LayerResult(
        id="layer2",
        name="Layer 2: OWL 2 DL & RO Semantics",
        tool="Owlready2 + HermiT",
        stats=stats,
        findings=findings,
    )
