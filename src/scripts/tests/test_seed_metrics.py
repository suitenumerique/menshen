"""Tests of the script seeding traffic for the local monitoring dashboard."""

import httpx2
import pytest
from conftest import BASE_URL, KEYCLOAK_URL

import seed_metrics
from seed_metrics import SOURCES, TARGET, USER, StepStatus

DOCS, DRIVE = SOURCES

EXCHANGE = "/auth/token/exchange/"
INTROSPECT = "/auth/token/introspect/"
REVOKE = "/auth/token/revoke/"
KEYCLOAK_TOKEN = "/realms/menshen/protocol/openid-connect/token"


def response(status_code: int, **kwargs) -> httpx2.Response:
    """Return a response, as received for a request to Menshen."""
    return httpx2.Response(
        status_code, request=httpx2.Request("POST", f"{BASE_URL}{EXCHANGE}"), **kwargs
    )


@pytest.mark.parametrize(
    ("resp", "code", "status"),
    [
        (response(200, json={"access_token": "foo"}), None, "200"),
        (
            response(403, json={"detail": "", "code": "inactive_user"}),
            "inactive_user",
            "403(inactive_user)",
        ),
        (response(401, json={"detail": "Unauthorized"}), None, "401"),
        (response(422, json=[{"loc": ["form"]}]), None, "422"),
        (response(502, text="Bad gateway"), None, "502"),
    ],
)
def test_error_code_and_status(resp, code, status):
    """Test the error code and the displayed status of the responses."""
    assert seed_metrics.error_code(resp) == code
    assert seed_metrics.status(resp) == status


def test_step_status():
    """Test the step statuses are displayed and sorted by step, then status code."""
    statuses = [
        StepStatus(step="revoke", status_code=200),
        StepStatus(step="exchange", status_code=429),
        StepStatus(step="exchange", status_code=200),
    ]
    assert [str(status) for status in sorted(statuses)] == [
        "exchange 200",
        "exchange 429",
        "revoke 200",
    ]


def test_user_token(seeder, servers, clock):
    """Test the user token is requested to Keycloak as the source service, then cached."""
    assert seeder.user_token(DOCS) == "user-token-1"
    assert seeder.user_token(DOCS) == "user-token-1"

    (call,) = servers.calls
    assert call.path == KEYCLOAK_TOKEN
    assert call.form == {
        "grant_type": "password",
        "client_id": "docs",
        "client_secret": "docs-oidc-secret",
        "username": USER.username,
        "password": USER.password,
        "scope": "openid",
    }

    # Each source service has its own token
    assert seeder.user_token(DRIVE) == "user-token-2"


def test_user_token_renewed_before_expiration(seeder, clock):
    """Test the user token is renewed a margin before it expires (300 seconds)."""
    assert seeder.user_token(DOCS) == "user-token-1"

    clock.now += 300 - seed_metrics.TOKEN_EXPIRY_MARGIN - 1
    assert seeder.user_token(DOCS) == "user-token-1"

    clock.now += 1
    assert seeder.user_token(DOCS) == "user-token-2"


def test_exchange(seeder, servers):
    """Test the exchange request of a user token for the target service."""
    response = seeder.exchange(DOCS)

    assert response.status_code == 200
    assert servers.paths() == [KEYCLOAK_TOKEN, EXCHANGE]
    call = servers.calls[-1]
    assert call.auth == ("docs", "docs-secret")
    assert call.form["grant_type"] == seed_metrics.TOKEN_EXCHANGE_GRANT
    assert call.form["subject_token"] == "user-token-1"
    assert call.form["subject_token_type"] == seed_metrics.ACCESS_TOKEN_TYPE
    assert call.form["audience"] == "find"
    assert call.form["scope"] in DOCS.action_scopes
    assert seeder.statuses == {StepStatus(step="exchange", status_code=200): 1}


@pytest.mark.parametrize("code", seed_metrics.SUBJECT_TOKEN_ERRORS)
def test_exchange_renews_rejected_user_token(seeder, servers, code, monkeypatch):
    """Test a user token Keycloak no longer accepts is replaced at the next exchange."""
    monkeypatch.setattr(
        servers,
        "_exchange",
        lambda call: (
            response(403, json={"detail": "", "code": code})
            if call.form["subject_token"] == "user-token-1"
            else response(200, json={"access_token": "exchanged"})
        ),
    )

    assert seed_metrics.status(seeder.exchange(DOCS)) == f"403({code})"
    assert seed_metrics.status(seeder.exchange(DOCS)) == "200"
    assert servers.issued_user_tokens == 2


