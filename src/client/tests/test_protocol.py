"""Tests for the transport-agnostic TokenExchangeProtocol."""

import json
import logging
from dataclasses import asdict

import pytest

from menshen_client import PreparedRequest, TokenExchangeProtocol
from menshen_client.enums import TokenType
from menshen_client.exceptions import (
    APIError,
    InvalidTokenError,
    ResponseParsingError,
)
from menshen_client.schemas import (
    Configuration,
    IntrospectionRequest,
    IntrospectionResponse,
    MenshenJWTGrantClaim,
    MenshenJWTGrantClaimThrottling,
    RevocationRequest,
    TokenExchangeRequest,
)

TOKEN = "MZGYrOI1nQNTwCriw0iJaGk-iF7Fdk2pdJB8LMYuCF0"  # noqa: S105
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJl"

EXCHANGE_URL = "https://menshen.example.org/auth/token/exchange/"
INTROSPECTION_URL = "https://menshen.example.org/auth/token/introspect/"
REVOCATION_URL = "https://menshen.example.org/auth/token/revoke/"


@pytest.fixture
def protocol(config):
    """Get configured Menshen protocol."""
    return TokenExchangeProtocol(config)


# Requests


def test_protocol_prepare_exchange(protocol):
    """Unset fields are dropped and enums are sent as plain strings."""
    prepared = protocol.prepare_exchange(
        TokenExchangeRequest(
            subject_token="foo",
            subject_token_type=TokenType.ACCESS_TOKEN,
            audience="drive",
        )
    )
    assert isinstance(prepared, PreparedRequest)
    assert prepared.method == "POST"
    assert prepared.url == EXCHANGE_URL
    assert prepared.data == {
        "subject_token": "foo",
        "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "audience": "drive",
    }
    assert all(type(value) is str for value in prepared.data.values())
    assert prepared.auth == ("foo", "bar")
    assert prepared.headers == {}
    assert prepared.timeout == 3.0


@pytest.mark.parametrize(
    ("method", "request_klass", "url"),
    [
        ("prepare_introspection", IntrospectionRequest, INTROSPECTION_URL),
        ("prepare_revocation", RevocationRequest, REVOCATION_URL),
    ],
)
def test_protocol_prepare_token_request(protocol, method, request_klass, url):
    """Introspection and revocation requests are prepared for their endpoint."""
    prepared = getattr(protocol, method)(
        request_klass(token=TOKEN, token_type_hint=TokenType.ACCESS_TOKEN)
    )
    assert prepared.method == "POST"
    assert prepared.url == url
    assert prepared.data == {
        "token": TOKEN,
        "token_type_hint": "urn:ietf:params:oauth:token-type:access_token",
    }
    assert all(type(value) is str for value in prepared.data.values())
    assert prepared.auth == ("foo", "bar")
    assert prepared.headers == {}
    assert prepared.timeout == 3.0


@pytest.mark.parametrize(
    ("method", "request_obj"),
    [
        ("prepare_exchange", TokenExchangeRequest("foo", TokenType.ACCESS_TOKEN)),
        ("prepare_introspection", IntrospectionRequest(token=TOKEN)),
        ("prepare_revocation", RevocationRequest(token=TOKEN)),
    ],
)
def test_protocol_prepare_with_headers(protocol, method, request_obj):
    """Custom headers are copied into the prepared request."""
    headers = {"X-Request-ID": "42"}
    prepared = getattr(protocol, method)(request_obj, headers=headers)
    assert prepared.headers == {"X-Request-ID": "42"}
    assert prepared.headers is not headers


@pytest.mark.parametrize("timeout", [1.5, None])
def test_protocol_prepare_with_custom_timeout(timeout):
    """The prepared request timeout comes from the configuration."""
    protocol = TokenExchangeProtocol(
        Configuration(
            client_id="foo",
            client_secret="bar",
            server_root_url="https://menshen.example.org",
            requests_timeout=timeout,
        )
    )
    prepared = protocol.prepare_revocation(RevocationRequest(token=TOKEN))
    assert prepared.timeout == timeout


def test_protocol_prepared_request_repr_hides_secrets(protocol):
    """The prepared request representation leaks neither the secret nor the token."""
    protocol.config.client_secret = "super-secret"  # noqa: S105
    prepared = protocol.prepare_introspection(IntrospectionRequest(token=TOKEN))
    assert "super-secret" not in repr(prepared)
    assert TOKEN not in repr(prepared)
    assert INTROSPECTION_URL in repr(prepared)


@pytest.mark.parametrize(
    ("method", "request_klass"),
    [
        ("prepare_introspection", IntrospectionRequest),
        ("prepare_revocation", RevocationRequest),
    ],
)
@pytest.mark.parametrize("token", ["foo", "a" * 42, f"{TOKEN}!", "abc.def"])
def test_protocol_prepare_rejects_malformed_opaque_token(protocol, method, request_klass, token):
    """Malformed opaque tokens are rejected before preparing the request."""
    with pytest.raises(InvalidTokenError, match="Invalid token format"):
        getattr(protocol, method)(request_klass(token=token))


