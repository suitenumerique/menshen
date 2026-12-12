"""Menshen: request service tests for the token_exchange application."""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.core.exceptions import SuspiciousOperation
from prometheus_client import REGISTRY
from pytest_django.asserts import assertNumQueries
from requests import ConnectionError as ConnectionError_
from requests import HTTPError
from rest_framework.exceptions import AuthenticationFailed
from structlog.testing import capture_logs

from token_exchange.enums import (
    AllowedActorTokenType,
    AllowedRequestedTokenType,
    AllowedSubjectTokenType,
    TokenExchangeResponseTokenType,
    TokenType,
)
from token_exchange.exceptions import (
    TokenExchangeConfigurationError,
    TokenExchangeInactiveUserError,
    TokenExchangeIntrospectionError,
    TokenExchangeInvalidActionError,
    TokenExchangeInvalidScopesError,
    TokenExchangeInvalidTargetError,
    TokenExchangeIssuingError,
    TokenExchangeResourceServerIntrospectionError,
)
from token_exchange.factories import (
    ActionScopeFactory,
    ActionScopeGrantFactory,
    ScopeGrantFactory,
    ServiceProviderFactory,
    TokenExchangeActionPermissionFactory,
    TokenExchangeRuleFactory,
)
from token_exchange.models import ExchangedToken
from token_exchange.schemas import MenshenJWTGrantClaim, TokenExchangeRequest
from token_exchange.services.request import RequestService
from token_exchange.services.token import TokenGenerator
from token_exchange.utils import hash_token


def test_request_service_validate_target_only_unknown_audiences(source_service):
    """Test the request service validate target method with only unknown audiences."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:foo",
    )
    with (
        capture_logs() as log_events,
        pytest.raises(
            TokenExchangeInvalidTargetError,
            match=r"Only unknown audience\(s\) requested",
        ),
    ):
        RequestService.exchange(source_service, request)
    assert [e for e in log_events if e["event"] != "token_exchange_requested"] == [
        {
            "event": "unknown_audiences_requested",
            "log_level": "error",
            "audiences": ["service:foo"],
        }
    ]


def test_request_service_validate_target_with_unknown_audience(source_service):
    """Test the request service validate target method with unknown audience."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target service:foo",
    )
    with (
        capture_logs() as log_events,
        pytest.raises(
            TokenExchangeInvalidTargetError,
            match=r"Unknown audience\(s\) requested.",
        ),
    ):
        RequestService.exchange(source_service, request)
    assert [e for e in log_events if e["event"] != "token_exchange_requested"] == [
        {
            "event": "unknown_audiences_requested",
            "log_level": "error",
            "audiences": ["service:foo"],
        }
    ]


def test_request_service_introspect_subject_token_request_failure(
    source_service, settings, monkeypatch
):
    """Test the request service introspect subject token method when the request fails."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
    )

    # HTTPError
    monkeypatch.setattr(
        f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection",
        Mock(side_effect=HTTPError("Connection fails")),
    )
    with (
        capture_logs() as log_events,
        pytest.raises(
            TokenExchangeResourceServerIntrospectionError,
            match="Failed to introspect subject token",
        ),
    ):
        RequestService.exchange(source_service, request)
    failures = [e for e in log_events if e["event"] == "subject_token_introspection_failed"]
    assert len(failures) == 1
    assert failures[0]["log_level"] == "error"
    assert failures[0]["reason"] == "resource_server_unreachable"
    assert isinstance(failures[0]["exc_info"], HTTPError)

    # ConnectionError
    monkeypatch.setattr(
        f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection",
        Mock(side_effect=ConnectionError_("Connection fails")),
    )
    with pytest.raises(
        TokenExchangeResourceServerIntrospectionError, match="Failed to introspect subject token"
    ):
        RequestService.exchange(source_service, request)


def test_request_service_introspect_subject_token_inactive_user(
    source_service, settings, monkeypatch
):
    """Test the request service introspect subject token method when the user is inactive."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
    )

    # The OIDC backend raises AuthenticationFailed when the introspected user is inactive
    monkeypatch.setattr(
        f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection",
        Mock(side_effect=AuthenticationFailed("Introspected user is not active")),
    )
    with (
        capture_logs() as log_events,
        pytest.raises(TokenExchangeInactiveUserError, match="Introspected user is not active"),
    ):
        RequestService.exchange(source_service, request)

    assert [e for e in log_events if e["event"] != "token_exchange_requested"] == [
        {
            "event": "subject_token_introspection_failed",
            "log_level": "info",
            "reason": "user_is_inactive",
        }
    ]


