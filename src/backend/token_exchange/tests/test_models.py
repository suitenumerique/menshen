"""Menshen: model tests for the token_exchange application."""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import ProtectedError
from django.utils import timezone
from prometheus_client import REGISTRY
from structlog.testing import capture_logs

from token_exchange.enums import AllowedRequestedTokenType, InvalidTokenReason
from token_exchange.factories import (
    ActionScopeFactory,
    ActionScopeGrantFactory,
    ExchangedTokenFactory,
    IdentityProviderCredentialsFactory,
    IdentityProviderFactory,
    ScopeGrantFactory,
    ServiceProviderCredentialsFactory,
    ServiceProviderFactory,
    TokenExchangeActionPermissionFactory,
    TokenExchangeRuleFactory,
)
from token_exchange.fields import EncryptedTextField
from token_exchange.models import (
    ExchangedToken,
    IdentityProvider,
    IdentityProviderCredentials,
    ServiceProvider,
    TokenTypeChoices,
    validate_action_scope_name,
    validate_exchanged_token_duration,
)
from token_exchange.schemas import IntrospectionResponse
from token_exchange.tests.utils import revoked_tokens


@pytest.mark.parametrize("value", ["action:foo", "action:bar"])
def test_validate_action_scope_name(value):
    """Test the validate_action_scope_name utility."""
    assert validate_action_scope_name(value) is None


@pytest.mark.parametrize(
    "value", ["action:", "foo", " action: ", " action:bar", " action:bar  ", " bar  "]
)
def test_validate_action_scope_name_with_invalid_names(value):
    """Test the validate_action_scope_name utility."""
    with pytest.raises(ValidationError, match="Action name must start with 'action:'"):
        validate_action_scope_name(value)


def test_serviceprovider_str():
    """Test the ServiceProvider str method."""
    service = ServiceProvider(name="foo", audience_id="service:foo")
    assert str(service) == "foo"


@pytest.mark.django_db
def test_serviceprovider_save():
    """Test the ServiceProvider save method."""
    service = ServiceProvider(audience_id="service:foo")
    assert service.name == ""
    assert service.audience_id == "service:foo"
    service.save()
    assert service.name == "service:foo"


def test_serviceprovidercredentials_str():
    """Test the ServiceProviderCredentials str method."""
    credentials = ServiceProviderCredentialsFactory.build()
    assert str(credentials) == f"{credentials.service_provider} [is_active:{credentials.is_active}]"


@pytest.mark.parametrize(
    "allowed_origins", [" https://foo.com http://www.bar.com  ", "https://foo.com/action"]
)
def test_serviceprovidercredentials_clean(allowed_origins):
    """Test the ServiceProviderCredentials clean method."""
    credentials = ServiceProviderCredentialsFactory.build(allowed_origins=allowed_origins)
    credentials.clean()


@pytest.mark.parametrize(
    "allowed_origins", [" foo.com http://www.bar.com  ", "ftp://foo.com/action"]
)
def test_serviceprovidercredentials_clean_bad_origins(allowed_origins):
    """Test the ServiceProviderCredentials clean method."""
    credentials = ServiceProviderCredentialsFactory.build(allowed_origins=allowed_origins)
    with pytest.raises(ValidationError):
        credentials.clean()


def test_serviceprovidercredentials_set_client_secret():
    """Test the ServiceProviderCredentials set_client_secret method."""
    credentials = ServiceProviderCredentialsFactory.build(client_secret=None)
    assert credentials.client_secret == ""

    credentials.set_client_secret("foo")
    assert len(credentials.client_secret)
    assert isinstance(credentials.client_secret, str)
    assert credentials.client_secret != "foo"


def test_serviceprovidercredentials_set_client_secret_prevent_overwrite():
    """Test the ServiceProviderCredentials set_client_secret method when already set."""
    credentials = ServiceProviderCredentialsFactory.build(client_secret=None)
    assert credentials.client_secret == ""

    # When calling set_client_secret twice the client secret should NOT change
    credentials.set_client_secret("foo")
    client_secret = credentials.client_secret
    assert client_secret
    credentials.set_client_secret("bar")
    assert credentials.client_secret == client_secret


