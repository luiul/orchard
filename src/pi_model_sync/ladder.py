"""Shared router report types. Discovery and successful probes are separate facts."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field

ROUTER = "ai-model-router"
PROVIDERS = (ROUTER,)


class Rung(enum.Enum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class CatalogEntry:
    """One parsed row of `pi --list-models`."""

    provider: str
    id: str
    context: str
    max_out: str
    thinking: str
    images: str


@dataclass
class ModelRow:
    """One report row: a model and its rung flags."""

    provider: str
    id: str
    catalog: Rung = Rung.UNKNOWN
    entitled_deployed: Rung = Rung.UNKNOWN  # router deployment
    candidate: Rung = Rung.UNKNOWN
    invocable: Rung = Rung.UNKNOWN
    enabled: Rung = Rung.UNKNOWN
    note: str = ""


@dataclass
class Drift:
    """The four drift findings reported below the table."""

    deployed_unknown_to_pi: list[str] = field(default_factory=list)
    listed_but_undeployed: list[str] = field(default_factory=list)
    dead_patterns: list[str] = field(default_factory=list)
    invocable_uncovered: list[str] = field(default_factory=list)
