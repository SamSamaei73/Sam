"""Capability Catalog: what Sam can do right now, computed from the running
configuration (never from a model's opinion of itself).

States: AVAILABLE, PARTIAL, NEEDS_CONFIGURATION, UNAVAILABLE. Each entry says
how to enable it; an UNAVAILABLE capability is an improvement candidate, not
a reason for a generic refusal.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum


class CapState(StrEnum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    NEEDS_CONFIGURATION = "needs_configuration"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Capability:
    key: str
    name: str
    area: str
    state: CapState
    detail: str
    keywords: tuple[str, ...] = ()


Probe = Callable[[], tuple[CapState, str]]


@dataclass(frozen=True)
class CapabilitySpec:
    key: str
    name: str
    area: str
    probe: Probe
    keywords: tuple[str, ...] = ()


class CapabilityCatalog:
    def __init__(self, specs: list[CapabilitySpec]) -> None:
        self._specs = specs

    def all(self) -> list[Capability]:
        out: list[Capability] = []
        for spec in self._specs:
            try:
                state, detail = spec.probe()
            except Exception:
                state, detail = CapState.UNAVAILABLE, "Status check failed."
            out.append(
                Capability(spec.key, spec.name, spec.area, state, detail, spec.keywords)
            )
        return out

    def get(self, key: str) -> Capability | None:
        return next((c for c in self.all() if c.key == key), None)

    def match(self, text: str) -> Capability | None:
        """The capability a request is about (keyword match)."""

        lowered = text.lower()
        best: tuple[int, Capability] | None = None
        for capability in self.all():
            hits = sum(
                1
                for k in capability.keywords
                if re.search(rf"\b{re.escape(k)}\b", lowered)
            )
            if hits and (best is None or hits > best[0]):
                best = (hits, capability)
        return best[1] if best else None


def fixed(state: CapState, detail: str) -> Probe:
    return lambda: (state, detail)


__all__ = ["CapState", "Capability", "CapabilityCatalog", "CapabilitySpec", "fixed"]