def test_request_service_introspect_subject_token_suspicious_operation(
    source_service, settings, monkeypatch
):
    """Test the request service introspect subject token method when suspicious operation raises."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
    )

    # The OIDC backend raises SuspiciousOperation when the introspection response
    # cannot be processed (invalid JSON, claim validation failure, ...)
    monkeypatch.setattr(
        f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection",
        Mock(side_effect=SuspiciousOperation("Failed to validate token's claims")),
    )
    with (
        capture_logs() as log_events,
        pytest.raises(
            TokenExchangeResourceServerIntrospectionError,
            match="Failed to introspect subject token",
        ),
    ):
        RequestService.exchange(source_service, request)

    assert [e for e in log_events if e["event"] != "token_exchange_requested"] == [
        {
            "event": "subject_token_introspection_failed",
            "log_level": "warning",
            "reason": "suspicious_response",
        }
    ]


def test_request_service_introspect_subject_token_suspicious_introspection_response_audience(
    source_service, monkeypatch, settings
):
    """
    Test the request service introspect subject token method when suspicious audience raises.

    Invalid introspection response audience_id case.

    """
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
    )

    # Monkeypatch OIDC backend token introspection
    def mock_user_info(self, _):
        self.token_origin_audience = "service:source"
        return {"active": True, "client_id": "service:suspicious"}

    monkeypatch.setattr(
        f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection", mock_user_info
    )
    with capture_logs() as log_events, pytest.raises(SuspiciousOperation):
        RequestService.exchange(source_service, request)

    assert [e for e in log_events if e["event"] != "token_exchange_requested"] == [
        {
            "event": "subject_token_audience_mismatch",
            "log_level": "error",
            "token_audience": "service:suspicious",
            "audience": "service:source",
        }
    ]


def test_request_service_introspect_subject_token_missing_identity(
    source_service, monkeypatch, settings
):
    """Test the request service introspect subject token method when not identity is returned."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
    )

    # Monkeypatch OIDC backend token introspection
    def mock_user_info(self, _):
        self.token_origin_audience = "service:source"
        return {"active": True, "client_id": "service:source"}

    monkeypatch.setattr(
        f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection", mock_user_info
    )
    with (
        capture_logs() as log_events,
        pytest.raises(
            TokenExchangeIntrospectionError,
            match=r"Subject token introspection failed to provide an identity \(sub\)",
        ),
    ):
        RequestService.exchange(source_service, request)

    assert [e for e in log_events if e["event"] != "token_exchange_requested"] == [
        {"event": "introspection_missing_sub", "log_level": "warning"}
    ]


def test_request_service_validate_pure_scopes_from_request(source_service):
    """
    Test the request service validate pure scopes method with scopes from the request.

    Add expected scopes in the request; expected scopes are those granted by linked services rules.

    """
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:read target:write",
    )
    response, _ = RequestService.exchange(source_service, request)

    # Scopes from request scope are granted
    assert response.scope == "target:read target:write"
    assert set(response.grants) == {
        MenshenJWTGrantClaim(audience_id="service:target", scope=scope, throttle=None)
        for scope in response.scope.split(" ")
    }


