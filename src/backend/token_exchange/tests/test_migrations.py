"""Menshen: data migrations tests for the token_exchange application."""

import importlib

import pytest
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured

from token_exchange.factories import (
    ExchangedTokenFactory,
    IdentityProviderFactory,
    ServiceProviderFactory,
)
from token_exchange.models import IdentityProvider, IdentityProviderCredentials, ServiceProvider

pytestmark = pytest.mark.django_db

ISSUER = "https://idp.example.com/realms/menshen"


def create_default_identity_provider():
    """Run the data migration creating the identity provider from the OIDC_* settings."""
    migration = importlib.import_module("token_exchange.migrations.0010_default_identity_provider")
    migration.create_default_identity_provider(apps, None)


@pytest.fixture(autouse=True)
def oidc_settings(settings):
    """Configure the identity provider with the OIDC_* settings."""
    settings.OIDC_OP_URL = ISSUER
    settings.OIDC_RS_CLIENT_ID = "menshen"
    settings.OIDC_RS_CLIENT_SECRET = "client-s3cr3t"
    settings.OIDC_RS_PRIVATE_KEY_STR = "private-s3cr3t"
    return settings


def test_default_identity_provider():
    """Test the identity provider is created with its credentials and linked to the services."""
    services = ServiceProviderFactory.create_batch(2)
    other_identity_provider = IdentityProviderFactory.create()
    other_service = ServiceProviderFactory.create(identity_provider=other_identity_provider)

    create_default_identity_provider()

    identity_provider = IdentityProvider.objects.get(issuer=ISSUER)
    assert identity_provider.name == "idp.example.com"
    credentials = IdentityProviderCredentials.objects.get(identity_provider=identity_provider)
    assert credentials.client_id == "menshen"
    assert credentials.client_secret == "client-s3cr3t"
    assert credentials.private_key == "private-s3cr3t"
    assert credentials.is_active
    for service in services:
        service.refresh_from_db()
        assert service.identity_provider == identity_provider
    # A service already relying on another identity provider is left untouched
    other_service.refresh_from_db()
    assert other_service.identity_provider == other_identity_provider


def test_default_identity_provider_exchanged_tokens_issuer():
    """Test the existing exchanged tokens get the issuer of the identity provider."""
    token = ExchangedTokenFactory.create()
    other_token = ExchangedTokenFactory.create(subject_iss="https://other.example.com")

    create_default_identity_provider()

    token.refresh_from_db()
    assert token.subject_iss == ISSUER
    other_token.refresh_from_db()
    assert other_token.subject_iss == "https://other.example.com"


@pytest.mark.parametrize("setting", ["OIDC_RS_CLIENT_ID", "OIDC_RS_CLIENT_SECRET"])
def test_default_identity_provider_without_credentials(oidc_settings, setting):
    """Test no credentials are created without a client id and secret."""
    setattr(oidc_settings, setting, None)
    service = ServiceProviderFactory.create()

    create_default_identity_provider()

    identity_provider = IdentityProvider.objects.get(issuer=ISSUER)
    assert not IdentityProviderCredentials.objects.exists()
    service.refresh_from_db()
    assert service.identity_provider == identity_provider


def test_default_identity_provider_without_private_key(oidc_settings):
    """Test the credentials are created without a private key when none is configured."""
    oidc_settings.OIDC_RS_PRIVATE_KEY_STR = None
    ServiceProviderFactory.create()

    create_default_identity_provider()

    assert IdentityProviderCredentials.objects.get().private_key == ""


def test_default_identity_provider_without_services():
    """Test no identity provider is created when there is no service to link to it."""
    # Created by the configure_token_exchange autouse fixture
    ServiceProvider.objects.all().delete()

    create_default_identity_provider()

    assert not IdentityProvider.objects.exists()


def test_default_identity_provider_without_issuer(oidc_settings):
    """Test nothing is migrated when no identity provider is configured."""
    oidc_settings.OIDC_OP_URL = None
    service = ServiceProviderFactory.create()
    token = ExchangedTokenFactory.create()

    create_default_identity_provider()

    assert not IdentityProvider.objects.exists()
    service.refresh_from_db()
    assert service.identity_provider is None
    token.refresh_from_db()
    assert token.subject_iss == ""


def test_default_identity_provider_idempotent():
    """Test running the migration again creates nothing new."""
    ServiceProviderFactory.create()

    create_default_identity_provider()
    create_default_identity_provider()

    assert IdentityProvider.objects.count() == 1
    assert IdentityProviderCredentials.objects.count() == 1
    assert ServiceProvider.objects.filter(identity_provider__isnull=True).count() == 0


def test_default_identity_provider_without_encryption_keys(settings):
    """Test the migration fails when the credentials cannot be encrypted."""
    settings.TOKEN_EXCHANGE_IDP_CREDENTIALS_ENCRYPTION_KEYS = None
    ServiceProviderFactory.create()

    with pytest.raises(
        ImproperlyConfigured,
        match=(
            r"^TOKEN_EXCHANGE_IDP_CREDENTIALS_ENCRYPTION_KEYS must be set to store identity "
            r"provider credentials\.$"
        ),
    ):
        create_default_identity_provider()
