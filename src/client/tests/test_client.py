"""Tests for the TokenExchangeClient."""

import logging
from dataclasses import asdict, replace

import httpx2
import pytest

from menshen_client.clients import TokenExchangeClient
from menshen_client.enums import TokenExchangeResponseTokenType, TokenType
from menshen_client.exceptions import (
    APIError,
    InvalidTokenError,
    MenshenClientError,
    ResponseParsingError,
    ServerTimeoutError,
    ServerUnavailableError,
)
from menshen_client.schemas import (
    Configuration,
    IntrospectionRequest,
    IntrospectionResponse,
    RevocationRequest,
    TokenExchangeResponse,
)

TOKEN = "MZGYrOI1nQNTwCriw0iJaGk-iF7Fdk2pdJB8LMYuCF0"  # noqa: S105
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJl"


def test_client_init():
    """Test the TokenExchangeClient instantiation."""
    config = Configuration(
        client_id="foo",
        client_secret="bar",
        server_root_url="https://menshen.example.org",
    )
    client = TokenExchangeClient(config=config)
    assert client.config == config
    assert isinstance(client.session, httpx2.Client)
    assert isinstance(client.session.auth, httpx2.BasicAuth)
    assert client.session.timeout == httpx2.Timeout(3.0)


@pytest.mark.parametrize("timeout", [1.5, None])
def test_client_init_with_custom_timeout(timeout):
    """Test the TokenExchangeClient instantiation with a custom requests timeout."""
    config = Configuration(
        client_id="foo",
        client_secret="bar",
        server_root_url="https://menshen.example.org",
        requests_timeout=timeout,
    )
    client = TokenExchangeClient(config=config)
    assert client.session.timeout == httpx2.Timeout(timeout)


def test_client_close(client):
    """Test the TokenExchangeClient close method."""
    assert not client.session.is_closed
    client.close()
    assert client.session.is_closed


def test_client_context_manager(config, httpx2_mock):
    """Test the TokenExchangeClient usage as a context manager."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/revoke/",
    )
    with TokenExchangeClient(config=config) as client:
        assert isinstance(client, TokenExchangeClient)
        assert not client.session.is_closed
        client.revoke(RevocationRequest(token=TOKEN))
    assert client.session.is_closed


def test_client_post_request(client, httpx2_mock, token_exchange_request, token_exchange_response):
    """Test the TokenExchangeClient sent request authentication and form data."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/exchange/",
        json=asdict(token_exchange_response),
    )
    client.exchange(token_exchange_request)

    request = httpx2_mock.get_request()
    assert request.headers["Authorization"] == "Basic Zm9vOmJhcg=="  # foo:bar
    assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
    # Unset optional fields are not sent
    assert request.content == (
        b"subject_token=foo"
        b"&subject_token_type=urn%3Aietf%3Aparams%3Aoauth%3Atoken-type%3Aaccess_token"
        b"&grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Atoken-exchange"
    )


@pytest.mark.parametrize("status", [401, 403, 500, 502])
def test_client_exchange_raises_for_status(client, httpx2_mock, status, token_exchange_request):
    """Test the TokenExchangeClient exchange method with an invalid response status."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/exchange/",
        status_code=status,
    )
    with pytest.raises(APIError) as exc_info:
        client.exchange(token_exchange_request)
    assert exc_info.value.status_code == status
    assert isinstance(exc_info.value.__cause__, httpx2.HTTPStatusError)


def test_client_exchange_raises_for_timeout(client, httpx2_mock, token_exchange_request):
    """Test the TokenExchangeClient exchange method with a request timeout."""
    httpx2_mock.add_exception(
        httpx2.ReadTimeout("Request took too much time dude."),
        method="POST",
        url="https://menshen.example.org/auth/token/exchange/",
    )
    with pytest.raises(ServerTimeoutError) as exc_info:
        client.exchange(token_exchange_request)
    assert isinstance(exc_info.value.__cause__, httpx2.TimeoutException)


def test_client_exchange_token(
    client, httpx2_mock, token_exchange_request, token_exchange_response
):
    """Test the TokenExchangeClient exchange method with an invalid response status."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/exchange/",
        status_code=200,
        json=asdict(token_exchange_response),
    )
    exchanged_token = client.exchange(token_exchange_request)

    assert isinstance(exchanged_token, TokenExchangeResponse)
    assert exchanged_token.access_token == "foo"
    assert exchanged_token.issued_token_type == TokenType.ACCESS_TOKEN
    assert exchanged_token.token_type == TokenExchangeResponseTokenType.BEARER
    assert exchanged_token.expires_in == 3600
    assert exchanged_token.grants[0].audience_id == "service:target"
    assert exchanged_token.grants[0].scope == "target:item:write"
    assert exchanged_token.grants[0].throttle.rate == "1rpm"
    assert exchanged_token.scope == "target:item:write"
    assert exchanged_token.refresh_token is None