def test_exchange_keeps_user_token_on_other_errors(seeder, servers):
    """Test the user token is kept when the exchange fails for another reason."""
    assert seeder.exchange(DOCS, audience="unknown").status_code == 400
    assert seeder.exchange(DOCS).status_code == 200
    assert servers.issued_user_tokens == 1


@pytest.mark.parametrize(("draw", "expected"), [(0.0, 4), (0.99, 2)])
def test_happy_path(seeder, servers, monkeypatch, draw, expected):
    """Test the happy path exchanges and introspects a token, then sometimes revokes it."""
    monkeypatch.setattr(seed_metrics.random, "random", lambda: draw)

    statuses = seeder.happy_path(DOCS)

    assert statuses == ["200"] * expected
    paths = [EXCHANGE, INTROSPECT, REVOKE, INTROSPECT][:expected]
    assert servers.paths() == [KEYCLOAK_TOKEN, *paths]
    assert servers.calls[2].auth == TARGET.credentials
    if expected == 4:
        assert servers.calls[3].auth == DOCS.credentials


def test_happy_path_stops_when_the_exchange_fails(seeder, servers):
    """Test the happy path stops at a failed exchange."""
    servers.inactive_tokens.add("user-token-1")

    assert seeder.happy_path(DOCS) == ["403(inactive_user)"]
    assert servers.paths() == [KEYCLOAK_TOKEN, EXCHANGE]


def test_bad_credentials(seeder, servers):
    """Test the exchange with a wrong service secret is refused."""
    assert seeder.bad_credentials(DOCS) == ["401"]
    assert servers.calls[-1].auth == ("docs", "wrong-secret")


def test_unknown_audience(seeder):
    """Test the exchange for an audience without rule is refused."""
    assert seeder.unknown_audience(DRIVE) == ["400(invalid_target)"]


def test_invalid_subject_token(seeder, servers):
    """Test a random subject token is refused, without requesting a user token."""
    assert seeder.invalid_subject_token(DOCS) == ["403(inactive_user)"]
    assert servers.paths() == [EXCHANGE]
    assert servers.calls[0].auth == DOCS.credentials


def test_unknown_token_introspection(seeder, servers):
    """Test an unknown token is introspected as the target service."""
    assert seeder.unknown_token_introspection(DOCS) == ["200"]
    assert servers.paths() == [INTROSPECT]
    assert servers.calls[0].auth == TARGET.credentials


def test_foreign_revocation(seeder, servers):
    """Test a token is revoked by a service that is not its source."""
    assert seeder.foreign_revocation(DOCS) == ["200", "200"]
    assert servers.paths() == [KEYCLOAK_TOKEN, EXCHANGE, REVOKE]
    assert servers.calls[-1].auth == DRIVE.credentials


def test_burst(seeder, servers):
    """Test a burst sends 25 exchanges, with a single user token."""
    assert len(seeder.burst(DOCS)) == 25
    assert servers.paths().count(EXCHANGE) == 25
    assert servers.issued_user_tokens == 1


def test_run(seeder, servers, clock, capsys, monkeypatch):
    """Test scenarios are played until the duration is over, with a burst every 5 minutes."""
    monkeypatch.setattr(seed_metrics, "SCENARIOS", (("unknown_token_introspection", 1),))

    seed_metrics.run(seeder, interval=60, duration=360)

    lines = capsys.readouterr().out.splitlines()
    # The burst gets the only user token
    assert "New user token for" in lines.pop(-2)
    assert [line.split()[0] for line in lines] == [
        "unknown_token_introspection",
        "unknown_token_introspection",
        "unknown_token_introspection",
        "unknown_token_introspection",
        "unknown_token_introspection",
        "burst",
    ]


def test_run_reports_connection_errors(seeder, capsys, monkeypatch):
    """Test a connection error is reported without stopping the loop."""

    def fail(source):
        raise httpx2.ConnectError("Connection refused")

    monkeypatch.setattr(seeder, "happy_path", fail)
    monkeypatch.setattr(seed_metrics, "SCENARIOS", (("happy_path", 1),))

    seed_metrics.run(seeder, interval=1, duration=2)

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert all(line.endswith("error: Connection refused") for line in lines)


def test_urls(seeder):
    """Test the Menshen and Keycloak endpoints."""
    assert seeder.api_url == f"{BASE_URL}/auth/token"
    assert seeder.keycloak_token_url == f"{KEYCLOAK_URL}{KEYCLOAK_TOKEN}"