def test_serviceprovidercredentials_check_client_secret():
    """Test the ServiceProviderCredentials check_client_secret method."""
    credentials = ServiceProviderCredentialsFactory.build(client_secret=None)
    assert credentials.client_secret == ""

    client_secret = "foo"
    credentials.set_client_secret(client_secret)
    assert not credentials.check_client_secret("bar")
    assert credentials.check_client_secret(client_secret)


def test_tokenexchangerule_str():
    """Test the TokenEchangeRule str method."""
    rule = TokenExchangeRuleFactory.build()
    assert str(rule) == f"{rule.source_service} → {rule.target_service}"


def test_tokenexchangerule_default_exchanged_token_duration(settings):
    """Test the default exchanged token duration is taken from settings."""
    settings.TOKEN_EXCHANGE_DEFAULT_EXPIRES_IN = 42
    rule = TokenExchangeRuleFactory.build()
    assert rule.exchanged_token_duration == timedelta(seconds=42)


@pytest.mark.parametrize("seconds", [1, 60, 100])
def test_validate_exchanged_token_duration(settings, seconds):
    """Test exchanged token duration validation with valid durations."""
    settings.TOKEN_EXCHANGE_MAX_EXPIRES_IN = 100
    validate_exchanged_token_duration(timedelta(seconds=seconds))


@pytest.mark.parametrize("seconds", [-1, 0, 101, 3600])
def test_validate_exchanged_token_duration_with_invalid_durations(settings, seconds):
    """Test exchanged token duration validation with invalid durations."""
    settings.TOKEN_EXCHANGE_MAX_EXPIRES_IN = 100
    with pytest.raises(ValidationError):
        validate_exchanged_token_duration(timedelta(seconds=seconds))


def test_tokenexchangerule_full_clean_exceeding_max_duration(settings):
    """Test the TokenExchangeRule model refuses a duration exceeding the max allowed."""
    settings.TOKEN_EXCHANGE_MAX_EXPIRES_IN = 100
    rule = TokenExchangeRuleFactory.build(exchanged_token_duration=timedelta(seconds=101))
    with pytest.raises(ValidationError) as exc_info:
        rule.full_clean(exclude=["source_service", "target_service"])
    assert "exchanged_token_duration" in exc_info.value.message_dict


def test_scopegrant_str():
    """Test the ScopeGrant str method."""
    scope_grant = ScopeGrantFactory.build()
    assert (
        str(scope_grant)
        == f"{scope_grant.source_scope} → {scope_grant.granted_scope} (rule: {scope_grant.rule.id})"
    )


def test_actionscope_str():
    """Test the ActionScope str method."""
    action_scope = ActionScopeFactory.build()
    assert str(action_scope) == action_scope.name


def test_actionscope_save():
    """Test the ActionScope save method."""
    action_scope = ActionScopeFactory.build(name="action:Foo")
    action_scope.save()
    assert action_scope.name == "action:foo"


def test_actionscopegrant_str():
    """Test the ActionScopeGrant str method."""
    grant = ActionScopeGrantFactory.build()
    assert str(grant) == f"{grant.action.name} → {grant.granted_scope} on {grant.target_service}"


def test_tokenexchangeactionpermission_str():
    """Test the TokenExchangeActionPermission str method."""
    permission = TokenExchangeActionPermissionFactory.build()
    assert str(permission) == f"{permission.action.name} in rule {permission.rule.id}"