def test_client_exchange_token_with_extra_field_in_response_payload(
    client, httpx2_mock, token_exchange_request, token_exchange_response, caplog
):
    """Test the TokenExchangeClient exchange method with an extra field in the response."""
    payload = asdict(token_exchange_response)
    payload.update({"foo": "bar"})  # add an extra field
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/exchange/",
        status_code=200,
        json=payload,
    )
    with (
        pytest.raises(ResponseParsingError, match="Invalid token exchange response"),
        caplog.at_level(logging.INFO, logger="menshen_client"),
    ):
        client.exchange(token_exchange_request)
    assert (
        "Invalid token exchange response: TokenExchangeResponse.__init__() "
        "got an unexpected keyword argument 'foo'" in caplog.messages
    )


@pytest.mark.parametrize(
    ("payload", "missing"),
    [
        ({}, 5),
        ({"access_token": "foo"}, 4),
        ({"access_token": "foo", "expires_in": 120}, 3),
    ],
)
def test_client_exchange_token_with_missing_fields_in_response_payload(  # noqa: PLR0913,PLR0917
    client, httpx2_mock, token_exchange_request, payload, missing, caplog
):
    """Test the TokenExchangeClient exchange method with missing fields in the response."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/exchange/",
        status_code=200,
        json=payload,
    )
    with (
        pytest.raises(ResponseParsingError, match="Invalid token exchange response"),
        caplog.at_level(logging.INFO, logger="menshen_client"),
    ):
        client.exchange(token_exchange_request)
    assert (
        "Invalid token exchange response: TokenExchangeResponse.__init__() "
        f"missing {missing} required positional arguments" in caplog.messages[0]
    )


@pytest.mark.parametrize("body", ["not json", None, ""])
def test_client_exchange_token_with_invalid_response_body(
    client, httpx2_mock, token_exchange_request, caplog, body
):
    """Test the TokenExchangeClient exchange method with an invalid response body."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/exchange/",
        status_code=200,
        text=body,
    )
    with (
        pytest.raises(ResponseParsingError, match="Invalid token exchange response"),
        caplog.at_level(logging.INFO, logger="menshen_client"),
    ):
        client.exchange(token_exchange_request)
    assert (
        "Invalid token exchange response: Expecting value: line 1 column 1 (char 0)"
        in caplog.messages
    )


@pytest.mark.parametrize("status", [401, 403, 500, 502])
def test_client_introspect_raises_for_status(client, httpx2_mock, status):
    """Test the TokenExchangeClient introspect method with an invalid response status."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/introspect/",
        status_code=status,
    )
    with pytest.raises(APIError) as exc_info:
        client.introspect(IntrospectionRequest(token=TOKEN))
    assert exc_info.value.status_code == status
    assert isinstance(exc_info.value.__cause__, httpx2.HTTPStatusError)


def test_client_introspect_raises_for_timeout(client, httpx2_mock):
    """Test the TokenExchangeClient introspect method with a request timeout."""
    httpx2_mock.add_exception(
        httpx2.ReadTimeout("Request took too much time dude."),
        method="POST",
        url="https://menshen.example.org/auth/token/introspect/",
    )
    with pytest.raises(ServerTimeoutError) as exc_info:
        client.introspect(IntrospectionRequest(token=TOKEN))
    assert isinstance(exc_info.value.__cause__, httpx2.TimeoutException)


def test_client_introspect_token(client, httpx2_mock):
    """Test the TokenExchangeClient introspect method with an invalid response status."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/introspect/",
        status_code=200,
        json=asdict(IntrospectionResponse(active=True)),
    )
    user_info = client.introspect(IntrospectionRequest(token=TOKEN))

    assert isinstance(user_info, IntrospectionResponse)
    assert user_info.active