def test_request_service_validate_pure_scopes_from_request_with_extra_scopes(source_service):
    """Test the request service validate pure scopes method with extra scopes from the request."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:read target:write extra",
    )
    with pytest.raises(
        TokenExchangeInvalidScopesError, match="You cannot request more scope than rules allow"
    ):
        RequestService.exchange(source_service, request)


def test_request_service_validate_scope_action_from_request_with_granted_required_source_scope(
    source_service, target_service, source_target_rule, monkeypatch, settings
):
    """
    Test the request service validate scope action method with scopes from the request.

    In this case, one extra TokenExhangeActionPermission has an additional required source scope
    and the user has this scope.

    """
    # Add extra TokenExchangeActionPermissionFactory with required_source_scope
    extra_action = ActionScopeFactory(name="action:update-target")
    ActionScopeGrantFactory(
        action=extra_action, target_service=target_service, granted_scope="target:update"
    )
    TokenExchangeActionPermissionFactory(
        rule=source_target_rule,
        action=extra_action,
        required_source_scope="target:update",
    )

    # Monkeypatch OIDC backend token introspection
    def mock_user_info(self, _):
        self.token_origin_audience = "service:source"
        return {
            "active": True,
            "client_id": "service:source",
            "email": "jane.doe@example.org",
            "scope": "openid target:read target:write target:update",
            "jti": "beb588cf-6ba4-4158-942e-09d221e95968",
            "sub": "ab99a1fc-bfb8-407e-bc3b-a572ea22e0cb",
        }

    monkeypatch.setattr(
        f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection", mock_user_info
    )

    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="action:update-target",
    )
    with assertNumQueries(4):
        response, _ = RequestService.exchange(source_service, request)

    # Scopes from request action are granted
    assert response.scope == "target:update"
    assert response.grants == [
        MenshenJWTGrantClaim(audience_id="service:target", scope="target:update", throttle=None)
    ]


def test_request_service_validate_scope_action_from_request_when_action_has_no_permission(
    source_service, target_service
):
    """
    Test the request service validate scope action method with scopes from the request.

    In this case, an extra TokenExchangeActionPermission is required but not defined,
    thus the action cannot be granted.

    """
    # Add extra TokenExchangeActionPermissionFactory with required_source_scope
    extra_action = ActionScopeFactory(name="action:update-target")
    ActionScopeGrantFactory(
        action=extra_action, target_service=target_service, granted_scope="target:update"
    )

    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="action:update-target",
    )
    with (
        capture_logs() as log_events,
        pytest.raises(
            TokenExchangeInvalidScopesError,
            match="You cannot request more scope than rules allow.",
        ),
    ):
        RequestService.exchange(source_service, request)

    # Scopes from request action are not granted
    assert [e for e in log_events if e["event"] != "token_exchange_requested"] == [
        {
            "event": "unsatisfied_requested_accesses",
            "log_level": "warning",
            "requested_accesses": ["service:target:action:update-target"],
            "allowed_accesses": ["service:target:action:write-to-target"],
        }
    ]


def test_request_service_validate_scope_action_from_request_when_action_cannot_be_granted(
    source_service, target_service, source_target_rule
):
    """
    Test the request service validate scope action method with scopes from the request.

    In this case, one TokenExhangeActionPermission has a required source scope
    and the user has not this scope, thus the action cannot be granted.

    """
    # Add extra TokenExchangeActionPermissionFactory with required_source_scope
    extra_action = ActionScopeFactory(name="action:update-target")
    ActionScopeGrantFactory(
        action=extra_action, target_service=target_service, granted_scope="target:update"
    )
    TokenExchangeActionPermissionFactory(
        rule=source_target_rule,
        action=extra_action,
        required_source_scope="target:update",
    )

    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="action:update-target",
    )
    with (
        capture_logs() as log_events,
        pytest.raises(
            TokenExchangeInvalidActionError,
            match="All required source scopes are not satisfied for this action.",
        ),
    ):
        RequestService.exchange(source_service, request)

    # Scopes from request action are not granted
    assert [e for e in log_events if e["event"] != "token_exchange_requested"] == [
        {
            "event": "missing_required_source_scopes",
            "log_level": "error",
            "missing_scopes": ["target:update"],
        }
    ]


@pytest.mark.parametrize("token_type", [TokenType.ACCESS_TOKEN, TokenType.JWT])
def test_request_service_generate_exchange_token_with_type(token_type, source_service):
    """Test the request service generate exchange token method with a given token type."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=token_type,
    )
    response, _ = RequestService.exchange(source_service, request)
    assert isinstance(response.access_token, str)
    assert len(response.access_token) >= 32