@pytest.mark.parametrize(
    ("subject_email", "subject_sub", "identity"),
    [
        (None, None, "unknown"),
        ("jane.doe@example.org", None, "jane.doe@example.org"),
        ("jane.doe@example.org", "fbfcce3c-10e9-4225-8a5e-f8b1192bc709", "jane.doe@example.org"),
        (None, "fbfcce3c-10e9-4225-8a5e-f8b1192bc709", "fbfcce3c-10e9-4225-8a5e-f8b1192bc709"),
    ],
)
def test_exchangedtoken_str(subject_email, subject_sub, identity):
    """Test the ExchangedToken str method."""
    token = ExchangedTokenFactory.build(subject_email=subject_email, subject_sub=subject_sub)
    assert str(token) == f"{token.token_type} for {identity} (expires {token.expires_at})"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("subject_email", "subject_sub"),
    [
        ("jane.doe@example.org", ""),
        ("jane.doe@example.org", "fbfcce3c-10e9-4225-8a5e-f8b1192bc709"),
        ("", "fbfcce3c-10e9-4225-8a5e-f8b1192bc709"),
    ],
)
def test_exchangedtoken_save(settings, subject_sub, subject_email):
    """Test the ExchangedToken save method."""
    settings.TOKEN_EXCHANGE_MAX_ACTIVE_TOKENS_PER_USER = None
    source_service = ServiceProviderFactory()
    ExchangedTokenFactory.create_batch(
        4, subject_sub=subject_sub, subject_email=subject_email, source_service=source_service
    )
    token = ExchangedTokenFactory.build(
        subject_sub=subject_sub, subject_email=subject_email, source_service=source_service
    )
    token.save()  # No restriction applies until then

    # we have 5 stored tokens for sub
    assert (
        ExchangedToken.objects.filter(subject_sub=subject_sub, subject_email=subject_email).count()
        == 5
    )

    # Restrict to at least 4 tokens per user
    settings.TOKEN_EXCHANGE_MAX_ACTIVE_TOKENS_PER_USER = 4
    future_oldest = ExchangedToken.objects.filter(
        subject_sub=subject_sub, subject_email=subject_email
    ).order_by("created_at")[2]

    token = ExchangedTokenFactory.build(
        subject_sub=subject_sub, subject_email=subject_email, source_service=source_service
    )
    with capture_logs() as log_events:
        token.save()  # Clean oldest tokens

    # We have 4 token for the user
    qs = ExchangedToken.objects.filter(
        subject_sub=subject_sub, subject_email=subject_email
    ).order_by("created_at")
    assert qs.count() == 4
    assert qs.first() == future_oldest
    assert qs.last() == token
    assert log_events == [
        {
            "event": "token_limit_enforced",
            "log_level": "info",
            "sub": subject_sub,
            "email": subject_email,
            "deleted": 2,
        }
    ]


@pytest.mark.django_db
def test_exchangedtoken_save_no_tokens_restriction_without_email_or_sub(settings):
    """Test the ExchangedToken save method when no restriction applies without sub or email."""
    settings.TOKEN_EXCHANGE_MAX_ACTIVE_TOKENS_PER_USER = None
    source_service = ServiceProviderFactory()
    ExchangedTokenFactory.create_batch(
        4, subject_sub="", subject_email="", source_service=source_service
    )
    token = ExchangedTokenFactory.build(
        subject_sub="", subject_email="", source_service=source_service
    )
    token.save()  # No restriction applies until then

    # we have 5 stored tokens for sub
    assert ExchangedToken.objects.filter().count() == 5

    # Restrict to at least 5 tokens per user
    settings.TOKEN_EXCHANGE_MAX_ACTIVE_TOKENS_PER_USER = 4
    token = ExchangedTokenFactory.build(
        subject_sub="", subject_email="", source_service=source_service
    )
    token.save()

    # we have 6 token
    qs = ExchangedToken.objects.filter(subject_sub="", subject_email="").order_by("created_at")
    assert qs.count() == 6
    assert qs.last() == token


def test_exchangedtoken_is_expired():
    """Test the ExchangedToken is_expired method."""
    token = ExchangedTokenFactory.create()
    assert not token.is_expired()
    token.expires_at = timezone.now() - timedelta(hours=1)
    assert token.is_expired()


def test_exchangedtoken_is_revoked():
    """Test the ExchangedToken is_revoked method."""
    token = ExchangedTokenFactory.create(revoked_at=None)
    assert not token.is_revoked()
    token.revoked_at = timezone.now() - timedelta(hours=1)
    assert token.is_revoked()