def test_client_introspect_token_with_extra_field_in_response_payload(client, httpx2_mock, caplog):
    """Test the TokenExchangeClient introspect method with an extra field in the response."""
    payload = asdict(IntrospectionResponse(active=True))
    payload.update({"foo": "bar"})  # add an extra field
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/introspect/",
        status_code=200,
        json=payload,
    )
    with (
        pytest.raises(ResponseParsingError, match="Invalid introspection response"),
        caplog.at_level(logging.INFO, logger="menshen_client"),
    ):
        client.introspect(IntrospectionRequest(token=TOKEN))
    assert (
        "Invalid introspection response: IntrospectionResponse.__init__() "
        "got an unexpected keyword argument 'foo'" in caplog.messages
    )


def test_client_introspect_token_with_missing_fields_in_response_payload(  # noqa: PLR0913
    client, httpx2_mock, caplog
):
    """Test the TokenExchangeClient introspect method with missing fields in the response."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/introspect/",
        status_code=200,
        json={},
    )
    with (
        pytest.raises(ResponseParsingError, match="Invalid introspection response"),
        caplog.at_level(logging.INFO, logger="menshen_client"),
    ):
        client.introspect(IntrospectionRequest(token=TOKEN))
    assert (
        "Invalid introspection response: IntrospectionResponse.__init__() "
        "missing 1 required positional argument: 'active'" in caplog.messages[0]
    )


@pytest.mark.parametrize("body", ["not json", None, ""])
def test_client_introspect_token_with_invalid_response_body(client, httpx2_mock, caplog, body):
    """Test the TokenExchangeClient introspect method with an invalid response body."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/introspect/",
        status_code=200,
        text=body,
    )
    with (
        pytest.raises(ResponseParsingError, match="Invalid introspection response"),
        caplog.at_level(logging.INFO, logger="menshen_client"),
    ):
        client.introspect(IntrospectionRequest(token=TOKEN))
    assert (
        "Invalid introspection response: Expecting value: line 1 column 1 (char 0)"
        in caplog.messages
    )


@pytest.mark.parametrize("status", [401, 403, 500, 502])
def test_client_revoke_raises_for_status(client, httpx2_mock, status):
    """Test the TokenExchangeClient revoke method with an invalid response status."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/revoke/",
        status_code=status,
    )
    with pytest.raises(APIError) as exc_info:
        client.revoke(RevocationRequest(token=TOKEN))
    assert exc_info.value.status_code == status
    assert isinstance(exc_info.value.__cause__, httpx2.HTTPStatusError)


def test_client_revoke_raises_for_timeout(client, httpx2_mock):
    """Test the TokenExchangeClient revoke method with a request timeout."""
    httpx2_mock.add_exception(
        httpx2.ReadTimeout("Request took too much time dude."),
        method="POST",
        url="https://menshen.example.org/auth/token/revoke/",
    )
    with pytest.raises(ServerTimeoutError) as exc_info:
        client.revoke(RevocationRequest(token=TOKEN))
    assert isinstance(exc_info.value.__cause__, httpx2.TimeoutException)


@pytest.mark.parametrize("body", [None, "", "{}", '{"foo": "bar"}'])
def test_client_revoke_token(client, httpx2_mock, body):
    """Test the TokenExchangeClient revoke method with various response content."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/revoke/",
        status_code=200,
        text=body,
    )
    revocation_response = client.revoke(RevocationRequest(token=TOKEN))
    assert revocation_response is None


