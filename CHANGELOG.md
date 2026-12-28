# Changelog

## 0.2.0 - 2026-12-28
- GitHub Action: `uses: jenam977-dot/api-contract-guardian@v0.2.0`
  (inputs: `old`, `new`, `fail-on`, `format`, `version`; passed via
  environment variables, never interpolated into shell commands).
  Dogfooded in this repo's CI (identical specs pass; the petstore v1→v2
  example shows breaking findings).

## 0.1.0 - 2026-12-27
- First release on PyPI.