def test_request_service_generate_exchange_token_jwt_no_sub_claim(
    source_service, settings, monkeypatch
):
    """Test the request service generate exchange token method with missing sub claim."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=AllowedRequestedTokenType.JWT,
    )

    # Monkeypatch OIDC backend token introspection
    def mock_user_info(self, _):
        self.token_origin_audience = "service:source"
        return {
            "active": True,
            "client_id": "service:source",
            "email": "jane.doe@example.org",
            "scope": "openid target:read target:write target:update",
            "jti": "beb588cf-6ba4-4158-942e-09d221e95968",
        }

    monkeypatch.setattr(
        f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection", mock_user_info
    )
    with pytest.raises(
        TokenExchangeIntrospectionError,
        match=r"Subject token introspection failed to provide an identity \(sub\)",
    ):
        RequestService.exchange(source_service, request)


def test_request_service_generate_exchange_token_jwt_configuration(source_service, monkeypatch):
    """Test the request service generate exchange token method with missing kid."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=AllowedSubjectTokenType.JWT,
    )
    monkeypatch.setattr(RequestService, "kid", None)
    with (
        capture_logs() as log_events,
        pytest.raises(TokenExchangeConfigurationError, match="JWT signing key is not configured."),
    ):
        RequestService.exchange(source_service, request)
    assert [e for e in log_events if e["event"] == "jwt_signing_key_not_configured"] == [
        {
            "event": "jwt_signing_key_not_configured",
            "log_level": "error",
            "token_type": AllowedSubjectTokenType.JWT,
        }
    ]


@pytest.mark.parametrize("kid", [None, "current-kid"])
def test_request_service_save_opaque_token_with_and_without_kid(source_service, monkeypatch, kid):
    """Test that an opaque access token is saved without a key id, configured or not."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=AllowedRequestedTokenType.ACCESS_TOKEN,
    )
    monkeypatch.setattr(RequestService, "kid", kid)
    response, exchanged_token = RequestService.exchange(source_service, request, persist=True)
    assert response.issued_token_type == AllowedRequestedTokenType.ACCESS_TOKEN
    assert exchanged_token
    exchanged_token.refresh_from_db()
    assert exchanged_token.jwt_kid == ""


def test_request_service_generate_exchange_token_unsupported_type(source_service):
    """Test the request service generate exchange token method with an unsupported token type."""
    request = TokenExchangeRequest.model_construct(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=TokenType.REFRESH_TOKEN,
    )
    with (
        capture_logs() as log_events,
        pytest.raises(
            TokenExchangeConfigurationError,
            match="Configured request token type is not supported.",
        ),
    ):
        RequestService.exchange(source_service, request)
    assert [e for e in log_events if e["event"] == "unsupported_requested_token_type"] == [
        {
            "event": "unsupported_requested_token_type",
            "log_level": "error",
            "token_type": TokenType.REFRESH_TOKEN,
        }
    ]


def test_request_service_generate_exchange_token_jwt_invalid_token(source_service, monkeypatch):
    """Test the request service generate exchange token method generates an invalid JWT."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=AllowedSubjectTokenType.JWT,
    )
    monkeypatch.setattr(TokenGenerator, "generate_jwt", Mock(side_effect=ValueError()))
    with (
        capture_logs() as log_events,
        pytest.raises(TokenExchangeIssuingError, match="An error occurred while issuing JWT."),
    ):
        RequestService.exchange(source_service, request)
    failures = [e for e in log_events if e["event"] == "jwt_issuing_failed"]
    assert len(failures) == 1
    assert failures[0]["log_level"] == "error"
    assert failures[0]["kid"] == RequestService.kid
    assert isinstance(failures[0]["exc_info"], ValueError)


