# confcheck

**Validate and lint configuration files.**

Check JSON, TOML, and YAML config files for syntax errors, common pitfalls, and schema violations. Catches the bugs that silently break your deployments.

```
  ✗ config.json [json]
    ✗ [json-syntax]:4 JSON syntax error: Expecting ',' delimiter

  ● settings.yaml [yaml]
    ⚠ [yaml-truthy]:12 Value 'yes' is boolean true (use 'true' or quote it)
    ⚠ [yaml-norway]:8 Value 'NO' is boolean false in YAML 1.1 (quote it)

  ✗ app.json [json]
    ✗ [schema-required] At $: missing required key 'version'
    ✗ [schema-maximum] At $.database.port: 99999 > maximum 65535
```

Zero dependencies. Stdlib only. Single file.

## Install

```bash
curl -o confcheck.py https://raw.githubusercontent.com/kriskimmerle/confcheck/main/confcheck.py
chmod +x confcheck.py
```

## Usage

### Check config files

```bash
confcheck config.json
confcheck settings.yaml
confcheck pyproject.toml
confcheck *.json *.yaml
```

### Schema validation

```bash
confcheck config.json --schema schema.json
```

### CI mode

```bash
confcheck config.json --check   # Exit 1 on errors
```

### JSON output

```bash
confcheck config.json --format json
```

## What it checks

### JSON
- ✗ Syntax errors (missing commas, brackets, quotes)
- ⚠ Trailing commas (invalid in strict JSON)
- ⚠ Duplicate keys
- ℹ Comments (not valid JSON)

### YAML
- ✗ Tabs (not allowed in YAML)
- ⚠ **Truthy traps**: `yes`, `no`, `on`, `off` are booleans, not strings
- ⚠ **Norway problem**: `NO` is `false` in YAML 1.1
- ⚠ Mixed indentation
- ℹ Type coercions: `null`, `~`, `0x1A`, `.inf`
- ℹ Long lines, multi-document separators

### TOML
- ✗ Syntax errors (Python 3.11+ with tomllib)
- ⚠ Duplicate table headers
- ⚠ Bare keys with special characters
- ℹ Basic checks on older Python

### JSON Schema (subset)
- `type` — object, array, string, number, integer, boolean, null
- `required` — required object keys
- `properties` — nested property schemas
- `additionalProperties` — flag unexpected keys
- `enum` — allowed values
- `minimum`, `maximum` — number range
- `minLength`, `maxLength` — string length
- `pattern` — regex pattern match
- `items` — array item schema
- `minItems`, `maxItems` — array length

## The Norway problem

```yaml
countries:
  - US    # string "US"
  - GB    # string "GB"
  - NO    # boolean false! 🇳🇴💥
```

YAML 1.1 interprets `NO` as `false`. This has broken real production systems. confcheck warns you.

**Fix:** Quote it: `"NO"` or use YAML 1.2 (which doesn't have this issue).

## CI/CD integration

### GitHub Actions

```yaml
name: Config Check
on: pull_request

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Validate configs
        run: python confcheck.py config/*.json config/*.yaml --check
```

## Requirements

- Python 3.7+ (JSON and YAML checks)
- Python 3.11+ for full TOML parsing (basic checks on older versions)
- Zero dependencies (stdlib only)

## License

MIT
