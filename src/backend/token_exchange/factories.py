"""Menshen: factories for the token_exchange application."""

from datetime import UTC

import factory.fuzzy
from django.conf import settings
from faker import Faker

from token_exchange.enums import AllowedRequestedTokenType
from token_exchange.schemas import MenshenJWTGrantClaim
from token_exchange.services.token import TokenGenerator
from token_exchange.utils import hash_token

from . import models

fake = Faker()


class ExchangedTokenFactory(factory.django.DjangoModelFactory):
    """A factory to create ExchangedToken instances for testing."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.ExchangedToken

    class Params:  # noqa: D106
        # Raw token value: only its HMAC hash is stored in the token field.
        # Pass raw_token=<value> to control the presented token in tests.
        raw_token = factory.LazyFunction(TokenGenerator.generate_opaque_token)
        # Raw actor token value: only its HMAC hash is stored in the
        # actor_token field. Pass raw_actor_token=<value> to control it in
        # tests, or actor_token=None for no delegation.
        raw_actor_token = factory.LazyFunction(lambda: str(fake.uuid4()))

    token = factory.LazyAttribute(lambda o: hash_token(o.raw_token))
    actor_token = factory.LazyAttribute(lambda o: hash_token(o.raw_actor_token))
    token_type = factory.fuzzy.FuzzyChoice(models.TokenTypeChoices.values)
    jwt_kid = ""
    subject_sub = factory.LazyFunction(fake.uuid4)
    subject_email = factory.LazyFunction(fake.email)
    audiences = factory.LazyFunction(lambda: [fake.domain_word() for _ in range(3)])
    scope = "openid email profile"
    grants = None
    expires_at = factory.LazyFunction(
        lambda: fake.date_time_between(start_date="+1d", end_date="+30d", tzinfo=UTC)
    )
    subject_token_jti = factory.LazyFunction(fake.uuid4)
    subject_token_scope = "openid email profile"  # noqa: S105
    # With `.build()`, the related service provider is built but not saved, so
    # saving the token fails: pass a saved `source_service` when using `.build()`.
    source_service = factory.SubFactory("token_exchange.factories.ServiceProviderFactory")


class ExpiredExchangedTokenFactory(ExchangedTokenFactory):
    """A factory to create expired ExchangedToken instances for testing."""

    expires_at = factory.LazyFunction(
        lambda: fake.date_time_between(start_date="-30d", end_date="-1d", tzinfo=UTC)
    )


class JWTExchangedTokenFactory(ExchangedTokenFactory):
    """A factory to create JWT ExchangedToken instances for testing."""

    class Params:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        # Raw JWT value: only its HMAC hash is stored in the token field.
        # Pass raw_token=<jwt> to control the presented token in tests.
        raw_token = factory.LazyFunction(lambda: "")

    token = factory.LazyAttribute(
        lambda o: hash_token(
            o.raw_token
            or TokenGenerator.generate_jwt(
                sub=o.subject_sub,
                email=o.subject_email,
                audiences=o.audiences,
                scope="openid target:read target:write",
                expires_in=3600,
                kid=settings.TOKEN_EXCHANGE_JWT_CURRENT_KID,
                grants=[
                    MenshenJWTGrantClaim(
                        audience_id=o.audiences[0],
                        scope="target:read",
                        throttle=None,
                    ),
                    MenshenJWTGrantClaim(
                        audience_id=o.audiences[0],
                        scope="target:write",
                        throttle=None,
                    ),
                ],
                client_id=o.audiences[0],
            )
        )
    )
    token_type = AllowedRequestedTokenType.JWT
    subject_sub = "ef7d37b4-080c-4df7-b0f8-3560dc7138aa"
    subject_email = "jane.doe@example.org"
    audiences = ["service:target"]


class IdentityProviderFactory(factory.django.DjangoModelFactory):
    """Create an IdentityProvider service providers rely on."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.IdentityProvider

    name = factory.Sequence(lambda n: f"Identity provider {n}")
    issuer = factory.Sequence(lambda n: f"https://idp{n}.example.com")


class IdentityProviderCredentialsFactory(factory.django.DjangoModelFactory):
    """Allow Menshen to authenticate against an identity provider."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.IdentityProviderCredentials

    identity_provider = factory.SubFactory(IdentityProviderFactory)
    client_id = factory.LazyFunction(fake.uuid4)
    client_secret = factory.LazyFunction(fake.uuid4)
    private_key = ""
    is_active = True


class ServiceProviderFactory(factory.django.DjangoModelFactory):
    """Create a ServiceProvider that will query token exchange endpoint."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.ServiceProvider

    name = factory.LazyFunction(fake.uuid4)
    audience_id = factory.Sequence(lambda n: f"service-{n}")
    identity_provider = None


class ServiceProviderCredentialsFactory(factory.django.DjangoModelFactory):
    """Allow a ServiceProvider to authenticate against the token exchange endpoint."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.ServiceProviderCredentials

    service_provider = factory.SubFactory("token_exchange.factories.ServiceProviderFactory")
    client_id = factory.LazyFunction(fake.uuid4)

    @factory.post_generation
    def client_secret(
        obj: models.ServiceProviderCredentials,  # noqa: N805
        create: bool,
        extracted: str,
        **kwargs,
    ):
        """Set the client secret from a random uuid4 or a provided secret."""
        if not create:
            return
        raw_secret = extracted or fake.uuid4()
        obj.set_client_secret(raw_secret, save=True)


class TokenExchangeRuleFactory(factory.django.DjangoModelFactory):
    """Factory for creating TokenExchangeRule instances."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.TokenExchangeRule

    source_service = factory.SubFactory("token_exchange.factories.ServiceProviderFactory")
    target_service = factory.SubFactory("token_exchange.factories.ServiceProviderFactory")
    is_active = True


class ScopeGrantFactory(factory.django.DjangoModelFactory):
    """Factory for creating ScopeGrant instances."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.ScopeGrant

    rule = factory.SubFactory(TokenExchangeRuleFactory)
    source_scope = factory.LazyFunction(fake.word)
    granted_scope = factory.LazyFunction(fake.word)
    throttle_rate = ""


class ActionScopeFactory(factory.django.DjangoModelFactory):
    """Factory for creating ActionScope instances."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.ActionScope

    name = factory.Sequence(lambda n: f"action_{n}")
    description = factory.LazyFunction(fake.sentence)


class ActionScopeGrantFactory(factory.django.DjangoModelFactory):
    """Factory for creating ActionScopeGrant instances."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.ActionScopeGrant

    action = factory.SubFactory(ActionScopeFactory)
    target_service = factory.SubFactory("token_exchange.factories.ServiceProviderFactory")
    granted_scope = factory.LazyFunction(fake.word)
    throttle_rate = ""


class TokenExchangeActionPermissionFactory(factory.django.DjangoModelFactory):
    """Factory for creating TokenExchangeActionPermission instances."""

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        model = models.TokenExchangeActionPermission

    rule = factory.SubFactory(TokenExchangeRuleFactory)
    action = factory.SubFactory(ActionScopeFactory)
    required_source_scope = ""