@pytest.mark.parametrize(
    "token_type", [AllowedRequestedTokenType.ACCESS_TOKEN, AllowedRequestedTokenType.JWT]
)
def test_request_service_generate_exchange_response(settings, source_service, token_type):
    """Test the request service generate exchange response."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=token_type,
    )
    # No persisted token exists
    assert ExchangedToken.objects.count() == 0
    with capture_logs() as log_events:
        response, _ = RequestService.exchange(source_service, request)
    assert [e for e in log_events if e["event"] == "token_exchange_requested"] == [
        {
            "event": "token_exchange_requested",
            "log_level": "debug",
            "audiences": ["service:target"],
            "scopes": ["target:write"],
            "action": None,
            "requested_token_type": token_type,
            "has_actor_token": False,
        }
    ]
    # Only persisted exchanges are logged
    assert not [e for e in log_events if e["event"] == "token_exchanged"]
    # Exchanged token should not have been persisted
    assert ExchangedToken.objects.count() == 0
    assert isinstance(response.access_token, str)
    assert len(response.access_token) > 32
    assert response.issued_token_type == token_type
    assert response.token_type == TokenExchangeResponseTokenType.BEARER
    assert response.expires_in == settings.TOKEN_EXCHANGE_DEFAULT_EXPIRES_IN
    assert response.scope == "target:write"
    assert response.refresh_token is None
    assert len(response.grants) == 1
    assert response.grants[0].scope == "target:write"


def test_request_service_generate_exchange_jwt_token_includes_client_id(source_service):
    """The exchanged JWT should include a client_id claim identifying the source service."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=AllowedRequestedTokenType.JWT,
    )
    response, _ = RequestService.exchange(source_service, request)

    decoded = TokenGenerator.verify_jwt(response.access_token)
    assert decoded.claims["client_id"] == source_service.audience_id


@pytest.mark.parametrize(
    "token_type", [AllowedRequestedTokenType.ACCESS_TOKEN, AllowedRequestedTokenType.JWT]
)
@pytest.mark.parametrize(
    "subject_token_type", [AllowedSubjectTokenType.ACCESS_TOKEN, AllowedSubjectTokenType.JWT]
)
def test_request_service_generate_exchange_response_with_persist(
    monkeypatch, settings, source_service, token_type, subject_token_type
):
    """Test the request service generate exchange response."""
    jti = uuid4()

    # Monkeypatch token introspection in JWT subject token type case to add the
    # jti field in the introspection response
    if subject_token_type == AllowedSubjectTokenType.JWT:

        def mock_user_info(self, _):
            self.token_origin_audience = "service:source"
            return {
                "active": True,
                "client_id": "service:source",
                "email": "jane.doe@example.org",
                "scope": "openid target:read target:write",
                "jti": jti,
                "sub": uuid4(),
            }

        monkeypatch.setattr(
            f"{settings.OIDC_RS_BACKEND_CLASS}.get_user_info_with_introspection", mock_user_info
        )

    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=subject_token_type,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=token_type,
    )

    # No persisted token exists
    assert ExchangedToken.objects.count() == 0
    with capture_logs() as log_events:
        response, exchanged_token = RequestService.exchange(source_service, request, persist=True)
    assert ExchangedToken.objects.count() == 1
    assert exchanged_token
    exchanged_events = [e for e in log_events if e["event"] == "token_exchanged"]
    assert len(exchanged_events) == 1
    assert exchanged_events[0]["exchanged_token_id"] == str(exchanged_token.pk)
    # Raw tokens are never logged
    assert response.access_token not in str(log_events)
    assert exchanged_token.token != response.access_token
    assert exchanged_token.token == hash_token(response.access_token)
    assert exchanged_token.source_service.audience_id == source_service.audience_id  # ty: ignore
    assert exchanged_token.subject_token_jti == (
        str(jti) if subject_token_type == AllowedSubjectTokenType.JWT else ""
    )


