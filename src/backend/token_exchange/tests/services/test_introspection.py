"""Menshen: introspection service tests for the token_exchange application."""

from datetime import UTC, datetime

import pytest
from django.utils import timezone
from prometheus_client import REGISTRY
from structlog.testing import capture_logs

from token_exchange.factories import (
    ExchangedTokenFactory,
    JWTExchangedTokenFactory,
    ServiceProviderFactory,
)
from token_exchange.services.introspection import IntrospectionService
from token_exchange.services.token import TokenGenerator


def test_instrospection_service_revoke_with_an_unknown_token(target_service):
    """Test the instrospection service response generation with a token that does not exist."""
    with capture_logs() as log_events:
        IntrospectionService.introspect("foo", target_service)
    assert log_events == [
        {
            "event": "token_introspection_failed",
            "log_level": "warning",
            "reason": "token_not_found",
        },
    ]


def test_introspection_service_introspect_with_valid_jwt(target_service, settings):
    """Test the introspection service response generation with a valid JWT."""
    now = int(datetime.now(tz=UTC).timestamp())
    raw_jwt = TokenGenerator.generate_jwt(
        sub="ef7d37b4-080c-4df7-b0f8-3560dc7138aa",
        email="jane.doe@example.org",
        audiences=["service:target"],
        scope="openid target:read target:write",
        expires_in=3600,
        kid=settings.TOKEN_EXCHANGE_JWT_CURRENT_KID,
        grants=[],
    )
    exchanged_token = JWTExchangedTokenFactory.create(raw_token=raw_jwt)

    with capture_logs() as log_events:
        response = IntrospectionService.introspect(raw_jwt, target_service)
    assert response.active
    assert response.scope == "openid email profile"
    assert response.sub == "ef7d37b4-080c-4df7-b0f8-3560dc7138aa"
    assert response.email == "jane.doe@example.org"
    assert response.username == "jane.doe@example.org"
    assert response.token_type == "urn:ietf:params:oauth:token-type:jwt"
    assert response.exp
    assert response.exp > now
    assert response.iat
    # iat should be ~ now
    assert response.iat >= now - 2
    assert response.iat <= now + 2
    assert response.aud == "service:target"
    assert response.jti == exchanged_token.subject_token_jti
    assert response.client_id == exchanged_token.source_service.audience_id
    assert log_events == [
        {
            "event": "token_introspected",
            "log_level": "info",
            "exchanged_token_id": str(exchanged_token.pk),
            "token_jti": exchanged_token.subject_token_jti,
            "type": exchanged_token.token_type,
            "kid": exchanged_token.jwt_kid or "N/A",
        }
    ]


def _introspections(source: str) -> tuple[float, float]:
    """Return the number of active and inactive introspections counted for the target service."""
    active, inactive = (
        REGISTRY.get_sample_value(
            "menshen_exchanged_tokens_introspections_total",
            {"source": source, "target": "service:target", "active": value},
        )
        or 0
        for value in ("true", "false")
    )
    return active, inactive


@pytest.mark.parametrize(
    ("token_kwargs", "expected"),
    [
        ({}, (1, 0)),
        # Several audiences: only the service introspecting the token is counted
        ({"audiences": ["service:other", "service:target"]}, (1, 0)),
        ({"audiences": ["service:other"]}, (0, 1)),
        ({"revoked_at": timezone.now()}, (0, 1)),
        ({"source_service": None}, (0, 1)),
    ],
)
@pytest.mark.usefixtures("metrics_enabled")
def test_introspection_service_introspect_metrics(target_service, token_kwargs, expected):
    """Test an introspection is counted for the calling service, whether it succeeds or not."""
    kwargs = {
        "raw_token": "foo",
        "audiences": ["service:target"],
        "source_service": ServiceProviderFactory.create(audience_id="service:introspected"),
        **token_kwargs,
    }
    ExchangedTokenFactory.create(**kwargs)
    source = "service:introspected" if kwargs["source_service"] else ""
    before = _introspections(source)

    IntrospectionService.introspect("foo", target_service)

    after = _introspections(source)
    assert (after[0] - before[0], after[1] - before[1]) == expected


@pytest.mark.usefixtures("metrics_enabled")
def test_introspection_service_introspect_metrics_unknown_token(target_service):
    """Test the introspection of an unknown token is counted without a source."""
    before = _introspections("")

    IntrospectionService.introspect("unknown", target_service)

    assert _introspections("") == (before[0], before[1] + 1)
