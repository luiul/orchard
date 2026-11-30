"""Bounded router probes and circuit breaker for the legacy command.

The legacy text classifier is retained. Prefer Orchard's Go command for
structured response validation.
"""

from __future__ import annotations

import asyncio
import enum
import os
import re
from dataclasses import dataclass

from pi_model_sync.paths import Config

ERROR_RE = re.compile(r"error|exception|denied|not found|invalid|warning", re.IGNORECASE)
REASON_RE = re.compile(r"error|exception|denied|not found|invalid", re.IGNORECASE)
SYSTEMIC_RE = re.compile(
    r"sso|expired.?token|credential|throttl|econnrefused|enotfound|etimedout|socket hang up|could not connect|unable to locate",
    re.IGNORECASE,
)


class ProbeStatus(enum.Enum):
    OK = "OK"
    FAIL = "FAIL"
    SKIP = "SKIP"  # circuit breaker tripped before this probe ran


@dataclass(frozen=True)
class ProbeOutcome:
    id: str
    provider: str
    status: ProbeStatus
    systemic: bool = False
    reason: str = ""


def classify_output(exit_code: int, output: str, *, timed_out: bool, timeout: int) -> tuple[ProbeStatus, bool, str]:
    """Classify one probe by output text. Returns (status, systemic, reason)."""
    if timed_out:
        return ProbeStatus.FAIL, True, f"(timed out after {timeout}s)"
    if exit_code == 0 and not ERROR_RE.search(output):
        return ProbeStatus.OK, False, ""
    match = next((line for line in output.splitlines() if REASON_RE.search(line)), "")
    reason = f"({match.strip()[:120]})" if match else f"(exit {exit_code}, no error line matched)"
    return ProbeStatus.FAIL, bool(SYSTEMIC_RE.search(output)), reason


class CircuitBreaker:
    """Counts consecutive systemic failures. Single-threaded asyncio, so no locks."""

    def __init__(self, threshold: int) -> None:
        self.threshold = threshold
        self.streak = 0
        self.tripped = False

    def record(self, outcome: ProbeOutcome) -> None:
        if outcome.status is ProbeStatus.OK:
            self.streak = 0
        elif outcome.status is ProbeStatus.FAIL and outcome.systemic:
            self.streak += 1
            if self.streak >= self.threshold:
                self.tripped = True
        # Per-model FAILs are neutral: they neither advance nor reset the streak.


async def probe_one(model_id: str, provider: str, cfg: Config) -> ProbeOutcome:
    """Probe one model through pi, with a kill-on-timeout deadline."""
    env = {**os.environ, "PI_CODING_AGENT_DIR": cfg.probe_agent_dir, "PI_OFFLINE": "1"}
    proc = await asyncio.create_subprocess_exec(
        "pi",
        "-p",
        "hi",
        "--provider",
        provider,
        "--model",
        model_id,
        "--no-session",
        "--no-extensions",
        "--no-context-files",
        "--no-skills",
        "--no-prompt-templates",
        "--no-tools",
        "--no-approve",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
    )
    timed_out = False
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), timeout=cfg.probe_timeout)
        exit_code = proc.returncode or 0
    except TimeoutError:
        timed_out = True
        proc.kill()
        await proc.wait()
        output, exit_code = b"", 1
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise
    status, systemic, reason = classify_output(
        exit_code, output.decode(errors="replace"), timed_out=timed_out, timeout=cfg.probe_timeout
    )
    return ProbeOutcome(id=model_id, provider=provider, status=status, systemic=systemic, reason=reason)


@dataclass
class ProbeBatch:
    outcomes: list[ProbeOutcome]
    tripped: bool


async def probe_all(
    candidates: list[tuple[str, str]],  # (id, provider)
    cfg: Config,
) -> ProbeBatch:
    """Probe every candidate, `PROBE_CONCURRENCY` at a time, with the breaker."""
    semaphore = asyncio.Semaphore(cfg.probe_concurrency)
    breaker = CircuitBreaker(cfg.probe_fail_circuit)

    async def run(model_id: str, provider: str) -> ProbeOutcome:
        async with semaphore:
            if breaker.tripped:
                return ProbeOutcome(
                    id=model_id,
                    provider=provider,
                    status=ProbeStatus.SKIP,
                    reason="(circuit breaker tripped -- see earlier error)",
                )
            outcome = await probe_one(model_id, provider, cfg)
            breaker.record(outcome)
            return outcome

    outcomes = await asyncio.gather(*(run(mid, prov) for mid, prov in candidates))
    return ProbeBatch(outcomes=list(outcomes), tripped=breaker.tripped)
