"""General-purpose multi-layer validator for TypeDB 3.x (TypeQL 3) schemas."""

from typedb_schema_validator.layer1_syntax import run_layer1_syntax
from typedb_schema_validator.layer2_owl import run_layer2_owl
from typedb_schema_validator.layer3a_asp import run_layer3a_asp
from typedb_schema_validator.layer3b_smt import run_layer3b_smt
from typedb_schema_validator.layer4_dfa_graph import generate_regex_samples, run_layer4_dfa_graph
from typedb_schema_validator.layer5_live import run_layer5_live
from typedb_schema_validator.loader import load_schema
from typedb_schema_validator.models import Finding, LayerResult, SchemaFile, TypeSchema, parse_card, parse_range
from typedb_schema_validator.policy_bundle import (
    PolicyBundle,
    compile_policy_bundle,
    compute_schema_hash,
    load_policy_bundle,
    save_policy_bundle,
)
from typedb_schema_validator.prerequisites import (
    PrerequisiteStatus,
    check_all_prerequisites,
    check_docker,
    check_java,
    check_typeql_check,
)
from typedb_schema_validator.reporting import ValidationReport, render_json, render_markdown

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "Finding",
    "LayerResult",
    "PolicyBundle",
    "PrerequisiteStatus",
    "SchemaFile",
    "TypeSchema",
    "ValidationReport",
    "check_all_prerequisites",
    "check_docker",
    "check_java",
    "check_typeql_check",
    "compile_policy_bundle",
    "compute_schema_hash",
    "generate_regex_samples",
    "load_policy_bundle",
    "load_schema",
    "parse_card",
    "parse_range",
    "render_json",
    "render_markdown",
    "run_layer1_syntax",
    "run_layer2_owl",
    "run_layer3a_asp",
    "run_layer3b_smt",
    "run_layer4_dfa_graph",
    "run_layer5_live",
    "save_policy_bundle",
]
