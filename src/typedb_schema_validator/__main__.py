"""Allow ``python -m typedb_schema_validator`` execution."""

from typedb_schema_validator.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
