"""The pipeline: fetch -> candidates -> probe, shared by every command.

Each stage adds rung flags to the shared record set. `sync` layers artifact
writes on top; `fetch`/`probe`/`report` stop earlier. There is no caching of
source data between runs: Pi and the router are called fresh every time.
"""

from __future__ import annotations

import fnmatch
import json
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from pi_model_sync.artifacts import read_patterns, render_models_json, strip_pin
from pi_model_sync.catalog import load_catalog
from pi_model_sync.ladder import ROUTER, CatalogEntry, Drift, ModelRow, Rung
from pi_model_sync.paths import Config
from pi_model_sync.probe import ProbeBatch, ProbeStatus, probe_all
from pi_model_sync.router import RouterDeployment, fetch_router


def matches_pattern(pattern: str, provider: str, model_id: str) -> bool:
    """Legacy globs support bare IDs and exact provider-qualified IDs.

    Pi's fuzzy names and provider globs remain the Go SDK path's concern.
    """
    pattern = strip_pin(pattern)
    return fnmatch.fnmatchcase(model_id, pattern) or fnmatch.fnmatchcase(f"{provider}/{model_id}", pattern)


class RouterUnreachableError(Exception):
    """--strict was given and the router is unreachable."""


@dataclass
class Pipeline:
    cfg: Config
    catalog: list[CatalogEntry]
    router: RouterDeployment
    patterns: list[str]
    router_candidates: list[str]
    router_config: str = ""  # Exact source used for staged router probes.
    proposed_config: str = ""
    probes: ProbeBatch | None = None  # None under --no-probe

    @property
    def probed(self) -> bool:
        return self.probes is not None

    def catalog_ids(self, provider: str) -> set[str]:
        return {e.id for e in self.catalog if e.provider == provider}

    def invocable_router(self) -> list[str]:
        if self.probes is None:
            return []
        return sorted(o.id for o in self.probes.outcomes if o.provider == ROUTER and o.status is ProbeStatus.OK)

    def matchable_ids(self) -> set[str]:
        """Verified router IDs only. Discovery alone does not prove access."""
        return set(self.invocable_router())

    def rows(self) -> list[ModelRow]:
        probe_by_key = {}
        if self.probes is not None:
            for o in self.probes.outcomes:
                if o.status is not ProbeStatus.SKIP:
                    probe_by_key[(o.provider, o.id)] = o

        def enabled_flag(model_id: str) -> Rung:
            return Rung.YES if any(matches_pattern(p, ROUTER, model_id) for p in self.patterns) else Rung.NO

        rows: list[ModelRow] = []
        router_catalog = self.catalog_ids(ROUTER)
        deployed = set(self.router.deployed)
        for model_id in sorted(router_catalog | deployed):
            in_catalog = model_id in router_catalog
            is_deployed = model_id in deployed
            if not self.router.reachable:
                deployed_flag = candidate = invocable = Rung.UNKNOWN
            else:
                deployed_flag = Rung.YES if is_deployed else Rung.NO
                candidate = Rung.YES if is_deployed else Rung.NO
                invocable = Rung.UNKNOWN
                if self.probes is not None:
                    outcome = probe_by_key.get((ROUTER, model_id))
                    if outcome is not None:
                        if outcome.status is ProbeStatus.OK:
                            invocable = Rung.YES
                        elif not outcome.systemic and not self.probes.tripped:
                            invocable = Rung.NO
            note = ""
            if self.router.reachable:
                if is_deployed and not in_catalog:
                    note = "deployed but unknown to pi"
                elif in_catalog and not is_deployed:
                    note = "no longer deployed"
                elif self.probes is not None and (o := probe_by_key.get((ROUTER, model_id))) is not None:
                    note = o.reason
            else:
                note = "router unreachable"
            rows.append(
                ModelRow(
                    provider=ROUTER,
                    id=model_id,
                    catalog=Rung.YES if in_catalog else Rung.NO,
                    entitled_deployed=deployed_flag,
                    candidate=candidate,
                    invocable=invocable,
                    enabled=enabled_flag(model_id),
                    note=note,
                )
            )
        return rows

    def drift(self) -> Drift:
        verified = self.matchable_ids()
        uncovered = sorted(mid for mid in verified if not any(matches_pattern(p, ROUTER, mid) for p in self.patterns))
        dead = []
        for pattern in self.patterns:
            if any(matches_pattern(pattern, ROUTER, mid) for mid in verified):
                continue
            matches = [entry for entry in self.catalog if matches_pattern(pattern, entry.provider, entry.id)]
            # No probes cover native providers. Bare patterns with no known
            # match are also uncertain rather than confirmed dead.
            if any(entry.provider != ROUTER for entry in matches):
                continue
            if strip_pin(pattern).startswith(f"{ROUTER}/") or matches:
                dead.append(pattern)
        if (
            self.probes is None
            or not self.router.reachable
            or self.probes.tripped
            or any(row.candidate is Rung.YES and row.invocable is Rung.UNKNOWN for row in self.rows())
        ):
            dead, uncovered = [], []
        if self.router.reachable:
            deployed = set(self.router.deployed)
            catalog_router = self.catalog_ids(ROUTER)
            deployed_unknown = sorted(deployed - catalog_router)
            listed_undeployed = sorted(catalog_router - deployed)
        else:
            deployed_unknown = []
            listed_undeployed = []
        return Drift(
            deployed_unknown_to_pi=deployed_unknown,
            listed_but_undeployed=listed_undeployed,
            dead_patterns=dead,
            invocable_uncovered=uncovered,
        )


