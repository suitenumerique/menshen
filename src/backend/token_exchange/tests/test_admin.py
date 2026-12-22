"""Menshen: admin tests for the token_exchange application."""

import re
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext

from token_exchange.factories import (
    ExchangedTokenFactory,
    IdentityProviderCredentialsFactory,
    IdentityProviderFactory,
    ServiceProviderFactory,
)
from token_exchange.models import (
    ExchangedToken,
    IdentityProviderCredentials,
    ServiceProviderCredentials,
    TokenExchangeRule,
)
from token_exchange.tests.utils import revoked_tokens

PRIVATE_KEY = "-----BEGIN PRIVATE KEY-----\nMC4CAQAwBQYDK2VwBCIEIA==\n-----END PRIVATE KEY-----"


@pytest.mark.parametrize("use_special_chars", [True, False])
def test_service_provider_credentials_admin(admin_client, settings, use_special_chars):
    """Test new client credentials creation using Django admin."""
    settings.TOKEN_EXCHANGE_CLIENT_SECRET_USE_SPECIAL_CHARS = use_special_chars
    service_provider = ServiceProviderFactory.create()

    # No credentials should be associated
    assert ServiceProviderCredentials.objects.filter(service_provider=service_provider).count() == 0

    response = admin_client.post(
        "/admin/token_exchange/serviceprovidercredentials/add/",
        {
            "service_provider": service_provider.id,
            "client_id": "foo",
            "allowed_origins": "",
            "is_active": "on",
        },
        follow=True,
    )
    assert response.status_code == 200

    # A message with the client secret should be displayed
    assert any(
        re.match(r"Generated client_secret: .* \(will only be displayed once\)", m)
        for m in [str(message) for message in response.context["messages"]]
    )

    # And credentials with client secret should have been created
    credentials = ServiceProviderCredentials.objects.filter(service_provider=service_provider).get()
    assert credentials.client_id == "foo"
    assert isinstance(credentials.client_secret, str)
    assert len(credentials.client_secret)


@pytest.mark.django_db
def test_exchanged_token_admin_search_by_raw_token(admin_client):
    """Test searching exchanged tokens by their raw (unhashed) value in admin."""
    raw_token = str(uuid4())
    exchanged_token = ExchangedTokenFactory.create(raw_token=raw_token)

    response = admin_client.get(
        "/admin/token_exchange/exchangedtoken/",
        {"q": raw_token},
    )
    assert response.status_code == 200
    results = list(response.context["cl"].queryset)
    assert exchanged_token in results

    # Unknown token
    response = admin_client.get(
        "/admin/token_exchange/exchangedtoken/",
        {"q": "unknown-token"},
    )
    assert response.status_code == 200
    assert not list(response.context["cl"].queryset)


def _token_exchange_rule_admin_form_data(source_service, target_service, duration):
    """Build the TokenExchangeRule admin add form data."""
    data = {
        "source_service": source_service.id,
        "target_service": target_service.id,
        "exchanged_token_duration": duration,
        "is_active": "on",
    }
    for prefix in ("scope_grants", "action_permissions"):
        data |= {
            f"{prefix}-TOTAL_FORMS": "0",
            f"{prefix}-INITIAL_FORMS": "0",
            f"{prefix}-MIN_NUM_FORMS": "0",
            f"{prefix}-MAX_NUM_FORMS": "1000",
        }
    return data


@pytest.mark.parametrize(("duration", "seconds"), [("00:01:40", 100), ("00:00:01", 1)])
def test_token_exchange_rule_admin_valid_duration(admin_client, settings, duration, seconds):
    """Test the TokenExchangeRule admin accepts a duration within the allowed range."""
    settings.TOKEN_EXCHANGE_MAX_EXPIRES_IN = 100
    source_service, target_service = ServiceProviderFactory.create_batch(2)

    response = admin_client.post(
        "/admin/token_exchange/tokenexchangerule/add/",
        _token_exchange_rule_admin_form_data(source_service, target_service, duration),
    )

    assert response.status_code == 302
    rule = TokenExchangeRule.objects.get(
        source_service=source_service, target_service=target_service
    )
    assert rule.exchanged_token_duration.total_seconds() == seconds


