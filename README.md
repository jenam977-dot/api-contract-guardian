# API Contract Guardian

**Catch breaking API changes before your clients do.**

Compare two OpenAPI specs and get a direction-aware breaking-change report:
risk score, severity-graded findings with stable rule codes, probable-rename
detection, a suggested semver bump, and a ready-to-send migration guide for
your clients. Table, JSON, Markdown or a self-contained HTML report.

As a GitHub Action:

```yaml
- uses: actions/checkout@v4
- uses: jenam977-dot/api-contract-guardian@v0.2.0
  with:
    old: openapi-v1.yaml
    new: openapi-v2.yaml
    fail-on: breaking
```

Or directly:

```bash
pip install api-contract-guardian
api-guardian openapi-v1.yaml openapi-v2.yaml
```

```
API Contract Guardian — Pet Store API 1.4.0 -> 1.5.0
Verdict: BREAKING   Risk: 99/100 (grade F)   Suggested bump: major
Operations: 3 -> 2   Breaking: 9  Warnings: 3  Info: 4

✗ [BREAKING] AG001 GET /pets/{petId} — operation removed
✗ [BREAKING] AG060 GET /pets response 200 [application/json][].name — property removed
    ↳ Looks renamed to 'fullName' — update client code from 'name' to 'fullName'.
✗ [BREAKING] AG061 POST /pets requestBody [application/json].ownerId — required property added
    ↳ Existing clients do not send 'ownerId' and will get 400; give it a server
      default or make it optional.
! [WARNING ] AG090 info.version — breaking changes but major version not bumped
    ↳ Bump to 2.0.0 so clients can pin safely.
```

## Why direction-aware?

Most diff tools treat every change the same. Real compatibility is
asymmetric — requests and responses follow opposite rules:

| Change | In a request | In a response |
|---|---|---|
| Field removed | warning (silently ignored) | **breaking** |
| Required field added | **breaking** | info |
| Enum value removed | **breaking** | info |
| Enum value added | info | warning (exhaustive switch) |
| `maxLength` tightened | **breaking** | info |
| New type returned | — | **breaking** |
| Field no longer guaranteed | — | warning |

API Contract Guardian encodes these rules (contravariance for inputs,
covariance for outputs) so safe changes don't cry wolf and dangerous ones
don't slip through.

## What it checks

- **Operations** — removed/added, `operationId` renames (breaks generated
  SDKs), new deprecations, probable path renames
- **Parameters** — removed, newly required, required additions, schema diffs
- **Request bodies & responses** — media types removed, status codes
  removed/added, body became required
- **Schemas, recursively** — `$ref` resolution (cycle-safe), type
  widening/narrowing (`integer` ↔ `number` handled specially), enums,
  constraints (`min/maxLength`, bounds, `pattern`, item counts), `format`,
  `readOnly`/`writeOnly` flips, `oneOf`/`anyOf` variant counts,
  `additionalProperties` tightening, property renames
- **Security** — schemes removed/changed, new auth requirements
- **Servers** — base URLs removed
- **Versioning** — breaking changes without a major bump; suggested
  major/minor/patch bump

## Usage

```bash
api-guardian old.json new.yaml                     # table report, exit 1 if breaking
api-guardian old.json new.json --format json       # machine-readable
api-guardian old.json new.json --format markdown -o CHANGELOG-report.md
api-guardian old.json new.json --format html -o report.html
api-guardian old.json new.json --fail-on warning   # stricter CI gate
api-guardian old.json new.json --ignore AG011 --ignore-path /internal
```

Exit codes: `0` pass · `1` findings at/above `--fail-on` · `2` load error.
Drop it into CI to block accidental breaking changes in pull requests:

```yaml
- run: pip install api-contract-guardian
- run: api-guardian openapi-main.yaml openapi-pr.yaml --format markdown >> $GITHUB_STEP_SUMMARY
```

## Risk score

0–100 with diminishing weight per finding (breaking ≫ warning ≫ info) plus
the share of operations touched by breaking changes. Grade A (0) to F.
It is a triage signal, not a probability — one breaking change in a
heavily-used endpoint can hurt more than five in obscure ones.

## Input formats

OpenAPI 3.0 / 3.1 and Swagger 2.0, JSON or YAML. Zero dependencies:
JSON is native, YAML uses PyYAML when installed and otherwise a built-in
subset parser covering the constructs real-world specs use (nested maps,
sequences, flow values, block scalars). Install PyYAML if your spec uses
YAML anchors/aliases. External `$ref`s are compared by name; local refs
are fully resolved.

## Examples

`examples/petstore-v1.json` → `examples/petstore-v2.json` ships with the
repo — run the guardian on them to see a full report.

## Contributing

Issues and pull requests are welcome. Please include a minimal reproduction
(input file or scenario) for bugs, and a failing test for behaviour changes.

```bash
pip install -e . pytest
python -m pytest -q
```

Keep changes small and deterministic: no network calls in tests, no new
runtime dependencies without discussion, and never print secret values in
reports or test output.

## License

MIT
