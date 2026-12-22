from urllib.parse import urlparse

from django.conf import settings
from django.db import migrations


def create_default_identity_provider(apps, schema_editor):
    """
    Turn the identity provider configured with the OIDC_* settings into data.

    Until now, Menshen relied on a single identity provider: create it with its
    credentials, link the existing service providers to it, and set its issuer on the
    existing exchanged tokens.
    """
    issuer = settings.OIDC_OP_URL
    if not issuer:
        return

    ExchangedToken = apps.get_model("token_exchange", "ExchangedToken")
    ExchangedToken.objects.filter(subject_iss="").update(subject_iss=issuer)

    ServiceProvider = apps.get_model("token_exchange", "ServiceProvider")
    # Nothing to link (e.g. a fresh install)
    if not ServiceProvider.objects.exists():
        return

    IdentityProvider = apps.get_model("token_exchange", "IdentityProvider")
    identity_provider, _ = IdentityProvider.objects.get_or_create(
        # django-lasuite validates the issuer (iss) of the tokens against OIDC_OP_URL
        issuer=issuer,
        defaults={"name": urlparse(issuer).netloc or issuer},
    )

    # The secrets are encrypted with TOKEN_EXCHANGE_IDP_CREDENTIALS_ENCRYPTION_KEYS
    IdentityProviderCredentials = apps.get_model("token_exchange", "IdentityProviderCredentials")
    if (
        settings.OIDC_RS_CLIENT_ID
        and settings.OIDC_RS_CLIENT_SECRET
        and not IdentityProviderCredentials.objects.filter(
            identity_provider=identity_provider, is_active=True
        ).exists()
    ):
        IdentityProviderCredentials.objects.create(
            identity_provider=identity_provider,
            client_id=settings.OIDC_RS_CLIENT_ID,
            client_secret=settings.OIDC_RS_CLIENT_SECRET,
            private_key=settings.OIDC_RS_PRIVATE_KEY_STR or "",
        )

    ServiceProvider.objects.filter(identity_provider__isnull=True).update(
        identity_provider=identity_provider
    )


class Migration(migrations.Migration):

    dependencies = [
        ("token_exchange", "0009_identity_providers"),
    ]

    operations = [
        migrations.RunPython(create_default_identity_provider, migrations.RunPython.noop),
    ]
