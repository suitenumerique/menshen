"""Tests for the Prometheus metrics of the token_exchange application."""

import inspect

import pytest
from prometheus_client import REGISTRY

from token_exchange.factories import ExchangedTokenFactory
from token_exchange.metrics import (
    count_introspection,
    count_issued,
    count_revoked,
    when_metrics_enabled,
)
from token_exchange.tests.utils import introspections, issued_tokens, revoked_tokens


def _samples() -> dict[str, float]:
    """Return the value of every sample of the menshen counters."""
    return {
        f"{sample.name}{sorted(sample.labels.items())}": sample.value
        for metric in REGISTRY.collect()
        if metric.name.startswith("menshen_")
        for sample in metric.samples
        if sample.name.endswith("_total")
    }


@pytest.mark.django_db
def test_metrics_disabled_count_nothing(settings):
    """Nothing is counted when the metrics are disabled."""
    settings.PROMETHEUS_METRICS_ENABLED = False
    token = ExchangedTokenFactory.create(audiences=["service:disabled"])
    before = _samples()

    count_issued(token)
    count_revoked(token)
    count_introspection(source=token.source_audience_id, target="service:disabled", active=True)
    token.revoke()

    assert _samples() == before


@pytest.mark.django_db
@pytest.mark.usefixtures("metrics_enabled")
def test_metrics_enabled_count():
    """The counting helpers count when the metrics are enabled."""
    token = ExchangedTokenFactory.create(audiences=["service:enabled"])
    source = token.source_audience_id
    before = (
        issued_tokens(source, "service:enabled"),
        revoked_tokens(source, "service:enabled"),
        introspections(source, "service:enabled", active=True),
    )

    count_issued(token)
    count_revoked(token)
    count_introspection(source=source, target="service:enabled", active=True)

    assert (
        issued_tokens(source, "service:enabled"),
        revoked_tokens(source, "service:enabled"),
        introspections(source, "service:enabled", active=True),
    ) == (before[0] + 1, before[1] + 1, before[2] + 1)


def test_when_metrics_enabled_keeps_the_wrapped_function_metadata():
    """The decorated helpers keep the wrapped function and its docstring."""

    def count_something():
        """Count something."""

    decorated = when_metrics_enabled(count_something)

    assert inspect.unwrap(decorated) is count_something
    assert inspect.getdoc(decorated) == "Count something."
