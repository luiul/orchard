# pi-model-sync (legacy Python command)

**TLDR:** This command remains for transition checks. Use Go Orchard for structured response validation. Grove replaced the installer, not the need to preserve router behavior in these maintained command paths.

## Commands and safety

The Python command provides `fetch`, `probe`, `report`, and `sync` for `ai-model-router` only. It does not call AWS, discover direct Bedrock models, or write regional maps. Native `google-vertex` and other provider settings remain unchanged.

Sync always probes. The unsafe `sync --no-probe` flag is removed. Every deployed router ID is staged in an isolated Pi directory, including IDs missing from the current catalog. Sync refuses incomplete or failed probes, empty deployments, settings drift, and source changes during probing. Only the router models array is replaced, through a same-directory temporary file.

The legacy text classifier remains less precise than Go Orchard's JSON assistant validation. It can reject valid answers containing error words. Do not treat the Python report schema or text classifier as equivalent to the Go path. Reports still use the older `entitledDeployed` and `enabled` keys. Region fields are removed from both report schemas.

Legacy scope checks use case-sensitive globs on bare IDs or provider-qualified IDs, with thinking pins removed. For example, `ai-model-router/*:high` covers router models. Fuzzy names and provider globs still need the Go command's exact Pi resolver. Neither command calls a native provider pattern dead based only on router probes. Bare patterns without known matches remain uncertain.

See the [Orchard README](../README.md) for current concepts and configuration. Earlier design remains in [the original issue](https://github.com/luiul/dotfiles/issues/27). Captured AWS fixtures remain historical records, not runtime inputs.

## Development

Run `uv run --group dev pytest`, `uv run --group dev ruff check .`, `uv run --group dev ruff format --check .`, and `uv run --group dev ty check` for legacy checks. If `.venv` links to another checkout, use a task-owned `UV_PROJECT_ENVIRONMENT` outside the repository to avoid changing its editable install. Tests must use local fixtures, not live settings or paid probes.