def test_exchangedtoken_is_valid():
    """Test the ExchangedToken is_valid method."""
    token = ExchangedTokenFactory.create(
        revoked_at=None, expires_at=timezone.now() + timedelta(days=1)
    )
    assert token.is_valid()
    token.revoked_at = timezone.now()
    assert not token.is_valid()
    token.revoked_at = None
    assert token.is_valid()
    token.expires_at = timezone.now() - timedelta(days=1)
    assert not token.is_valid()
    token.expires_at = timezone.now() + timedelta(days=1)
    assert token.is_valid()
    # A token whose source service does not exist anymore is not valid
    token.source_service = None
    assert not token.is_valid()


def test_exchangedtoken_get_invalid_reason():
    """Test the ExchangedToken get_invalid_reason method."""
    token = ExchangedTokenFactory.create(
        revoked_at=None, expires_at=timezone.now() + timedelta(days=1)
    )
    assert token.get_invalid_reason() is None
    token.expires_at = timezone.now() - timedelta(days=1)
    assert token.get_invalid_reason() == InvalidTokenReason.EXPIRED
    token.revoked_at = timezone.now()
    assert token.get_invalid_reason() == InvalidTokenReason.REVOKED
    token.source_service = None
    assert token.get_invalid_reason() == InvalidTokenReason.SOURCE_SERVICE_DELETED


def test_exchangedtoken_revoke():
    """Test the ExchangedToken revoke method."""
    token = ExchangedTokenFactory.create(revoked_at=None)
    updated_at = token.updated_at

    assert token.revoked_at is None
    assert not token.is_revoked()

    token.revoke()
    assert token.revoked_at
    assert token.is_revoked()
    assert token.updated_at > updated_at

    # If already revoked, the save method should not be called
    revoked_at = token.revoked_at
    updated_at = token.updated_at
    token.save = MagicMock()
    token.revoke()
    token.save.assert_not_called()
    assert token.is_revoked()
    assert token.revoked_at == revoked_at
    assert token.updated_at == updated_at


@pytest.mark.parametrize(
    ("expires_at", "revoked_at"),
    [
        (timezone.now() - timedelta(days=1), None),
        (timezone.now() + timedelta(days=1), timezone.now()),
        (timezone.now() - timedelta(days=1), timezone.now()),
    ],
)
def test_exchangedtoken_to_introspection_response_invalid_token(expires_at, revoked_at):
    """Test the ExchangedToken to_introspection_response method with an invalid token."""
    token = ExchangedTokenFactory.create(expires_at=expires_at, revoked_at=revoked_at)
    assert token.to_introspection_response() == IntrospectionResponse(active=False)


def test_exchangedtoken_to_introspection_response():
    """Test the ExchangedToken to_introspection_response method."""
    token = ExchangedTokenFactory.create(token_type=AllowedRequestedTokenType.ACCESS_TOKEN)
    assert token.to_introspection_response() == IntrospectionResponse(
        active=True,
        scope=token.scope,
        username=token.subject_email or token.subject_sub,
        token_type=AllowedRequestedTokenType.ACCESS_TOKEN,
        exp=int(token.expires_at.timestamp()),
        iat=int(token.created_at.timestamp()),
        sub=token.subject_sub,
        email=token.subject_email,
        aud=token.audiences,
        jti=token.token,
        client_id=token.source_service.audience_id,
    )


def test_exchangedtoken_to_introspection_response_without_source_service():
    """
    Test the ExchangedToken to_introspection_response method without source service.

    A token whose source service does not exist anymore should introspect
    as inactive.

    """
    token = ExchangedTokenFactory.create(
        token_type=AllowedRequestedTokenType.ACCESS_TOKEN, source_service=None
    )
    assert token.to_introspection_response() == IntrospectionResponse(active=False)


def test_exchangedtoken_source_audience_id():
    """Test the ExchangedToken source_audience_id property, empty without source service."""
    token = ExchangedTokenFactory.create()
    assert token.source_audience_id == token.source_service.audience_id

    token = ExchangedTokenFactory.create(source_service=None)
    assert token.source_audience_id == ""


@pytest.mark.parametrize("token_type", [TokenTypeChoices.ACCESS_TOKEN, TokenTypeChoices.JWT])
def test_exchangedtoken_get_jti(token_type):
    """Test the ExchangedToken get_jti private method."""
    token = ExchangedTokenFactory.create(token_type=token_type)
    expected = token.token
    if token_type == TokenTypeChoices.JWT:
        expected = token.subject_token_jti
    assert token._get_jti() == expected