async def run_pipeline(cfg: Config, *, do_probe: bool, strict: bool) -> Pipeline:
    """Fetch every source, compute candidates, and (unless --no-probe) probe."""
    catalog = load_catalog()
    router = fetch_router(cfg)
    if strict and not router.reachable:
        raise RouterUnreachableError(f"router unreachable and --strict given: {router.error}")

    router_candidates = sorted(router.deployed) if router.reachable else []
    patterns = read_patterns(cfg.pi_settings)

    probes: ProbeBatch | None = None
    router_config = proposed_config = ""
    if do_probe and router.reachable:
        for mid in router_candidates:
            entry = router.entries.get(mid)
            if entry is None or entry.entry.get("id") != mid:
                raise ValueError(f"router definition missing for {mid}")
            if entry.entry.get("contextWindow", 0) <= 0 or entry.entry.get("maxTokens", 0) <= 0:
                raise ValueError(f"router definition has invalid token limits for {mid}")
        router_config = cfg.models_json.read_text()
        proposed_config = render_models_json(router_config, [router.entries[mid].entry for mid in router_candidates])
        provider = json.loads(proposed_config)["providers"][ROUTER]
        if (
            provider.get("baseUrl", "").rstrip("/") != cfg.router_base_url.rstrip("/")
            or provider.get("api") != "openai-completions"
            or provider.get("apiKey") != "$AI_MODEL_ROUTER_API_KEY"
        ):
            raise ValueError("router endpoint or authentication differs from discovery configuration")
        with tempfile.TemporaryDirectory(prefix="orchard-router-probe-") as agent_dir:
            Path(agent_dir, "models.json").write_text(json.dumps({"providers": {ROUTER: provider}}))
            probes = await probe_all(
                [(mid, ROUTER) for mid in router_candidates], replace(cfg, probe_agent_dir=agent_dir)
            )
    elif do_probe:
        probes = ProbeBatch(outcomes=[], tripped=False)

    return Pipeline(
        cfg=cfg,
        catalog=catalog,
        router=router,
        patterns=patterns,
        router_candidates=router_candidates,
        router_config=router_config,
        proposed_config=proposed_config,
        probes=probes,
    )