@pytest.mark.parametrize("duration", ["00:01:41", "00:00:00", "-00:00:01"])
def test_token_exchange_rule_admin_invalid_duration(admin_client, settings, duration):
    """Test the TokenExchangeRule admin refuses a duration out of the allowed range."""
    settings.TOKEN_EXCHANGE_MAX_EXPIRES_IN = 100
    source_service, target_service = ServiceProviderFactory.create_batch(2)

    response = admin_client.post(
        "/admin/token_exchange/tokenexchangerule/add/",
        _token_exchange_rule_admin_form_data(source_service, target_service, duration),
    )

    assert response.status_code == 200
    assert "exchanged_token_duration" in response.context["adminform"].form.errors
    assert not TokenExchangeRule.objects.filter(
        source_service=source_service, target_service=target_service
    ).exists()


def _revoke_in_admin(admin_client, tokens) -> int:
    """Revoke tokens with the admin bulk action, and return the number of queries."""
    with CaptureQueriesContext(connection) as queries:
        response = admin_client.post(
            "/admin/token_exchange/exchangedtoken/",
            {
                "action": "revoke_selected_tokens",
                "_selected_action": [str(token.pk) for token in tokens],
            },
        )
    assert response.status_code == 302
    return len(queries)


@pytest.mark.django_db
@pytest.mark.usefixtures("metrics_enabled")
def test_exchanged_token_admin_revoke_selected_tokens(admin_client):
    """Test the bulk revocation revokes and counts the selected tokens."""
    source_service = ServiceProviderFactory.create()
    source = source_service.audience_id
    tokens = ExchangedTokenFactory.create_batch(
        6, revoked_at=None, source_service=source_service, audiences=["service:a"]
    )
    revoked = ExchangedTokenFactory.create(source_service=source_service, audiences=["service:a"])
    revoked.revoke()
    # The queries of one revocation, its source service already loaded
    token = ExchangedToken.objects.select_related("source_service").get(pk=tokens[0].pk)
    with CaptureQueriesContext(connection) as queries:
        token.revoke()
    queries_per_revocation = len(queries)
    before = revoked_tokens(source, "service:a")

    one = _revoke_in_admin(admin_client, tokens[1:2])
    several = _revoke_in_admin(admin_client, [*tokens[2:], revoked])

    # The changelist joins the source services (listed in list_display): they
    # are not fetched once per token to count the revocations
    assert several - one == (len(tokens[2:]) - 1) * queries_per_revocation
    for token in tokens:
        token.refresh_from_db()
        assert token.is_revoked()
    assert revoked_tokens(source, "service:a") == before + len(tokens[1:])


def _identity_provider_credentials_admin_form_data(identity_provider, **kwargs):
    """Build the IdentityProviderCredentials admin form data."""
    return {
        "identity_provider": identity_provider.id,
        "client_id": "menshen",
        "client_secret": "",
        "private_key": "",
        "is_active": "on",
    } | kwargs


@pytest.mark.django_db
def test_identity_provider_admin_with_credentials_inline(admin_client):
    """Test creating an identity provider with its credentials using Django admin."""
    response = admin_client.post(
        "/admin/token_exchange/identityprovider/add/",
        {
            "name": "ProConnect",
            "issuer": "https://idp.example.com",
            "credentials-TOTAL_FORMS": "1",
            "credentials-INITIAL_FORMS": "0",
            "credentials-MIN_NUM_FORMS": "0",
            "credentials-MAX_NUM_FORMS": "1000",
            "credentials-0-client_id": "menshen",
            "credentials-0-client_secret": "s3cr3t",
            "credentials-0-private_key": "",
            "credentials-0-is_active": "on",
        },
    )
    assert response.status_code == 302

    credentials = IdentityProviderCredentials.objects.get(identity_provider__name="ProConnect")
    assert credentials.identity_provider.issuer == "https://idp.example.com"
    assert credentials.client_id == "menshen"
    assert credentials.client_secret == "s3cr3t"


@pytest.mark.django_db
def test_identity_provider_credentials_admin_add(admin_client):
    """Test identity provider credentials creation requires a client secret."""
    identity_provider = IdentityProviderFactory.create()
    url = "/admin/token_exchange/identityprovidercredentials/add/"

    response = admin_client.post(
        url, _identity_provider_credentials_admin_form_data(identity_provider)
    )
    assert response.status_code == 200
    assert "client_secret" in response.context["adminform"].form.errors
    assert not IdentityProviderCredentials.objects.exists()

    response = admin_client.post(
        url,
        _identity_provider_credentials_admin_form_data(
            identity_provider, client_secret="s3cr3t", private_key=PRIVATE_KEY
        ),
    )
    assert response.status_code == 302
    credentials = IdentityProviderCredentials.objects.get(identity_provider=identity_provider)
    assert credentials.client_secret == "s3cr3t"
    # The line breaks of the PEM private key are kept
    assert credentials.private_key == PRIVATE_KEY