@pytest.mark.parametrize(
    ("method", "request_klass"),
    [
        ("prepare_introspection", IntrospectionRequest),
        ("prepare_revocation", RevocationRequest),
    ],
)
@pytest.mark.parametrize(
    ("token", "token_type_hint"),
    [(JWT, None), (JWT, TokenType.ACCESS_TOKEN), ("foo", TokenType.JWT)],
)
def test_protocol_prepare_does_not_validate_jwt(  # noqa: PLR0913,PLR0917
    protocol, method, request_klass, token, token_type_hint
):
    """JWTs are left to the server."""
    prepared = getattr(protocol, method)(
        request_klass(token=token, token_type_hint=token_type_hint)
    )
    assert prepared.data["token"] == token


def test_protocol_prepare_with_configured_min_length():
    """The opaque token minimum length comes from the configuration."""
    protocol = TokenExchangeProtocol(
        Configuration(
            client_id="foo",
            client_secret="bar",
            server_root_url="https://menshen.example.org",
            opaque_token_min_length=64,
        )
    )
    with pytest.raises(InvalidTokenError):
        protocol.prepare_introspection(IntrospectionRequest(token=TOKEN))
    protocol.prepare_introspection(IntrospectionRequest(token="a" * 64))


# Responses


def test_protocol_parse_exchange_response(protocol, token_exchange_response):
    """A successful exchange response is parsed, with its nested grants."""
    response = protocol.parse_exchange_response(
        200, json.dumps(asdict(token_exchange_response)), EXCHANGE_URL
    )
    assert response == token_exchange_response
    assert response.grants == [
        MenshenJWTGrantClaim(
            audience_id="service:target",
            scope="target:item:write",
            throttle=MenshenJWTGrantClaimThrottling(rate="1rpm"),
        )
    ]


def test_protocol_parse_introspection_response(protocol):
    """A successful introspection response is parsed."""
    response = protocol.parse_introspection_response(
        200, json.dumps({"active": True, "sub": "1234"}), INTROSPECTION_URL
    )
    assert response == IntrospectionResponse(active=True, sub="1234")


@pytest.mark.parametrize("body", ["", "{}", "not json"])
def test_protocol_parse_revocation_response(protocol, body):
    """A successful revocation response body is ignored."""
    assert protocol.parse_revocation_response(200, body, REVOCATION_URL) is None


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("parse_introspection_response", INTROSPECTION_URL),
        ("parse_revocation_response", REVOCATION_URL),
    ],
)
def test_protocol_parse_token_response_maps_422_to_invalid_token(protocol, method, url):
    """Tokens rejected by the server raise an InvalidTokenError."""
    with pytest.raises(InvalidTokenError, match="Token rejected by the server"):
        getattr(protocol, method)(422, '{"detail": "invalid"}', url)


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("parse_exchange_response", EXCHANGE_URL),
        ("parse_introspection_response", INTROSPECTION_URL),
        ("parse_revocation_response", REVOCATION_URL),
    ],
)
@pytest.mark.parametrize("status", [302, 400, 401, 403, 500, 503])
def test_protocol_parse_response_raises_api_error(protocol, caplog, method, url, status):
    """Non-successful status codes raise an APIError with the response details."""
    with (
        pytest.raises(APIError, match=f"Menshen API error: {status}") as exc_info,
        caplog.at_level(logging.WARNING, logger="menshen_client"),
    ):
        getattr(protocol, method)(status, "Oops", url)
    assert exc_info.value.status_code == status
    assert exc_info.value.url == url
    assert exc_info.value.body == "Oops"
    assert f"Menshen API error on {url}: {status} Oops" in caplog.messages


def test_protocol_parse_exchange_response_maps_422_to_api_error(protocol):
    """Exchange is not a token request: a 422 is an API error."""
    with pytest.raises(APIError) as exc_info:
        protocol.parse_exchange_response(422, "invalid", EXCHANGE_URL)
    assert exc_info.value.status_code == 422


@pytest.mark.parametrize(
    ("method", "message"),
    [
        ("parse_exchange_response", "Invalid token exchange response"),
        ("parse_introspection_response", "Invalid introspection response"),
    ],
)
@pytest.mark.parametrize("body", ["", "not json", "{}", '{"foo": "bar"}', "[]"])
def test_protocol_parse_response_raises_parsing_error(protocol, method, message, body):
    """Invalid or incomplete response bodies raise a ResponseParsingError."""
    with pytest.raises(ResponseParsingError, match=message):
        getattr(protocol, method)(200, body, "https://menshen.example.org/")