@pytest.mark.parametrize(
    ("method", "request_klass", "endpoint"),
    [
        ("introspect", IntrospectionRequest, "introspect"),
        ("revoke", RevocationRequest, "revoke"),
    ],
)
def test_client_maps_server_422_to_invalid_token_error(
    client, httpx2_mock, method, request_klass, endpoint
):
    """A 422 from the server is surfaced as an InvalidTokenError."""
    httpx2_mock.add_response(
        method="POST",
        url=f"https://menshen.example.org/auth/token/{endpoint}/",
        status_code=422,
    )
    with pytest.raises(InvalidTokenError, match="Token rejected by the server") as exc_info:
        getattr(client, method)(request_klass(token=TOKEN))
    assert isinstance(exc_info.value.__cause__, httpx2.HTTPStatusError)


@pytest.mark.parametrize(
    ("method", "request_klass", "endpoint"),
    [
        ("introspect", IntrospectionRequest, "introspect"),
        ("revoke", RevocationRequest, "revoke"),
    ],
)
@pytest.mark.parametrize(
    ("token", "token_type_hint"),
    [
        (TOKEN, None),
        (TOKEN, TokenType.ACCESS_TOKEN),
        ("a" * 64, None),
        ("-" * 43, None),
        ("_" * 43, None),
        (f" {TOKEN}\n", None),
        (JWT, None),
        (JWT, TokenType.ACCESS_TOKEN),
        ("foo", TokenType.JWT),  # Hinted JWTs are left to the server
    ],
)
def test_client_token_validation_accepts_token(  # noqa: PLR0913,PLR0917
    client, httpx2_mock, method, request_klass, endpoint, token, token_type_hint
):
    """Valid opaque tokens and JWTs are sent to the server."""
    httpx2_mock.add_response(
        method="POST",
        url=f"https://menshen.example.org/auth/token/{endpoint}/",
        json={"active": True},
    )
    getattr(client, method)(request_klass(token=token, token_type_hint=token_type_hint))
    assert len(httpx2_mock.get_requests()) == 1


@pytest.mark.parametrize(
    ("method", "request_klass"),
    [("introspect", IntrospectionRequest), ("revoke", RevocationRequest)],
)
@pytest.mark.parametrize(
    "token",
    [
        "",
        " " * 43,
        "foo",
        "a" * 32,
        "a" * 42,
        TOKEN[:-1] + "=",
        TOKEN[:-1] + "+",
        TOKEN[:-1] + "/",
        TOKEN[:-1] + "é",
        TOKEN[:20] + " " + TOKEN[21:],
        "a.b",
        "a..c",
        "a.b.c.d",
        "é.b.c",
    ],
)
def test_client_token_validation_rejects_malformed_opaque_token(
    client, httpx2_mock, method, request_klass, token
):
    """Malformed opaque tokens are rejected without any network call."""
    with pytest.raises(InvalidTokenError, match="Invalid token format"):
        getattr(client, method)(request_klass(token=token))
    assert not httpx2_mock.get_requests()


@pytest.mark.parametrize(
    ("method", "request_klass", "endpoint"),
    [
        ("introspect", IntrospectionRequest, "introspect"),
        ("revoke", RevocationRequest, "revoke"),
    ],
)
@pytest.mark.parametrize("min_length", [32, 43, 64])
def test_client_token_validation_with_configured_min_length(  # noqa: PLR0913,PLR0917
    config, httpx2_mock, method, request_klass, endpoint, min_length
):
    """The opaque token min length is configurable."""
    client = TokenExchangeClient(config=replace(config, opaque_token_min_length=min_length))

    with pytest.raises(InvalidTokenError, match="Invalid token format"):
        getattr(client, method)(request_klass(token="a" * (min_length - 1)))
    assert not httpx2_mock.get_requests()

    httpx2_mock.add_response(
        method="POST",
        url=f"https://menshen.example.org/auth/token/{endpoint}/",
        json={"active": True},
    )
    getattr(client, method)(request_klass(token="a" * min_length))
    assert len(httpx2_mock.get_requests()) == 1


