#!/usr/bin/env python3
"""confcheck — Configuration file validator and linter.

Validate JSON, TOML, and YAML config files. Check syntax, detect common
pitfalls, and validate against schemas.

Zero dependencies (stdlib only). Single file.
- JSON: full parsing + schema validation via stdlib json
- TOML: full parsing via stdlib tomllib (Python 3.11+)
- YAML: syntax checking + pitfall detection (no full parser in stdlib)

Usage:
    confcheck config.json
    confcheck config.toml
    confcheck settings.yaml
    confcheck *.json --check           # CI mode
    confcheck config.json --schema schema.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional


__version__ = "1.0.0"
PROG = "confcheck"


# ── Data types ────────────────────────────────────────────────────────────────

class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class FileType(Enum):
    JSON = "json"
    TOML = "toml"
    YAML = "yaml"
    UNKNOWN = "unknown"


@dataclass
class Issue:
    """A single validation issue."""
    rule: str
    severity: Severity
    message: str
    line: int = 0
    column: int = 0


@dataclass
class CheckResult:
    """Result of checking a single config file."""
    file_path: str
    file_type: FileType
    valid: bool = True
    parsed: bool = False
    issues: list[Issue] = field(default_factory=list)
    data: Any = None          # Parsed data (for schema validation)


# ── File type detection ───────────────────────────────────────────────────────

def detect_type(path: str) -> FileType:
    ext = Path(path).suffix.lower()
    type_map = {
        ".json": FileType.JSON,
        ".jsonc": FileType.JSON,
        ".json5": FileType.JSON,
        ".toml": FileType.TOML,
        ".yaml": FileType.YAML,
        ".yml": FileType.YAML,
    }
    return type_map.get(ext, FileType.UNKNOWN)


# ── JSON validation ──────────────────────────────────────────────────────────

def check_json(content: str, file_path: str) -> CheckResult:
    """Validate a JSON file."""
    result = CheckResult(file_path=file_path, file_type=FileType.JSON)

    try:
        data = json.loads(content)
        result.parsed = True
        result.data = data
    except json.JSONDecodeError as e:
        result.valid = False
        result.issues.append(Issue(
            rule="json-syntax",
            severity=Severity.ERROR,
            message=f"JSON syntax error: {e.msg}",
            line=e.lineno,
            column=e.colno,
        ))
        return result

    # JSON-specific checks
    _check_json_pitfalls(content, result)

    return result


def _check_json_pitfalls(content: str, result: CheckResult) -> None:
    """Check for common JSON pitfalls."""
    lines = content.split("\n")

    for i, line in enumerate(lines, 1):
        stripped = line.strip()

        # Trailing commas (common mistake, invalid in JSON)
        # Only flag when comma is immediately before ] or } (next non-blank line)
        if re.search(r",\s*$", stripped):
            for j in range(i + 1, min(i + 6, len(lines) + 1)):
                next_line = lines[j - 1].strip() if j <= len(lines) else ""
                if not next_line:
                    continue  # Skip blank lines
                if next_line.startswith("]") or next_line.startswith("}"):
                    result.issues.append(Issue(
                        rule="json-trailing-comma",
                        severity=Severity.WARNING,
                        message="Trailing comma before closing bracket",
                        line=i,
                    ))
                break  # Stop at first non-blank line

        # Comments (not valid JSON, but people try)
        if stripped.startswith("//") or stripped.startswith("/*"):
            result.issues.append(Issue(
                rule="json-comment",
                severity=Severity.INFO,
                message="Comments are not valid in JSON (use JSONC or remove)",
                line=i,
            ))

    # Duplicate keys (harder to detect post-parse, check content)
    _check_duplicate_keys(content, result)


def _check_duplicate_keys(content: str, result: CheckResult) -> None:
    """Check for duplicate keys in JSON objects."""
    # Simple heuristic: find key patterns and check for duplicates per object
    key_pattern = re.compile(r'"([^"]+)"\s*:')

    # Track keys per nesting level (simplified)
    brace_depth = 0
    keys_at_depth: dict[int, list[tuple[str, int]]] = {}

    for i, line in enumerate(content.split("\n"), 1):
        for char in line:
            if char == "{":
                brace_depth += 1
                keys_at_depth[brace_depth] = []
            elif char == "}":
                # Check for duplicates at this depth
                if brace_depth in keys_at_depth:
                    seen = {}
                    for key, line_num in keys_at_depth[brace_depth]:
                        if key in seen:
                            result.issues.append(Issue(
                                rule="json-duplicate-key",
                                severity=Severity.WARNING,
                                message=f"Duplicate key '{key}' (first at line {seen[key]})",
                                line=line_num,
                            ))
                        else:
                            seen[key] = line_num
                    del keys_at_depth[brace_depth]
                brace_depth = max(0, brace_depth - 1)

        for m in key_pattern.finditer(line):
            key = m.group(1)
            if brace_depth in keys_at_depth:
                keys_at_depth[brace_depth].append((key, i))


# ── TOML validation ──────────────────────────────────────────────────────────

def check_toml(content: str, file_path: str) -> CheckResult:
    """Validate a TOML file."""
    result = CheckResult(file_path=file_path, file_type=FileType.TOML)

    # Try tomllib (Python 3.11+)
    try:
        import tomllib
        try:
            data = tomllib.loads(content)
            result.parsed = True
            result.data = data
        except tomllib.TOMLDecodeError as e:
            result.valid = False
            msg = str(e)
            # Try to extract line number
            line_match = re.search(r"line (\d+)", msg)
            line = int(line_match.group(1)) if line_match else 0
            result.issues.append(Issue(
                rule="toml-syntax",
                severity=Severity.ERROR,
                message=f"TOML syntax error: {msg}",
                line=line,
            ))
            return result
    except ImportError:
        # Python < 3.11 — do basic checks without full parsing
        result.issues.append(Issue(
            rule="toml-no-parser",
            severity=Severity.INFO,
            message="Full TOML parsing requires Python 3.11+ (tomllib). Running basic checks only.",
        ))
        _check_toml_basic(content, result)
        return result

    # TOML-specific checks
    _check_toml_pitfalls(content, result)

    return result


def _check_toml_basic(content: str, result: CheckResult) -> None:
    """Basic TOML checks without full parser."""
    lines = content.split("\n")

    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        # Check for tab indentation (TOML allows it, but it's unusual)
        if line.startswith("\t") and "=" in line:
            result.issues.append(Issue(
                rule="toml-tab-indent",
                severity=Severity.INFO,
                message="Tab indentation (spaces preferred in TOML)",
                line=i,
            ))

        # Bare keys with special characters
        if "=" in stripped and not stripped.startswith("["):
            key_part = stripped.split("=")[0].strip()
            if key_part and not key_part.startswith('"') and re.search(r"[^A-Za-z0-9_-]", key_part):
                result.issues.append(Issue(
                    rule="toml-bare-key",
                    severity=Severity.WARNING,
                    message=f"Bare key '{key_part}' contains special characters (should be quoted)",
                    line=i,
                ))


def _check_toml_pitfalls(content: str, result: CheckResult) -> None:
    """Check for common TOML pitfalls."""
    lines = content.split("\n")
    tables_seen = []

    for i, line in enumerate(lines, 1):
        stripped = line.strip()

        # Duplicate table headers
        table_match = re.match(r"^\[([^\]]+)\]$", stripped)
        if table_match:
            table_name = table_match.group(1).strip()
            if table_name in tables_seen:
                result.issues.append(Issue(
                    rule="toml-duplicate-table",
                    severity=Severity.WARNING,
                    message=f"Duplicate table header [{table_name}]",
                    line=i,
                ))
            tables_seen.append(table_name)


# ── YAML validation ──────────────────────────────────────────────────────────

# YAML values that are surprisingly truthy/falsy
YAML_TRUTHY_TRAPS = {
    "yes": "boolean true (use 'true' or quote it)",
    "no": "boolean false (use 'false' or quote it)",
    "on": "boolean true (use 'true' or quote it)",
    "off": "boolean false (use 'false' or quote it)",
    "y": "boolean true (use 'true' or quote it)",
    "n": "boolean false (use 'false' or quote it)",
}

# The Norway problem
YAML_COUNTRY_TRAPS = {
    "NO": "boolean false in YAML 1.1 (the 'Norway problem' — quote it: 'NO')",
    "no": "boolean false in YAML 1.1 (quote it: 'no')",
}

# Values that become unexpected types
YAML_TYPE_TRAPS = {
    "null": "null value (quote if you want the string 'null')",
    "~": "null value",
    "1_000": "integer 1000 (underscores are digit separators)",
    "0o10": "octal 8",
    "0x1A": "hexadecimal 26",
    ".inf": "infinity",
    ".nan": "not-a-number",
}


def check_yaml(content: str, file_path: str) -> CheckResult:
    """Lint a YAML file for common pitfalls."""
    result = CheckResult(file_path=file_path, file_type=FileType.YAML)

    lines = content.split("\n")

    # Basic syntax checks
    indent_sizes = set()
    prev_indent = 0

    for i, line in enumerate(lines, 1):
        raw = line
        stripped = line.strip()

        if not stripped or stripped.startswith("#"):
            continue

        # Tab check
        if "\t" in line and not line.strip().startswith("#"):
            result.valid = False
            result.issues.append(Issue(
                rule="yaml-tab",
                severity=Severity.ERROR,
                message="Tabs are not allowed in YAML (use spaces)",
                line=i,
            ))

        # Indentation consistency
        if stripped and not stripped.startswith("-"):
            indent = len(raw) - len(raw.lstrip(" "))
            if indent > 0:
                indent_sizes.add(indent)

        # Truthy/falsy value traps
        value_match = re.match(r"^[\s-]*[\w.-]+\s*:\s*(.+)$", line)
        if value_match:
            value = value_match.group(1).strip()
            # Remove comments
            if " #" in value:
                value = value[:value.index(" #")].strip()

            # Check for truthy traps (unquoted)
            if not value.startswith(("'", '"', "[", "{", "|", ">")):
                lower_val = value.lower() if value else ""

                if value in YAML_COUNTRY_TRAPS:
                    result.issues.append(Issue(
                        rule="yaml-norway",
                        severity=Severity.WARNING,
                        message=f"Value '{value}' is {YAML_COUNTRY_TRAPS[value]}",
                        line=i,
                    ))
                elif lower_val in YAML_TRUTHY_TRAPS:
                    result.issues.append(Issue(
                        rule="yaml-truthy",
                        severity=Severity.WARNING,
                        message=f"Value '{value}' is {YAML_TRUTHY_TRAPS[lower_val]}",
                        line=i,
                    ))

                # Type traps
                if value in YAML_TYPE_TRAPS:
                    result.issues.append(Issue(
                        rule="yaml-type",
                        severity=Severity.INFO,
                        message=f"Value '{value}' is parsed as {YAML_TYPE_TRAPS[value]}",
                        line=i,
                    ))

        # Duplicate keys at same level (basic check)
        # Multi-document separator
        if stripped == "---" and i > 1:
            result.issues.append(Issue(
                rule="yaml-multi-doc",
                severity=Severity.INFO,
                message="Multi-document YAML (--- separator found)",
                line=i,
            ))

        # Long lines
        if len(line) > 200:
            result.issues.append(Issue(
                rule="yaml-long-line",
                severity=Severity.INFO,
                message=f"Line is {len(line)} chars (consider using block scalars)",
                line=i,
            ))

    # Mixed indentation
    if len(indent_sizes) > 2:
        result.issues.append(Issue(
            rule="yaml-mixed-indent",
            severity=Severity.WARNING,
            message=f"Inconsistent indentation sizes: {sorted(indent_sizes)}",
        ))

    # Empty file
    if not content.strip():
        result.issues.append(Issue(
            rule="yaml-empty",
            severity=Severity.WARNING,
            message="File is empty",
        ))

    # Mark as parsed if no errors
    if not any(i.severity == Severity.ERROR for i in result.issues):
        result.parsed = True

    return result


# ── JSON Schema validation (subset) ──────────────────────────────────────────

def validate_schema(data: Any, schema: dict, path: str = "$") -> list[Issue]:
    """Validate data against a JSON Schema (subset)."""
    issues = []

    schema_type = schema.get("type")
    if schema_type:
        type_map = {
            "object": dict,
            "array": list,
            "string": str,
            "number": (int, float),
            "integer": int,
            "boolean": bool,
            "null": type(None),
        }
        expected = type_map.get(schema_type)
        if expected and not isinstance(data, expected):
            actual_type = type(data).__name__
            issues.append(Issue(
                rule="schema-type",
                severity=Severity.ERROR,
                message=f"At {path}: expected {schema_type}, got {actual_type}",
            ))
            return issues

    # Object validation
    if isinstance(data, dict):
        # Required fields
        required = schema.get("required", [])
        for req in required:
            if req not in data:
                issues.append(Issue(
                    rule="schema-required",
                    severity=Severity.ERROR,
                    message=f"At {path}: missing required key '{req}'",
                ))

        # Property schemas
        properties = schema.get("properties", {})
        for key, prop_schema in properties.items():
            if key in data:
                issues.extend(validate_schema(data[key], prop_schema, f"{path}.{key}"))

        # Additional properties
        if schema.get("additionalProperties") is False:
            allowed = set(properties.keys())
            for key in data:
                if key not in allowed:
                    issues.append(Issue(
                        rule="schema-additional",
                        severity=Severity.WARNING,
                        message=f"At {path}: unexpected key '{key}'",
                    ))

    # Array validation
    if isinstance(data, list):
        items_schema = schema.get("items")
        if items_schema:
            for idx, item in enumerate(data):
                issues.extend(validate_schema(item, items_schema, f"{path}[{idx}]"))

        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if min_items is not None and len(data) < min_items:
            issues.append(Issue(
                rule="schema-minItems",
                severity=Severity.ERROR,
                message=f"At {path}: array has {len(data)} items (minimum {min_items})",
            ))
        if max_items is not None and len(data) > max_items:
            issues.append(Issue(
                rule="schema-maxItems",
                severity=Severity.ERROR,
                message=f"At {path}: array has {len(data)} items (maximum {max_items})",
            ))

    # String validation
    if isinstance(data, str):
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        pattern = schema.get("pattern")
        enum = schema.get("enum")

        if min_len is not None and len(data) < min_len:
            issues.append(Issue(
                rule="schema-minLength",
                severity=Severity.ERROR,
                message=f"At {path}: string length {len(data)} < minimum {min_len}",
            ))
        if max_len is not None and len(data) > max_len:
            issues.append(Issue(
                rule="schema-maxLength",
                severity=Severity.ERROR,
                message=f"At {path}: string length {len(data)} > maximum {max_len}",
            ))
        if pattern and not re.search(pattern, data):
            issues.append(Issue(
                rule="schema-pattern",
                severity=Severity.ERROR,
                message=f"At {path}: does not match pattern '{pattern}'",
            ))
        if enum and data not in enum:
            issues.append(Issue(
                rule="schema-enum",
                severity=Severity.ERROR,
                message=f"At {path}: '{data}' not in allowed values {enum}",
            ))

    # Number validation
    if isinstance(data, (int, float)):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        enum = schema.get("enum")

        if minimum is not None and data < minimum:
            issues.append(Issue(
                rule="schema-minimum",
                severity=Severity.ERROR,
                message=f"At {path}: {data} < minimum {minimum}",
            ))
        if maximum is not None and data > maximum:
            issues.append(Issue(
                rule="schema-maximum",
                severity=Severity.ERROR,
                message=f"At {path}: {data} > maximum {maximum}",
            ))
        if enum and data not in enum:
            issues.append(Issue(
                rule="schema-enum",
                severity=Severity.ERROR,
                message=f"At {path}: {data} not in allowed values {enum}",
            ))

    return issues


# ── Output formatting ─────────────────────────────────────────────────────────

USE_COLOR = sys.stdout.isatty()

def _c(code: str, text: str) -> str:
    if not USE_COLOR:
        return text
    return f"\033[{code}m{text}\033[0m"

def green(t: str) -> str: return _c("32", t)
def red(t: str) -> str: return _c("31", t)
def yellow(t: str) -> str: return _c("33", t)
def cyan(t: str) -> str: return _c("36", t)
def bold(t: str) -> str: return _c("1", t)
def dim(t: str) -> str: return _c("2", t)


SEV_ICON = {
    Severity.ERROR: red("✗"),
    Severity.WARNING: yellow("⚠"),
    Severity.INFO: dim("ℹ"),
}


def format_text(results: list[CheckResult], verbose: bool = False) -> str:
    lines = []
    lines.append(bold(f"{PROG} v{__version__}"))
    lines.append("")

    total_errors = 0
    total_warnings = 0
    total_valid = 0

    for result in results:
        errors = [i for i in result.issues if i.severity == Severity.ERROR]
        warnings = [i for i in result.issues if i.severity == Severity.WARNING]
        infos = [i for i in result.issues if i.severity == Severity.INFO]

        total_errors += len(errors)
        total_warnings += len(warnings)

        icon = green("✓") if result.valid and not errors else red("✗")
        if not errors and warnings:
            icon = yellow("●")

        type_badge = dim(f"[{result.file_type.value}]")
        lines.append(f"  {icon} {bold(result.file_path)} {type_badge}")

        if not errors and not warnings and not verbose:
            if result.parsed:
                pass  # Clean, show nothing
            continue

        for issue in result.issues:
            if issue.severity == Severity.INFO and not verbose:
                continue
            sev = SEV_ICON[issue.severity]
            loc = f":{issue.line}" if issue.line else ""
            rule = dim(f"[{issue.rule}]")
            lines.append(f"    {sev} {rule}{dim(loc)} {issue.message}")

        if errors:
            total_errors += 0  # already counted
        else:
            total_valid += 1

    lines.append("")
    lines.append(dim("─" * 55))

    total = len(results)
    valid_count = sum(1 for r in results if r.valid and not any(i.severity == Severity.ERROR for i in r.issues))
    invalid_count = total - valid_count

    parts = []
    if valid_count: parts.append(green(f"✓ {valid_count} valid"))
    if invalid_count: parts.append(red(f"✗ {invalid_count} invalid"))
    if total_warnings: parts.append(yellow(f"⚠ {total_warnings} warnings"))

    lines.append(f"{total} file{'s' if total != 1 else ''}: {', '.join(parts)}")

    if invalid_count == 0:
        lines.append(green("All config files are valid ✓"))
    else:
        lines.append(red(f"{invalid_count} file{'s' if invalid_count != 1 else ''} have errors"))

    return "\n".join(lines)


def format_json(results: list[CheckResult]) -> str:
    data = {
        "version": __version__,
        "results": [
            {
                "file": r.file_path,
                "type": r.file_type.value,
                "valid": r.valid and not any(i.severity == Severity.ERROR for i in r.issues),
                "parsed": r.parsed,
                "issues": [
                    {
                        "rule": i.rule,
                        "severity": i.severity.value,
                        "message": i.message,
                        "line": i.line or None,
                        "column": i.column or None,
                    }
                    for i in r.issues
                ],
            }
            for r in results
        ],
        "summary": {
            "total": len(results),
            "valid": sum(1 for r in results if r.valid and not any(i.severity == Severity.ERROR for i in r.issues)),
            "invalid": sum(1 for r in results if not r.valid or any(i.severity == Severity.ERROR for i in r.issues)),
            "errors": sum(1 for r in results for i in r.issues if i.severity == Severity.ERROR),
            "warnings": sum(1 for r in results for i in r.issues if i.severity == Severity.WARNING),
        },
    }
    return json.dumps(data, indent=2)


# ── Main ──────────────────────────────────────────────────────────────────────

def check_file(file_path: str, schema: dict | None = None) -> CheckResult:
    """Check a single config file."""
    path = Path(file_path)
    if not path.exists():
        return CheckResult(
            file_path=file_path,
            file_type=FileType.UNKNOWN,
            valid=False,
            issues=[Issue(
                rule="file-not-found",
                severity=Severity.ERROR,
                message=f"File not found: {file_path}",
            )],
        )

    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return CheckResult(
            file_path=file_path,
            file_type=FileType.UNKNOWN,
            valid=False,
            issues=[Issue(
                rule="encoding",
                severity=Severity.ERROR,
                message="File is not valid UTF-8",
            )],
        )

    file_type = detect_type(file_path)

    if file_type == FileType.JSON:
        result = check_json(content, file_path)
    elif file_type == FileType.TOML:
        result = check_toml(content, file_path)
    elif file_type == FileType.YAML:
        result = check_yaml(content, file_path)
    else:
        # Try JSON first, then give up
        try:
            json.loads(content)
            result = check_json(content, file_path)
        except json.JSONDecodeError:
            result = CheckResult(
                file_path=file_path,
                file_type=FileType.UNKNOWN,
                valid=False,
                issues=[Issue(
                    rule="unknown-type",
                    severity=Severity.ERROR,
                    message="Cannot determine file type. Use .json, .toml, .yaml, or .yml extension.",
                )],
            )

    # Schema validation (JSON/TOML only, needs parsed data)
    if schema and result.parsed and result.data is not None:
        schema_issues = validate_schema(result.data, schema)
        result.issues.extend(schema_issues)
        if any(i.severity == Severity.ERROR for i in schema_issues):
            result.valid = False

    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Validate and lint configuration files (JSON, TOML, YAML).",
        epilog=(
            "Checks:\n"
            "  JSON:  syntax, trailing commas, comments, duplicate keys\n"
            "  TOML:  syntax (3.11+), duplicate tables, bare key issues\n"
            "  YAML:  tabs, truthy traps (yes/no/on/off), Norway problem,\n"
            "         type coercions, mixed indentation, long lines\n"
            "  Schema: type, required, properties, enum, min/max, pattern\n"
            "\n"
            "Examples:\n"
            "  %(prog)s config.json                    Validate JSON\n"
            "  %(prog)s config.toml                    Validate TOML\n"
            "  %(prog)s config.yaml                    Lint YAML\n"
            "  %(prog)s *.json --check                 CI mode\n"
            "  %(prog)s config.json --schema schema.json  Validate against schema\n"
            "  %(prog)s config.json config.yaml -v     Check multiple, verbose\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "files", nargs="+",
        help="Config files to check"
    )
    parser.add_argument(
        "--schema", metavar="FILE",
        help="JSON Schema file to validate against"
    )
    parser.add_argument(
        "--format", choices=["text", "json"], default="text",
        help="Output format (default: text)"
    )
    parser.add_argument(
        "--check", action="store_true",
        help="CI mode: exit 1 on errors"
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true",
        help="Show all findings including info"
    )
    parser.add_argument(
        "--no-color", action="store_true",
        help="Disable colored output"
    )

    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    return parser


def main(argv: list[str] | None = None) -> int:
    global USE_COLOR

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.no_color:
        USE_COLOR = False

    # Load schema if provided
    schema = None
    if args.schema:
        schema_path = Path(args.schema)
        if not schema_path.exists():
            print(f"Error: Schema file not found: {args.schema}", file=sys.stderr)
            return 1
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"Error: Invalid schema JSON: {e}", file=sys.stderr)
            return 1

    # Expand globs
    import glob
    files = []
    for pattern in args.files:
        if "*" in pattern or "?" in pattern:
            files.extend(sorted(glob.glob(pattern)))
        else:
            files.append(pattern)

    if not files:
        print("Error: No files specified", file=sys.stderr)
        return 1

    # Check files
    results = [check_file(f, schema) for f in files]

    # Output
    if args.format == "json":
        print(format_json(results))
    else:
        print(format_text(results, verbose=args.verbose))

    # Exit code
    has_errors = any(
        not r.valid or any(i.severity == Severity.ERROR for i in r.issues)
        for r in results
    )

    if args.check and has_errors:
        return 1

    return 1 if has_errors else 0


if __name__ == "__main__":
    sys.exit(main())
