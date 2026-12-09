"""
Menshen: Prometheus metrics for the token_exchange application.

The counters are incremented explicitly where the events happen (see the
`count_*` helpers), and only when the metrics are enabled
(`PROMETHEUS_METRICS_ENABLED`). Their labels are audience ids of registered
services, hence their number is bounded. A token issued for several audiences is
counted once per target service.
"""

import functools
from collections.abc import Callable
from typing import TYPE_CHECKING

from django.conf import settings
from prometheus_client import Counter

if TYPE_CHECKING:
    from .models import ExchangedToken

ISSUED_TOKENS = Counter(
    "menshen_exchanged_tokens_issued",
    "Number of issued exchanged tokens, by source and target services.",
    ("source", "target"),
)
REVOKED_TOKENS = Counter(
    "menshen_exchanged_tokens_revoked",
    "Number of revoked exchanged tokens, by source and target services.",
    ("source", "target"),
)
INTROSPECTIONS = Counter(
    "menshen_exchanged_tokens_introspections",
    "Number of exchanged token introspections, by source and target services, "
    "and whether the token was reported active.",
    ("source", "target", "active"),
)


def when_metrics_enabled[**P](count: Callable[P, None]) -> Callable[P, None]:
    """Make a counting helper do nothing unless PROMETHEUS_METRICS_ENABLED is set."""

    @functools.wraps(count)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> None:
        # Read on every call, so that the setting can be changed in the tests
        if settings.PROMETHEUS_METRICS_ENABLED:
            count(*args, **kwargs)

    return wrapper


def _count_per_target(counter: Counter, token: ExchangedToken) -> None:
    """Increment a counter once for every distinct audience of the token."""
    for target in set(token.audiences):
        counter.labels(source=token.source_audience_id, target=target).inc()


@when_metrics_enabled
def count_issued(token: ExchangedToken) -> None:
    """Count an issued exchanged token."""
    _count_per_target(ISSUED_TOKENS, token)


@when_metrics_enabled
def count_revoked(token: ExchangedToken) -> None:
    """Count a revoked exchanged token."""
    _count_per_target(REVOKED_TOKENS, token)


@when_metrics_enabled
def count_introspection(*, source: str, target: str, active: bool) -> None:
    """
    Count an introspection, by the target service, of a token from a source service.

    The source is empty when the token is unknown or its service was deleted.
    """
    INTROSPECTIONS.labels(source=source, target=target, active=str(active).lower()).inc()