@pytest.mark.parametrize(
    ("method", "request_obj", "endpoint"),
    [
        ("introspect", IntrospectionRequest(token=TOKEN), "introspect"),
        ("revoke", RevocationRequest(token=TOKEN), "revoke"),
    ],
)
def test_client_raises_unavailable_on_transport_error(
    client, httpx2_mock, method, request_obj, endpoint
):
    """Transport errors are surfaced as ServerUnavailableError."""
    httpx2_mock.add_exception(
        httpx2.ConnectError("Connection refused"),
        method="POST",
        url=f"https://menshen.example.org/auth/token/{endpoint}/",
    )
    with pytest.raises(ServerUnavailableError) as exc_info:
        getattr(client, method)(request_obj)
    assert not isinstance(exc_info.value, ServerTimeoutError)
    assert isinstance(exc_info.value, MenshenClientError)
    assert isinstance(exc_info.value.__cause__, httpx2.ConnectError)


def test_client_exchange_raises_unavailable_on_transport_error(
    client, httpx2_mock, token_exchange_request
):
    """Transport errors on exchange are surfaced as ServerUnavailableError."""
    httpx2_mock.add_exception(
        httpx2.ConnectError("Connection refused"),
        method="POST",
        url="https://menshen.example.org/auth/token/exchange/",
    )
    with pytest.raises(ServerUnavailableError):
        client.exchange(token_exchange_request)


def test_client_api_error_details(client, httpx2_mock):
    """APIError exposes the failed response details."""
    httpx2_mock.add_response(
        method="POST",
        url="https://menshen.example.org/auth/token/introspect/",
        status_code=503,
        text="Service unavailable",
    )
    with pytest.raises(MenshenClientError) as exc_info:
        client.introspect(IntrospectionRequest(token=TOKEN))
    assert isinstance(exc_info.value, APIError)
    assert exc_info.value.status_code == 503
    assert exc_info.value.url == "https://menshen.example.org/auth/token/introspect/"
    assert exc_info.value.body == "Service unavailable"


def test_client_raises_client_error_on_other_request_error(client, httpx2_mock):
    """Other HTTP client request errors are surfaced as MenshenClientError."""
    httpx2_mock.add_exception(
        httpx2.DecodingError("Bad encoding"),
        method="POST",
        url="https://menshen.example.org/auth/token/introspect/",
    )
    with pytest.raises(MenshenClientError) as exc_info:
        client.introspect(IntrospectionRequest(token=TOKEN))
    assert not isinstance(exc_info.value, ServerUnavailableError)
    assert isinstance(exc_info.value.__cause__, httpx2.DecodingError)


@pytest.mark.parametrize(
    ("method", "request_factory", "endpoint"),
    [
        ("exchange", None, "exchange"),
        ("introspect", lambda: IntrospectionRequest(token=TOKEN), "introspect"),
        ("revoke", lambda: RevocationRequest(token=TOKEN), "revoke"),
    ],
)
def test_client_sends_custom_headers(  # noqa: PLR0913,PLR0917
    client,
    httpx2_mock,
    token_exchange_request,
    token_exchange_response,
    method,
    request_factory,
    endpoint,
):
    """Custom headers reach the outgoing request, and none are sent by default."""
    request = request_factory() if request_factory else token_exchange_request
    for _ in range(2):
        httpx2_mock.add_response(
            method="POST",
            url=f"https://menshen.example.org/auth/token/{endpoint}/",
            json=asdict(token_exchange_response) if method == "exchange" else {"active": True},
        )

    getattr(client, method)(request)
    getattr(client, method)(request, headers={"X-Request-ID": "42"})

    default_request, custom_request = httpx2_mock.get_requests()
    assert "X-Request-ID" not in default_request.headers
    assert custom_request.headers["X-Request-ID"] == "42"
    # Session authentication is kept
    assert custom_request.headers["Authorization"] == "Basic Zm9vOmJhcg=="  # foo:bar
