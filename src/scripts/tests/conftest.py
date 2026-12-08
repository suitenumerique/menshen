"""Fixtures for the tests of the development scripts."""

import base64
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx2
import pytest

import seed_metrics

BASE_URL = "https://menshen.test"
KEYCLOAK_URL = "https://keycloak.test"


@dataclass
class Call:
    """A request received by the fake servers."""

    path: str
    # Basic authentication credentials, when any
    auth: tuple[str, str] | None
    form: dict[str, str]


@dataclass
class FakeServers:
    """Fake Keycloak and Menshen servers, recording the requests they receive."""

    calls: list[Call] = field(default_factory=list)
    # Subject tokens Menshen considers inactive (their Keycloak session is lost)
    inactive_tokens: set[str] = field(default_factory=set)
    issued_user_tokens: int = 0

    def paths(self) -> list[str]:
        """Return the paths of the received requests."""
        return [call.path for call in self.calls]

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        """Answer like Keycloak (token endpoint) or Menshen (token exchange API)."""
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        auth = None
        if header := request.headers.get("authorization"):
            username, password = base64.b64decode(header.split()[1]).decode().split(":", 1)
            auth = (username, password)
        call = Call(path=request.url.path, auth=auth, form=form)
        self.calls.append(call)

        if call.path.endswith("/openid-connect/token"):
            self.issued_user_tokens += 1
            return httpx2.Response(
                200,
                json={"access_token": f"user-token-{self.issued_user_tokens}", "expires_in": 300},
            )
        if call.path.endswith("/exchange/"):
            return self._exchange(call)
        if call.path.endswith("/introspect/"):
            return httpx2.Response(200, json={"active": True})
        if call.path.endswith("/revoke/"):
            return httpx2.Response(200)
        return httpx2.Response(404)

    def _exchange(self, call: Call) -> httpx2.Response:
        source = next(
            (source for source in seed_metrics.SOURCES if source.credentials == call.auth), None
        )
        if source is None:
            return httpx2.Response(401, json={"detail": "Unauthorized"})
        if call.form["audience"] != seed_metrics.TARGET.audience_id:
            return httpx2.Response(400, json={"detail": "", "code": "invalid_target"})
        subject_token = call.form["subject_token"]
        if subject_token in self.inactive_tokens or not subject_token.startswith("user-token"):
            return httpx2.Response(403, json={"detail": "", "code": "inactive_user"})
        return httpx2.Response(200, json={"access_token": f"exchanged-{len(self.calls)}"})


class FakeClock:
    """A monotonic clock moved forward by hand, or by the sleeps of the script."""

    def __init__(self):
        """Start at an arbitrary time."""
        self.now = 1000.0

    def monotonic(self) -> float:
        """Return the current time."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Move the time forward instead of waiting."""
        self.now += seconds


@pytest.fixture
def servers() -> FakeServers:
    """Return the fake servers."""
    return FakeServers()


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    """Replace the clock of the script with a fake one."""
    fake = FakeClock()
    monkeypatch.setattr(seed_metrics.time, "monotonic", fake.monotonic)
    monkeypatch.setattr(seed_metrics.time, "sleep", fake.sleep)
    return fake


@pytest.fixture
def seeder(servers, clock):  # noqa: ARG001
    """Return a seeder talking to the fake servers."""
    with httpx2.Client(transport=httpx2.MockTransport(servers.handle)) as client:
        yield seed_metrics.Seeder(client, BASE_URL, KEYCLOAK_URL)