def test_exchangedtoken_actor_token_hashed():
    """Test the ExchangedToken factory stores an HMAC hash of the raw actor token."""
    token = ExchangedTokenFactory.create(raw_actor_token="raw-actor-token")
    assert token.actor_token is not None
    assert len(token.actor_token) == 64
    assert token.actor_token != "raw-actor-token"


def test_exchangedtoken_actor_token_can_be_null():
    """Test the ExchangedToken actor_token field can be null when there is no delegation."""
    token = ExchangedTokenFactory.create(actor_token=None)
    assert token.actor_token is None
    token.refresh_from_db()
    assert token.actor_token is None


@pytest.mark.django_db
@pytest.mark.usefixtures("metrics_enabled")
def test_exchangedtoken_revoke_concurrently_revoked():
    """A token revoked meanwhile (by another request) is not revoked nor counted again."""
    token = ExchangedTokenFactory.create(revoked_at=None, audiences=["service:a"])
    source = token.source_audience_id
    # Another request revokes the same token
    ExchangedToken.objects.get(pk=token.pk).revoke()
    revoked_at = ExchangedToken.objects.get(pk=token.pk).revoked_at
    updates = _exchanged_token_operations("updates")
    revoked = revoked_tokens(source, "service:a")

    # This instance was loaded before the other revocation
    token.revoke()

    assert token.revoked_at == revoked_at
    assert ExchangedToken.objects.get(pk=token.pk).revoked_at == revoked_at
    assert _exchanged_token_operations("updates") == updates
    assert revoked_tokens(source, "service:a") == revoked


def _exchanged_token_operations(operation: str) -> float:
    """Return the number of operations of a kind counted on exchanged tokens."""
    value = REGISTRY.get_sample_value(
        f"django_model_{operation}_total", {"model": "exchanged_token"}
    )
    assert value is not None
    return value


@pytest.mark.django_db
def test_exchangedtoken_operations_metrics():
    """Creating and revoking an exchanged token is counted in the metrics."""
    inserts = _exchanged_token_operations("inserts")
    token = ExchangedTokenFactory.create(revoked_at=None)
    assert _exchanged_token_operations("inserts") == inserts + 1

    updates = _exchanged_token_operations("updates")
    token.revoke()
    assert _exchanged_token_operations("updates") == updates + 1


@pytest.mark.django_db
@pytest.mark.parametrize("with_source_service", [True, False])
@pytest.mark.usefixtures("metrics_enabled")
def test_exchangedtoken_revoke_metrics(with_source_service):
    """Revoking a token is counted once for each of its distinct audiences."""
    source_service = ServiceProviderFactory.create() if with_source_service else None
    source = source_service.audience_id if source_service else ""
    token = ExchangedTokenFactory.create(
        revoked_at=None,
        source_service=source_service,
        audiences=["service:a", "service:b", "service:a"],
    )
    before = {target: revoked_tokens(source, target) for target in ("service:a", "service:b")}

    # The second call does nothing: the token is already revoked
    token.revoke()
    token.revoke()

    for target, count in before.items():
        assert revoked_tokens(source, target) == count + 1


def test_identity_provider_str():
    """Test the IdentityProvider string representation."""
    identity_provider = IdentityProviderFactory.create(name="ProConnect")
    assert str(identity_provider) == "ProConnect"


@pytest.mark.parametrize("field", ["name", "issuer"])
def test_identity_provider_unique_fields(field):
    """Test IdentityProvider name and issuer are unique."""
    identity_provider = IdentityProviderFactory.create()
    with pytest.raises(ValidationError, match="already exists"):
        IdentityProviderFactory.create(**{field: getattr(identity_provider, field)})


def test_identity_provider_issuer_must_be_an_url():
    """Test IdentityProvider issuer should be a valid URL."""
    with pytest.raises(ValidationError, match="Enter a valid URL"):
        IdentityProviderFactory.create(issuer="not-an-url")


