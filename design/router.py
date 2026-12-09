"""Offline policy prototype: selects one executor, never runs an agent or a model."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    name: str
    models: frozenset[tuple[str, str]]  # (provider, exact model ID)
    capabilities: frozenset[str]       # verified only; unknown is not included
    actions: frozenset[str]            # maximum allowed by executor + project policy
    ready: bool
    remote: bool
    efforts: frozenset[tuple[str, str, str]] = frozenset()  # verified native values


@dataclass(frozen=True)
class Request:
    provider: str
    model: str
    capabilities: frozenset[str]
    actions: frozenset[str]
    allow_remote: bool = False
    executor: str | None = None
    effort: str | None = None


def select(request: Request, candidates: list[Candidate], preference: list[str]) -> tuple[str | None, dict[str, str]]:
    """Respect exact model, verified capability and boundaries before configured preferences.

    Preferences are policy inputs, not benchmark scores. Missing evidence never becomes a win.
    A requested executor never falls back to a different executor.
    """
    rejected: dict[str, str] = {}
    eligible: list[Candidate] = []
    for c in candidates:
        if request.executor and c.name != request.executor:
            rejected[c.name] = "not_requested_executor"
        elif not c.ready:
            rejected[c.name] = "not_ready"
        elif c.remote and not request.allow_remote:
            rejected[c.name] = "remote_not_allowed"
        elif (request.provider, request.model) not in c.models:
            rejected[c.name] = "model_unavailable"
        elif request.effort is not None and (request.provider, request.model, request.effort) not in c.efforts:
            rejected[c.name] = "effort_unverified_or_unsupported"
        elif not request.capabilities <= c.capabilities:
            rejected[c.name] = "capability_unverified_or_missing"
        elif not request.actions <= c.actions:
            rejected[c.name] = "action_not_permitted"
        else:
            eligible.append(c)
    if not eligible:
        return None, rejected
    ranks = {name: index for index, name in enumerate(preference)}
    chosen = min(eligible, key=lambda c: (ranks.get(c.name, len(ranks)), c.name))
    return chosen.name, rejected
