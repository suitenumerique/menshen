"""
Generate traffic on the local (Tilt) Menshen to feed the monitoring dashboard.

Loop on token exchange scenarios, successful or not, until interrupted. The La
Suite demo services are created by the `menshen-backend-create-demo` job, and
their Keycloak clients come with the docker compose realm.

Development only: credentials are the ones of the local environment.
"""

import argparse
import random
import secrets
import ssl
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import httpx2


@dataclass(frozen=True)
class User:
    """Credentials of a Keycloak user."""

    username: str
    password: str


@dataclass(frozen=True)
class Service:
    """A service registered in Menshen (demo data of the `create_demo` job)."""

    # Audience id, also the client id of its Menshen credentials
    audience_id: str
    # Client secret of its Menshen credentials
    menshen_secret: str

    @property
    def credentials(self) -> tuple[str, str]:
        """Basic authentication credentials of the service on Menshen."""
        return (self.audience_id, self.menshen_secret)


@dataclass(frozen=True)
class SourceService(Service):
    """A service exchanging the tokens of its users, also a Keycloak client."""

    # Client secret of the Keycloak client (same id as the audience id)
    keycloak_secret: str
    # Action scopes the service may request on the target service
    action_scopes: tuple[str, ...]


@dataclass(frozen=True, order=True)
class StepStatus:
    """A response status of a step (Menshen API call), counted in the summary."""

    # Called endpoint: exchange, introspect or revoke
    step: str
    status_code: int

    def __str__(self) -> str:
        """Display the step and its response status."""
        return f"{self.step} {self.status_code}"


REALM = "menshen"
USER = User(username="menshen", password="menshen")  # noqa: S106
# Renew a cached user token this many seconds before it expires, so that it is
# still valid when Menshen introspects it
TOKEN_EXPIRY_MARGIN = 30
# Exchange errors meaning that the subject token is no longer accepted by
# Keycloak (e.g. its session was lost when Keycloak restarted): get a new one
SUBJECT_TOKEN_ERRORS = ("inactive_user", "invalid_introspection")

TOKEN_EXCHANGE_GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"  # noqa: S105
ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"  # noqa: S105

SOURCES = (
    SourceService(
        audience_id="docs",
        menshen_secret="docs-secret",  # noqa: S106
        keycloak_secret="docs-oidc-secret",  # noqa: S106
        action_scopes=("action:search-find-docs", "action:delete-find-docs"),
    ),
    SourceService(
        audience_id="drive",
        menshen_secret="drive-secret",  # noqa: S106
        keycloak_secret="drive-oidc-secret",  # noqa: S106
        action_scopes=("action:search-find-drive", "action:delete-find-drive"),
    ),
)
TARGET = Service(audience_id="find", menshen_secret="find-secret")  # noqa: S106

# Share of the successful exchanges revoked by their source
REVOCATION_RATIO = 0.3