def test_identity_provider_credentials_str():
    """Test the IdentityProviderCredentials string representation."""
    credentials = IdentityProviderCredentialsFactory.create(
        identity_provider__name="ProConnect", is_active=False
    )
    assert str(credentials) == "ProConnect [is_active:False]"


@pytest.mark.parametrize("field_name", ["client_secret", "private_key"])
def test_identity_provider_credentials_secrets_encrypted(field_name):
    """Test identity provider credentials secrets are encrypted at rest."""
    field = IdentityProviderCredentials._meta.get_field(field_name)
    assert isinstance(field, EncryptedTextField)


def test_identity_provider_credentials_single_active():
    """Test only one set of credentials can be active per identity provider."""
    credentials = IdentityProviderCredentialsFactory.create()
    identity_provider = credentials.identity_provider

    # Inactive credentials can be added
    IdentityProviderCredentialsFactory.create(identity_provider=identity_provider, is_active=False)

    with pytest.raises(ValidationError, match="Only one set of credentials can be active"):
        IdentityProviderCredentialsFactory.create(identity_provider=identity_provider)

    # Another identity provider may have active credentials
    IdentityProviderCredentialsFactory.create()

    # Rotation: inactivate current credentials before activating new ones
    credentials.is_active = False
    credentials.save()
    IdentityProviderCredentialsFactory.create(identity_provider=identity_provider)
    assert (
        IdentityProviderCredentials.objects.filter(
            identity_provider=identity_provider, is_active=True
        ).count()
        == 1
    )


def test_identity_provider_credentials_deleted_with_identity_provider():
    """Test credentials are deleted along with their identity provider."""
    credentials = IdentityProviderCredentialsFactory.create()
    credentials.identity_provider.delete()
    assert not IdentityProviderCredentials.objects.filter(pk=credentials.pk).exists()


def test_service_provider_identity_provider():
    """Test a ServiceProvider may be linked to an identity provider."""
    assert ServiceProviderFactory.create().identity_provider is None

    identity_provider = IdentityProviderFactory.create()
    service_provider = ServiceProviderFactory.create(identity_provider=identity_provider)
    assert service_provider.identity_provider == identity_provider
    assert list(identity_provider.service_providers.all()) == [service_provider]


def test_service_provider_identity_provider_protected():
    """Test an IdentityProvider used by a service provider cannot be deleted."""
    identity_provider = IdentityProviderFactory.create()
    ServiceProviderFactory.create(identity_provider=identity_provider)

    with pytest.raises(ProtectedError):
        identity_provider.delete()
    assert IdentityProvider.objects.filter(pk=identity_provider.pk).exists()


def test_exchangedtoken_identity_fields_defaults():
    """Test ExchangedToken subject_iss and target_sub are optional."""
    token = ExchangedTokenFactory.create()
    assert token.subject_iss == ""
    assert token.target_sub == ""
    assert not token.rules.exists()


def test_exchangedtoken_rules():
    """Test an ExchangedToken may be linked to the rules it was issued under."""
    token = ExchangedTokenFactory.create(
        subject_iss="https://idp.example.com", target_sub="target-sub"
    )
    rules = [
        TokenExchangeRuleFactory.create(
            source_service=token.source_service,
            target_service__audience_id=f"service:target-{index}",
        )
        for index in range(2)
    ]
    token.rules.set(rules)

    token.refresh_from_db()
    assert token.subject_iss == "https://idp.example.com"
    assert token.target_sub == "target-sub"
    assert set(token.rules.all()) == set(rules)
    assert list(rules[0].exchanged_tokens.all()) == [token]

    # Deleting a rule removes the link only
    rules[0].delete()
    assert list(token.rules.all()) == [rules[1]]
    assert ExchangedToken.objects.filter(pk=token.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("field_name", ["subject_iss", "target_sub"])
def test_exchangedtoken_identity_fields_database_default(field_name):
    """
    Test the identity fields have a database default, so that a previous version not
    setting them can still save exchanged tokens (rolling deployments).
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = %s AND column_name = %s",
            [ExchangedToken._meta.db_table, field_name],
        )
        assert cursor.fetchone() == ("''::character varying",)
