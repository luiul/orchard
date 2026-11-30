"""Legacy router discovery and sync command.

Historical design: https://github.com/luiul/dotfiles/issues/27
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

import pi_model_sync
from pi_model_sync.artifacts import atomic_write, read_patterns, settings_drift
from pi_model_sync.catalog import CatalogError, load_catalog
from pi_model_sync.ladder import ROUTER
from pi_model_sync.paths import Config, ConfigError
from pi_model_sync.pipeline import Pipeline, RouterUnreachableError, run_pipeline
from pi_model_sync.probe import ProbeStatus
from pi_model_sync.report import build_table, drift_sections, report_json, summarize

app = typer.Typer(
    help="Discover and sync Pi models through ai-model-router.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)
stdout = Console()
stderr = Console(stderr=True)


def _version_callback(value: bool) -> None:
    if value:
        stdout.print(f"pi-model-sync {pi_model_sync.__version__}")
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[bool, typer.Option("--version", callback=_version_callback, is_eager=True)] = False,
) -> None:
    """Legacy router command. Prefer Orchard for structured probe validation."""


def _config(
    *, probe_timeout: int | None = None, probe_concurrency: int | None = None, probe_fail_circuit: int | None = None
) -> Config:
    try:
        return Config.from_env(
            probe_timeout=probe_timeout, probe_concurrency=probe_concurrency, probe_fail_circuit=probe_fail_circuit
        )
    except ConfigError as e:
        stderr.print(str(e))
        raise typer.Exit(2) from e


def _run_pipeline(cfg: Config, *, do_probe: bool, strict: bool) -> Pipeline:
    try:
        return asyncio.run(run_pipeline(cfg, do_probe=do_probe, strict=strict))
    except (RouterUnreachableError, CatalogError, OSError, ValueError) as e:
        stderr.print(str(e))
        raise typer.Exit(1) from e


def _check_circuit(pipeline: Pipeline) -> None:
    if pipeline.probes is not None and pipeline.probes.tripped:
        stderr.print("Circuit breaker tripped. Nothing was written. Fix the reported failures before rerunning.")
        raise typer.Exit(1)


def _print_report(pipeline: Pipeline) -> None:
    stdout.print(summarize(pipeline))
    stdout.print(build_table(pipeline.rows()))
    for title, items, hint in drift_sections(pipeline.drift()):
        stdout.print(f"\n{title} ({len(items)}): {hint}")
        for item in items:
            stdout.print(f"  {item}")


@app.command()
def fetch(
    catalog_only: Annotated[bool, typer.Option("--catalog-only", help="Skip the router.")] = False,
    strict: Annotated[bool, typer.Option("--strict", help="Fail when the router is unreachable.")] = False,
) -> None:
    """Discover the Pi catalog and router deployment without model calls."""
    if catalog_only:
        try:
            catalog = load_catalog()
        except CatalogError as e:
            stderr.print(str(e))
            raise typer.Exit(1) from e
        table = Table(header_style="bold")
        for column in ("provider", "model", "context", "max-out", "thinking", "images"):
            table.add_column(column)
        for entry in catalog:
            table.add_row(entry.provider, entry.id, entry.context, entry.max_out, entry.thinking, entry.images)
        stdout.print(table)
        return
    stdout.print(summarize(_run_pipeline(_config(), do_probe=False, strict=strict)))


@app.command()
def probe(
    timeout: Annotated[int, typer.Option(envvar="PROBE_TIMEOUT", min=1)] = 45,
    concurrency: Annotated[int, typer.Option(envvar="PROBE_CONCURRENCY", min=1)] = 3,
    fail_circuit: Annotated[int, typer.Option(envvar="PROBE_FAIL_CIRCUIT", min=1)] = 6,
) -> None:
    """Probe every deployed router model in an isolated Pi config."""
    cfg = _config(probe_timeout=timeout, probe_concurrency=concurrency, probe_fail_circuit=fail_circuit)
    pipeline = _run_pipeline(cfg, do_probe=True, strict=False)
    assert pipeline.probes is not None
    ok = sum(o.status is ProbeStatus.OK for o in pipeline.probes.outcomes)
    stdout.print(f"{ok}/{len(pipeline.probes.outcomes)} probes OK")
    _check_circuit(pipeline)


@app.command()
def report(
    as_json: Annotated[bool, typer.Option("--json")] = False,
    no_probe: Annotated[bool, typer.Option("--no-probe")] = False,
    strict: Annotated[bool, typer.Option("--strict")] = False,
) -> None:
    """Report router availability and scope without writing files."""
    pipeline = _run_pipeline(_config(), do_probe=not no_probe, strict=strict)
    if as_json:
        stdout.print(report_json(pipeline, pipeline.rows(), pipeline.drift(), datetime.now(UTC).isoformat()))
    else:
        _print_report(pipeline)
    _check_circuit(pipeline)


@app.command()
def sync(
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    strict: Annotated[bool, typer.Option("--strict")] = False,
) -> None:
    """Verify every deployed router model, then replace only its models array."""
    cfg = _config()
    if warning := settings_drift(cfg.pi_settings, cfg.live_settings):
        stderr.print(f"settings drift: {warning}")
        raise typer.Exit(1)
    pipeline = _run_pipeline(cfg, do_probe=True, strict=strict)
    _check_circuit(pipeline)
    _print_report(pipeline)
    probes = pipeline.probes
    verified = (
        {o.id for o in probes.outcomes if o.provider == ROUTER and o.status is ProbeStatus.OK} if probes else set()
    )
    if (
        not pipeline.router.reachable
        or not pipeline.router.deployed
        or probes is None
        or len(probes.outcomes) != len(pipeline.router.deployed)
        or verified != set(pipeline.router.deployed)
        or any(o.systemic or o.status is not ProbeStatus.OK for o in probes.outcomes)
    ):
        stderr.print("Sync refused: incomplete router probes. Files unchanged.")
        raise typer.Exit(1)
    try:
        if (
            settings_drift(cfg.pi_settings, cfg.live_settings)
            or read_patterns(cfg.pi_settings) != pipeline.patterns
            or cfg.models_json.read_text() != pipeline.router_config
            or not pipeline.proposed_config
        ):
            raise ValueError("configuration changed during probes")
        if dry_run:
            stdout.print("Preview only. No files changed.")
            return
        atomic_write(cfg.models_json, pipeline.proposed_config)
    except (OSError, ValueError) as e:
        stderr.print(f"Sync refused: {e}")
        raise typer.Exit(1) from e
    stdout.print(f"Updated {len(verified)} router models in {cfg.models_json}; settings unchanged.")