def test_request_service_save_with_actor_token(source_service):
    """Test the request service save method stores an HMAC hash of the actor token."""
    raw_actor_token = "actor-token-value"
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=AllowedRequestedTokenType.ACCESS_TOKEN,
        actor_token=raw_actor_token,
        actor_token_type=AllowedActorTokenType.ACCESS_TOKEN,
    )
    response, exchanged_token = RequestService.exchange(source_service, request, persist=True)
    assert exchanged_token
    assert exchanged_token.actor_token == hash_token(raw_actor_token)
    assert exchanged_token.actor_token != raw_actor_token


@pytest.mark.parametrize("empty_actor_token", ["", None])
def test_request_service_save_without_actor_token(source_service, empty_actor_token):
    """Test the request service save method stores None when no actor token is presented."""
    request = TokenExchangeRequest.model_construct(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target",
        scope="target:write",
        requested_token_type=AllowedRequestedTokenType.ACCESS_TOKEN,
        # Bypass schema validation to simulate an empty actor token
        actor_token=empty_actor_token,
        actor_token_type=None,
    )
    response, exchanged_token = RequestService.exchange(source_service, request, persist=True)
    assert exchanged_token
    assert exchanged_token.actor_token is None


def _issued_tokens(target: str) -> float:
    """Return the number of tokens issued by the source service counted for a target."""
    return (
        REGISTRY.get_sample_value(
            "menshen_exchanged_tokens_issued_total",
            {"source": "service:source", "target": target},
        )
        or 0
    )


@pytest.mark.parametrize(
    ("multi_audiences", "audience", "persist", "expected"),
    [
        (True, "service:target", True, (1, 0)),
        (True, "service:target", False, (0, 0)),
        (True, "service:target service:other", True, (1, 1)),
        (False, "service:target service:other", True, (1, 0)),
    ],
)
@pytest.mark.usefixtures("metrics_enabled")
def test_request_service_exchange_metrics(  # noqa: PLR0913
    settings, source_service, *, multi_audiences, audience, persist, expected
):
    """Test the issued tokens are counted once per audience of the saved token."""
    settings.TOKEN_EXCHANGE_MULTI_AUDIENCES_ALLOWED = multi_audiences
    rule = TokenExchangeRuleFactory.create(
        source_service=source_service,
        target_service=ServiceProviderFactory.create(audience_id="service:other"),
    )
    ScopeGrantFactory.create(rule=rule, source_scope="target:read", granted_scope="target:read")
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience=audience,
        scope="target:read",
    )
    before = (_issued_tokens("service:target"), _issued_tokens("service:other"))

    RequestService.exchange(source_service, request, persist=persist)

    assert _issued_tokens("service:target") - before[0] == expected[0]
    assert _issued_tokens("service:other") - before[1] == expected[1]


@pytest.mark.usefixtures("metrics_enabled")
def test_request_service_exchange_metrics_refused(source_service):
    """Test a refused exchange is not counted, whatever the requested audiences."""
    request = TokenExchangeRequest(
        subject_token="foo",
        subject_token_type=AllowedSubjectTokenType.ACCESS_TOKEN,
        grant_type="urn:ietf:params:oauth:grant-type:token-exchange",
        audience="service:target service:unknown",
    )
    before = _issued_tokens("service:target")

    with pytest.raises(TokenExchangeInvalidTargetError):
        RequestService.exchange(source_service, request, persist=True)

    assert _issued_tokens("service:target") == before
    assert _issued_tokens("service:unknown") == 0
