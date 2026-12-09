"""Menshen: helpers for the token_exchange tests."""

from prometheus_client import REGISTRY


def _sample_value(name: str, **labels: str) -> float:
    """Return the value of a counter sample, 0 when it was never incremented."""
    return REGISTRY.get_sample_value(name, labels) or 0


def issued_tokens(source: str, target: str) -> float:
    """Return the number of issued tokens counted for a source and a target."""
    return _sample_value("menshen_exchanged_tokens_issued_total", source=source, target=target)


def revoked_tokens(source: str, target: str) -> float:
    """Return the number of revoked tokens counted for a source and a target."""
    return _sample_value("menshen_exchanged_tokens_revoked_total", source=source, target=target)


def introspections(source: str, target: str, *, active: bool) -> float:
    """Return the number of introspections counted for a source and a target."""
    return _sample_value(
        "menshen_exchanged_tokens_introspections_total",
        source=source,
        target=target,
        active=str(active).lower(),
    )
