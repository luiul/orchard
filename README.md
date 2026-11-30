# Orchard

**TLDR:** Orchard discovers and checks Pi models through the HelloFresh AI Model Router. Direct Amazon Bedrock discovery, regional probing, and region map writes are retired. Native `google-vertex` remains managed by Pi and is preserved during sync.

Orchard is a small Go command. Grove replaced the legacy installer in this setup. This repository still contains the Go runtime and the older Python `pi-model-sync` command for transition checks. Earlier development decisions remain in [the Orchard issue](https://github.com/luiul/orchard/issues/9) and [the original design issue](https://github.com/luiul/dotfiles/issues/27).

## Concepts

- **Catalog model:** Pi lists its ID in `pi --list-models`. This does not prove access.
- **Deployed model:** The router lists it in `/v1/models`. It might not yet be configured in Pi.
- **Candidate:** A deployed router ID to probe, including newly deployed IDs missing from Pi.
- **Invocable model:** A Pi probe returned a usable response for the requested provider and model.
- **Scoped model:** Pi's resolver includes it in the curated startup and cycling scope. Scope does not prove access.
- **Unknown:** A source failed, probing did not run, or the result is uncertain.

Orchard does not choose defaults or replace Pi's `/model` picker. It does not discover or probe native Vertex models. A scope pattern for another provider is outside Orchard's verification coverage, not proof that the model is unavailable.

## Use

Build from this checkout with `go run ./cmd/orchard <command>`. `make install` installs only after separate review and approval.

- `orchard fetch`: show catalog and router discovery without model calls. `--catalog-only` skips router requests.
- `orchard probe`: test deployed router candidates without writing configuration. Each call can incur provider cost. Tune with `--timeout`, `--concurrency`, and `--fail-circuit`.
- `orchard report`: show status and scope gaps. It probes by default. Use `--no-probe` for discovery only or `--json` for scripts.
- `orchard sync --dry-run`: probe and preview router ID changes without writes.
- `orchard sync`: probe and replace only the router models array when all evidence is complete.

`--strict` makes `fetch` and `report` fail when the router is unreachable. Sync always refuses incomplete discovery or probes. Sync does not accept `--no-probe`.

Progress goes to stderr. JSON report stdout remains one document. A tripped circuit breaker leaves completed results and unknown models in the report and exits with code 1. Orchard does not log in or retry the batch automatically.

## Sync contract

Sync changes only `providers["ai-model-router"].models` in `~/dotfiles/pi/.pi/agent/models.json`. All other bytes remain intact, including native Vertex definitions, unrelated providers, router authentication, endpoint settings, and formatting. Neither settings file nor any old Bedrock map is written or removed.

Orchard reads curated `enabledModels` patterns from the settings snapshot. If the live scope differs, sync stops before probing. Every deployed router ID is tested against generated definitions in an isolated temporary Pi directory. It contains no unrelated provider definitions or user extensions. The temporary directory is removed after the run.

Sync refuses unreachable discovery, missing definitions, skipped or systemic probes, failed router probes, and empty verified deployments. It also stops if the source models file or curated scope changes during probing. The single output file is replaced through a temporary file in the same directory. A failed preflight leaves it unchanged. Atomic replacement is not a lock against a separate writer racing after the final comparison.

Go probes use Pi's completed JSON assistant message. Provider and model must match the request. Empty, malformed, failed, or unfinished responses are not verified. Probe tools, extensions, project context, skills, and prompt templates are disabled. A short text probe checks this invocation path, not every tool or image capability.

## Configuration and network

`DOTFILES`, `PI_SETTINGS`, `MODELS_JSON`, and `MODEL_REGISTRY` override source paths. `PROBE_TIMEOUT`, `PROBE_CONCURRENCY`, and `PROBE_FAIL_CIRCUIT` control live probes. `ROUTER_BASE_URL` must match the router endpoint in `models.json`. `AI_MODEL_ROUTER_API_KEY` supplies the credential, with a fallback to the gitignored dotfiles `.env`. Never commit keys.

No AWS CLI, profile, region, credential check, or SDK is needed. Old AWS and Bedrock path environment variables have no effect. Router upstream metadata can still mention Bedrock, since that describes the router's backend rather than a direct client path.

The Go runtime runs `curl` for router discovery and Pi for probes. The Python command uses HTTPX for discovery. Pi catalog reads are offline. These subprocesses need their own network permissions. Orchard does not change firewall or TLS settings.

## Development

Run `make check` for format, vet, build, race tests, and golangci-lint. It does not install or deploy. Tests use captured metadata and local fakes without paid probes. Go runtime dependencies include `curl`, Node, and Pi. Run `ORCHARD_PI_INTEGRATION=1 go test ./internal/catalog` for the optional installed Pi scope check without model calls. The scope helper uses Pi's exported SDK resolver and fails if that API is unavailable. SDK discovery supports npm executables and the managed launcher's active release. `PI_PACKAGE_DIR` can select an explicit installed Pi package directory. The managed path follows `install/current-version`, or `PI_MANAGED_INSTALL_ROOT` when supplied by the launcher. No scope matching logic is copied into Orchard.

See the [shared Go conventions](https://github.com/luiul/dashkit/blob/main/CONVENTIONS.md) and [legacy command notes](docs/pi-model-sync.md). Captured AWS fixtures and older Pi probe/catalog outputs remain historical records. They are not active discovery sources.