@pytest.fixture
def view_only_admin_client(client, django_user_model):
    """Return a client logged in as a staff user who can only view identity providers."""
    user = django_user_model.objects.create_user(username="viewer", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(
            codename__in=("view_identityprovider", "view_identityprovidercredentials")
        )
    )
    client.force_login(user)
    return client


@pytest.mark.django_db
@pytest.mark.parametrize("client_fixture", ["admin_client", "view_only_admin_client"])
def test_identity_provider_credentials_admin_secrets_not_rendered(request, client_fixture):
    """Test identity provider credentials secrets are never displayed in the admin."""
    client = request.getfixturevalue(client_fixture)
    credentials = IdentityProviderCredentialsFactory.create(
        client_secret="client-s3cr3t", private_key="private-s3cr3t"
    )

    for url in (
        f"/admin/token_exchange/identityprovidercredentials/{credentials.pk}/change/",
        f"/admin/token_exchange/identityprovider/{credentials.identity_provider.pk}/change/",
    ):
        response = client.get(url)
        assert response.status_code == 200
        content = response.content.decode()
        assert credentials.client_id in content
        assert "client-s3cr3t" not in content
        assert "private-s3cr3t" not in content


@pytest.mark.django_db
def test_identity_provider_credentials_admin_private_key_widget(admin_client):
    """Test the private key is entered in an empty textarea, which keeps its line breaks."""
    credentials = IdentityProviderCredentialsFactory.create(private_key=PRIVATE_KEY)

    response = admin_client.get(
        f"/admin/token_exchange/identityprovidercredentials/{credentials.pk}/change/"
    )
    assert response.status_code == 200
    assert re.search(r'<textarea name="private_key"[^>]*>\s*</textarea>', response.content.decode())


@pytest.mark.django_db
def test_identity_provider_credentials_admin_change(admin_client):
    """Test empty secrets are left unchanged when editing credentials."""
    credentials = IdentityProviderCredentialsFactory.create(
        client_secret="client-s3cr3t", private_key="private-s3cr3t"
    )
    url = f"/admin/token_exchange/identityprovidercredentials/{credentials.pk}/change/"

    response = admin_client.post(
        url,
        _identity_provider_credentials_admin_form_data(
            credentials.identity_provider, client_id="new-client-id"
        ),
    )
    assert response.status_code == 302
    credentials.refresh_from_db()
    assert credentials.client_id == "new-client-id"
    assert credentials.client_secret == "client-s3cr3t"
    assert credentials.private_key == "private-s3cr3t"

    response = admin_client.post(
        url,
        _identity_provider_credentials_admin_form_data(
            credentials.identity_provider, client_id="new-client-id", client_secret="new-s3cr3t"
        ),
    )
    assert response.status_code == 302
    credentials.refresh_from_db()
    assert credentials.client_id == "new-client-id"
    assert credentials.client_secret == "new-s3cr3t"
    assert credentials.private_key == "private-s3cr3t"


@pytest.mark.django_db
def test_identity_provider_credentials_admin_make_inactive(admin_client):
    """Test the identity provider credentials inactivation admin action."""
    credentials = IdentityProviderCredentialsFactory.create()

    response = admin_client.post(
        "/admin/token_exchange/identityprovidercredentials/",
        {"action": "make_inactive", "_selected_action": [credentials.pk]},
    )
    assert response.status_code == 302
    credentials.refresh_from_db()
    assert not credentials.is_active


@pytest.mark.django_db
def test_exchanged_token_admin_identity_fields(admin_client):
    """Test exchanged token identity fields are displayed and searchable in the admin."""
    exchanged_token = ExchangedTokenFactory.create(
        subject_iss="https://idp.example.com", target_sub="target-sub-42"
    )

    response = admin_client.get(
        f"/admin/token_exchange/exchangedtoken/{exchanged_token.pk}/change/"
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert "https://idp.example.com" in content
    assert "target-sub-42" in content

    response = admin_client.get("/admin/token_exchange/exchangedtoken/", {"q": "target-sub-42"})
    assert response.status_code == 200
    assert list(response.context["cl"].queryset) == [exchanged_token]