def default_ca() -> str | None:
    """Return mkcert's root CA, which signs the local certificates."""
    try:
        caroot = subprocess.run(  # noqa: S603
            ["mkcert", "-CAROOT"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return None
    return str(Path(caroot) / "rootCA.pem")


def error_code(response: httpx2.Response) -> str | None:
    """Return the error code of a Menshen API error response, if any."""
    if response.is_success:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload.get("code") if isinstance(payload, dict) else None


def status(response: httpx2.Response) -> str:
    """Return the status code of a response, with its error code if any."""
    code = error_code(response)
    return f"{response.status_code}({code})" if code else str(response.status_code)


class Seeder:
    """Play token exchange scenarios against Menshen."""

    def __init__(self, client: httpx2.Client, base_url: str, keycloak_url: str):
        """Configure the endpoints."""
        self.client = client
        self.api_url = f"{base_url}/auth/token"
        self.keycloak_token_url = f"{keycloak_url}/realms/{REALM}/protocol/openid-connect/token"
        self.user_tokens: dict[str, tuple[str, float]] = {}
        self.statuses: Counter[StepStatus] = Counter()

    def _post(self, step: str, url: str, auth: tuple[str, str], data: dict) -> httpx2.Response:
        """Post a form to Menshen as a service, and count the response status of the step."""
        response = self.client.post(url, auth=auth, data=data)
        self.statuses[StepStatus(step=step, status_code=response.status_code)] += 1
        return response

    def user_token(self, source: SourceService) -> str:
        """Return an access token of the test user for a source service (cached)."""
        token, expires_at = self.user_tokens.get(source.audience_id, ("", 0.0))
        if time.monotonic() < expires_at:
            return token
        response = self.client.post(
            self.keycloak_token_url,
            data={
                "grant_type": "password",
                "client_id": source.audience_id,
                "client_secret": source.keycloak_secret,
                "username": USER.username,
                "password": USER.password,
                "scope": "openid",
            },
        )
        response.raise_for_status()
        payload = response.json()
        token = payload["access_token"]
        sys.stdout.write(f"New user token for {source.audience_id}\n")
        self.user_tokens[source.audience_id] = (
            token,
            time.monotonic() + payload["expires_in"] - TOKEN_EXPIRY_MARGIN,
        )
        return token

    def exchange(
        self,
        source: SourceService,
        *,
        secret: str | None = None,
        audience: str = TARGET.audience_id,
        scope: str | None = None,
    ) -> httpx2.Response:
        """Exchange a user token of the source service."""
        response = self._post(
            "exchange",
            f"{self.api_url}/exchange/",
            (source.audience_id, secret or source.menshen_secret),
            {
                "grant_type": TOKEN_EXCHANGE_GRANT,
                "subject_token": self.user_token(source),
                "subject_token_type": ACCESS_TOKEN_TYPE,
                "audience": audience,
                "scope": scope or random.choice(source.action_scopes),  # noqa: S311
            },
        )
        if error_code(response) in SUBJECT_TOKEN_ERRORS:
            # Drop the cached user token: the next exchange gets a new one
            self.user_tokens.pop(source.audience_id, None)
        return response

    def introspect(self, token: str) -> httpx2.Response:
        """Introspect a token as the target service."""
        return self._post(
            "introspect", f"{self.api_url}/introspect/", TARGET.credentials, {"token": token}
        )

    def revoke(self, source: SourceService, token: str) -> httpx2.Response:
        """Revoke a token as a source service."""
        return self._post("revoke", f"{self.api_url}/revoke/", source.credentials, {"token": token})

    # Scenarios: each returns the statuses of its calls

    def happy_path(self, source: SourceService) -> list[str]:
        """Exchange, introspect and sometimes revoke then introspect again."""
        response = self.exchange(source)
        if response.status_code != httpx2.codes.OK:
            return [status(response)]
        token = response.json()["access_token"]
        statuses = [status(response), status(self.introspect(token))]
        if random.random() < REVOCATION_RATIO:  # noqa: S311
            statuses.append(status(self.revoke(source, token)))
            statuses.append(status(self.introspect(token)))
        return statuses

    def bad_credentials(self, source: SourceService) -> list[str]:
        """Exchange with a wrong service secret (401)."""
        return [status(self.exchange(source, secret="wrong-secret"))]  # noqa: S106

    def unknown_audience(self, source: SourceService) -> list[str]:
        """Exchange for an audience without rule."""
        return [status(self.exchange(source, audience="unknown"))]

    def invalid_subject_token(self, source: SourceService) -> list[str]:
        """Exchange a subject token the identity provider does not know."""
        response = self._post(
            "exchange",
            f"{self.api_url}/exchange/",
            source.credentials,
            {
                "grant_type": TOKEN_EXCHANGE_GRANT,
                "subject_token": secrets.token_urlsafe(32),
                "subject_token_type": ACCESS_TOKEN_TYPE,
                "audience": TARGET.audience_id,
                "scope": source.action_scopes[0],
            },
        )
        return [status(response)]

    def unknown_token_introspection(self, source: SourceService) -> list[str]:  # noqa: ARG002
        """Introspect a token Menshen did not issue (inactive)."""
        return [status(self.introspect(secrets.token_urlsafe(48)))]

    def foreign_revocation(self, source: SourceService) -> list[str]:
        """Revoke a token from a service that is not its source (ignored)."""
        response = self.exchange(source)
        if response.status_code != httpx2.codes.OK:
            return [status(response)]
        other = next(s for s in SOURCES if s != source)
        token = response.json()["access_token"]
        return [status(response), status(self.revoke(other, token))]

    def burst(self, source: SourceService) -> list[str]:
        """Exchange beyond the throttle rate (429)."""
        return [status(self.exchange(source)) for _ in range(25)]


SCENARIOS = (
    ("happy_path", 70),
    ("bad_credentials", 5),
    ("unknown_audience", 5),
    ("invalid_subject_token", 5),
    ("unknown_token_introspection", 10),
    ("foreign_revocation", 5),
)
BURST_EVERY = 300  # seconds


def run(seeder: Seeder, interval: float, duration: float | None) -> None:
    """Play random scenarios until interrupted or the duration is over."""
    names, weights = zip(*SCENARIOS, strict=True)
    started = last_burst = time.monotonic()
    while duration is None or time.monotonic() - started < duration:
        name = random.choices(names, weights)[0]  # noqa: S311
        if time.monotonic() - last_burst >= BURST_EVERY:
            name, last_burst = "burst", time.monotonic()
        source = random.choice(SOURCES)  # noqa: S311
        try:
            statuses = getattr(seeder, name)(source)
        except httpx2.HTTPError as error:
            statuses = [f"error: {error}"]
        sys.stdout.write(f"{name:<28} {source.audience_id:<6} {' '.join(map(str, statuses))}\n")
        sys.stdout.flush()
        time.sleep(interval)


def main() -> None:
    """Parse the arguments and seed."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--base-url", default="https://menshen.127.0.0.1.nip.io")
    parser.add_argument("--keycloak-url", default="https://menshen-keycloak.127.0.0.1.nip.io")
    parser.add_argument("--ca", help="CA bundle to verify TLS (default: mkcert's root CA)")
    parser.add_argument("--interval", type=float, default=2.0, help="seconds between scenarios")
    parser.add_argument("--duration", type=float, help="seconds to run (default: until Ctrl-C)")
    args = parser.parse_args()

    ca = args.ca or default_ca()
    verify = ssl.create_default_context(cafile=ca) if ca else True
    with httpx2.Client(verify=verify, timeout=10) as client:
        seeder = Seeder(client, args.base_url, args.keycloak_url)
        try:
            run(seeder, args.interval, args.duration)
        except KeyboardInterrupt:
            pass
        finally:
            sys.stdout.write("\nSummary:\n")
            for step_status, count in sorted(seeder.statuses.items()):
                sys.stdout.write(f"  {step_status}: {count}\n")


if __name__ == "__main__":
    sys.exit(main())
