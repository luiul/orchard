"""Router-only regression checks. All sources and model calls are local fakes."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pi_model_sync import cli, pipeline
from pi_model_sync.ladder import ROUTER, CatalogEntry, Rung
from pi_model_sync.paths import Config
from pi_model_sync.probe import ProbeBatch, ProbeOutcome, ProbeStatus
from pi_model_sync.router import RouterDeployment, RouterModelEntry


@pytest.fixture()
def router_fixture(tmp_path, monkeypatch):
    cfg = Config.from_env({"DOTFILES": str(tmp_path), "ROUTER_BASE_URL": "https://router.test/v1"})
    cfg.pi_settings.parent.mkdir(parents=True)
    cfg = replace(cfg, live_settings=tmp_path / "live.json")
    settings = {"defaultProvider": "google-vertex", "defaultModel": "gemini-native", "enabledModels": ["*"]}
    cfg.pi_settings.write_text(json.dumps(settings))
    cfg.live_settings.write_text(json.dumps(settings))
    cfg.models_json.write_text(
        json.dumps(
            {
                "providers": {
                    "google-vertex": {"models": [{"id": "gemini-native", "contextWindow": 1000000}]},
                    "unrelated": {"apiKey": "$OTHER_KEY"},
                    ROUTER: {
                        "baseUrl": cfg.router_base_url,
                        "api": "openai-completions",
                        "apiKey": "$AI_MODEL_ROUTER_API_KEY",
                        "models": [{"id": "old"}],
                    },
                }
            }
        )
    )
    deployment = RouterDeployment(
        reachable=True,
        deployed=["new"],
        entries={
            "new": RouterModelEntry(
                id="new", entry={"id": "new", "contextWindow": 200000, "maxTokens": 64000}, sources={}
            )
        },
    )
    monkeypatch.setattr(
        pipeline, "load_catalog", lambda: [CatalogEntry("google-vertex", "gemini-native", "1M", "64K", "yes", "yes")]
    )
    monkeypatch.setattr(pipeline, "fetch_router", lambda _: deployment)
    monkeypatch.setattr(cli, "_config", lambda **_: cfg)
    staged = []

    async def fake_probe(targets, probe_cfg):
        if not targets:
            return ProbeBatch([], tripped=False)
        assert targets == [("new", ROUTER)]
        staged.append(Path(probe_cfg.probe_agent_dir))
        data = json.loads((staged[-1] / "models.json").read_text())
        assert set(data["providers"]) == {ROUTER}
        assert data["providers"][ROUTER]["models"][0]["id"] == "new"
        return ProbeBatch([ProbeOutcome("new", ROUTER, ProbeStatus.OK)], tripped=False)

    monkeypatch.setattr(pipeline, "probe_all", fake_probe)
    return cfg, deployment, staged


def test_pipeline_probes_new_router_id_without_catalog_or_aws(router_fixture):
    cfg, _, staged = router_fixture
    result = asyncio.run(pipeline.run_pipeline(cfg, do_probe=True, strict=False))
    assert result.invocable_router() == ["new"]
    assert len(result.rows()) == 1
    assert result.rows()[0].provider == ROUTER
    assert all(not path.exists() for path in staged)


def test_provider_qualified_router_scope_and_native_patterns(router_fixture):
    cfg, _, _ = router_fixture
    patterns = [
        "ai-model-router/*:high",
        "google-vertex/*",
        "google-vertex/not-in-catalog",
        "gemini-native",
        "unknown-bare-pattern",
        "ai-model-router/missing",
    ]
    cfg.pi_settings.write_text(json.dumps({"enabledModels": patterns}))
    result = asyncio.run(pipeline.run_pipeline(cfg, do_probe=True, strict=False))
    assert result.rows()[0].enabled is Rung.YES
    assert result.drift().dead_patterns == ["ai-model-router/missing"]
    assert result.drift().invocable_uncovered == []


def test_discovery_does_not_claim_invocability(router_fixture):
    cfg, _, _ = router_fixture
    result = asyncio.run(pipeline.run_pipeline(cfg, do_probe=False, strict=False))
    assert result.invocable_router() == []
    assert result.drift().dead_patterns == []


@pytest.mark.parametrize("dry_run", [True, False])
def test_sync_single_output_preserves_vertex_settings_and_old_map(router_fixture, dry_run):
    cfg, _, staged = router_fixture
    legacy = cfg.models_json.with_name("bedrock-models.json")
    legacy.write_text("malformed historical map")
    before = {path: path.read_bytes() for path in (cfg.pi_settings, cfg.live_settings, legacy)}
    original = cfg.models_json.read_text()
    result = CliRunner().invoke(cli.app, ["sync", *(["--dry-run"] if dry_run else [])])
    assert result.exit_code == 0, result.output
    assert all(path.read_bytes() == content for path, content in before.items())
    assert all(not path.exists() for path in staged)
    assert not list(cfg.models_json.parent.glob("*.tmp"))
    if dry_run:
        assert cfg.models_json.read_text() == original
    else:
        updated = json.loads(cfg.models_json.read_text())
        for provider in ("google-vertex", "unrelated"):
            assert updated["providers"][provider] == json.loads(original)["providers"][provider]
        assert updated["providers"][ROUTER]["models"][0]["id"] == "new"


@pytest.mark.parametrize(
    "failure", ["unreachable", "empty", "failed", "systemic", "skipped", "missing", "tripped", "changed", "scope drift"]
)
def test_sync_refuses_incomplete_evidence_without_writes(router_fixture, monkeypatch, failure):
    cfg, deployment, _ = router_fixture
    original = cfg.models_json.read_text()
    if failure == "unreachable":
        deployment.reachable = False
    if failure == "empty":
        deployment.deployed, deployment.entries = [], {}
    if failure == "scope drift":
        cfg.live_settings.write_text('{"enabledModels":["different"]}')
    real_probe = pipeline.probe_all

    async def broken(targets, probe_cfg):
        batch = await real_probe(targets, probe_cfg)
        if failure == "failed":
            batch.outcomes = [ProbeOutcome("new", ROUTER, ProbeStatus.FAIL)]
        elif failure == "systemic":
            batch.outcomes = [ProbeOutcome("new", ROUTER, ProbeStatus.FAIL, systemic=True)]
        elif failure == "skipped":
            batch.outcomes = [ProbeOutcome("new", ROUTER, ProbeStatus.SKIP)]
        elif failure == "missing":
            batch.outcomes = []
        elif failure == "tripped":
            batch.tripped = True
        elif failure == "changed":
            cfg.models_json.write_text(original + "\n")
        return batch

    monkeypatch.setattr(pipeline, "probe_all", broken)
    result = CliRunner().invoke(cli.app, ["sync"])
    assert result.exit_code == 1, result.output
    assert cfg.models_json.read_text() == original + ("\n" if failure == "changed" else "")


def test_sync_rejects_no_probe_flag():
    result = CliRunner().invoke(cli.app, ["sync", "--no-probe"])
    assert result.exit_code == 2
