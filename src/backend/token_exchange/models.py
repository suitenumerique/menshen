"""Menshen: models for the token_exchange application."""

import datetime
import re
import uuid

import structlog
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import models, transaction
from django.db.models import JSONField
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_prometheus.models import ExportModelOperationsMixin

from .enums import InvalidTokenReason, TokenExchangeTokenTypeHint, TokenType
from .fields import EncryptedTextField
from .metrics import count_revoked
from .schemas import IntrospectionResponse

logger = structlog.get_logger(__name__)


def validate_action_scope_name(value: str) -> None:
    """Ensure action name starts with 'action:'."""
    if not re.match(r"^action:\S+$", value):
        raise ValidationError(_("Action name must start with 'action:'"))


def get_default_exchanged_token_duration() -> datetime.timedelta:
    """Return the default exchanged token duration from settings."""
    return datetime.timedelta(seconds=settings.TOKEN_EXCHANGE_DEFAULT_EXPIRES_IN)


def validate_exchanged_token_duration(value: datetime.timedelta) -> None:
    """Ensure the exchanged token duration is positive and below the maximum allowed."""
    max_duration = datetime.timedelta(seconds=settings.TOKEN_EXCHANGE_MAX_EXPIRES_IN)
    if value <= datetime.timedelta(0):
        raise ValidationError(_("Exchanged token duration must be positive."))
    if value > max_duration:
        raise ValidationError(
            _("Exchanged token duration must not exceed %(max)s."),
            params={"max": max_duration},
        )


class TokenTypeChoices(models.TextChoices):
    """Token type choices for RFC 8693."""

    ACCESS_TOKEN = TokenType.ACCESS_TOKEN, _("Access Token")
    JWT = TokenType.JWT, _("JWT")


# Mapping between token type hint and token type choices
TOKEN_TYPE_HINT_CHOICES_MAPPING = {
    TokenExchangeTokenTypeHint.ACCESS_TOKEN: TokenTypeChoices.ACCESS_TOKEN,
    TokenExchangeTokenTypeHint.REFRESH_TOKEN: None,
    TokenExchangeTokenTypeHint.JWT: TokenTypeChoices.JWT,
}


class BaseModel(models.Model):
    """
    Serves as an abstract base model for other models, ensuring that records are validated
    before saving as Django doesn't do it by default.

    Includes fields common to all models: a UUID primary key and creation/update timestamps.
    """

    id = models.UUIDField(
        verbose_name=_("id"),
        help_text=_("primary key for the record as UUID"),
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    created_at = models.DateTimeField(
        verbose_name=_("created at"),
        help_text=_("date and time at which a record was created"),
        auto_now_add=True,
        editable=False,
    )
    updated_at = models.DateTimeField(
        verbose_name=_("updated at"),
        help_text=_("date and time at which a record was last updated"),
        auto_now=True,
        editable=False,
    )

    class Meta:  # noqa: D106
        abstract = True

    def save(self, *args, **kwargs) -> None:
        """Call `full_clean` before saving."""
        self.full_clean()
        super().save(*args, **kwargs)


class IdentityProvider(BaseModel):
    """
    Represents an identity provider (OpenID Connect provider) service providers rely on.

    Service providers relying on different identity providers may know the same user
    with different subject identifiers (sub).
    """

    name = models.CharField(_("name"), max_length=255, unique=True)
    issuer = models.URLField(
        _("issuer"),
        max_length=255,
        unique=True,
        help_text=_("The identity provider issuer identifier (iss)"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_identity_provider"
        verbose_name = _("identity provider")
        verbose_name_plural = _("identity providers")

    def __str__(self) -> str:
        return self.name


class IdentityProviderCredentials(BaseModel):
    """
    Credentials used by Menshen to authenticate against an identity provider.

    As those secrets are sent to the identity provider, they are encrypted (not hashed)
    in the database. Only one set of credentials can be active per identity provider.
    """

    identity_provider = models.ForeignKey(
        IdentityProvider,
        on_delete=models.CASCADE,
        related_name="credentials",
        verbose_name=_("Identity Provider"),
    )
    client_id = models.CharField(
        max_length=255,
        verbose_name=_("Client ID"),
    )
    client_secret = EncryptedTextField(
        verbose_name=_("Client secret"),
    )
    private_key = EncryptedTextField(
        blank=True,
        default="",
        verbose_name=_("Private key"),
        help_text=_("Private key used to decrypt JWT introspection responses (PEM)"),
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name=_("Is Active"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_identity_provider_credentials"
        verbose_name = _("identity provider credentials")
        verbose_name_plural = _("identity providers credentials")
        constraints = [
            models.UniqueConstraint(
                fields=["identity_provider"],
                condition=models.Q(is_active=True),
                name="unique_active_identity_provider_credentials",
                violation_error_message=_(
                    "Only one set of credentials can be active per identity provider."
                ),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.identity_provider} [is_active:{self.is_active}]"


class ServiceProvider(BaseModel):
    """Represents a service provider that will consume our information."""

    name = models.CharField(_("name"), max_length=256, unique=True)
    audience_id = models.CharField(_("audience id"), max_length=256, unique=True, db_index=True)
    identity_provider = models.ForeignKey(
        IdentityProvider,
        on_delete=models.PROTECT,
        related_name="service_providers",
        null=True,
        blank=True,
        verbose_name=_("Identity Provider"),
        help_text=_("The identity provider used to authenticate this service users"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_service_provider"
        verbose_name = _("service provider")
        verbose_name_plural = _("service providers")

    def __init__(self, *args, **kwargs) -> None:
        """Add extra instance attribute for user-like compatibility."""
        super().__init__(*args, **kwargs)
        self.is_authenticated: bool = False

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        """Enforce name (even if ugly) from the `audience_id` field."""
        if not self.name:
            self.name = self.audience_id  # ok, same length
        super().save(*args, **kwargs)


class ServiceProviderCredentials(BaseModel):
    """Allow to define credentials for a Service Provider."""

    service_provider = models.ForeignKey(
        ServiceProvider,
        on_delete=models.CASCADE,
        related_name="token_exchange_credentials",
        null=False,
    )
    client_id = models.CharField(
        max_length=255,
        unique=True,
        db_index=True,
        verbose_name=_("Client ID"),
    )
    client_secret = models.CharField(  # Should be hashed
        max_length=255,
        verbose_name=_("Client secret"),
        editable=False,
    )
    allowed_origins = models.TextField(
        blank=True,
        help_text=_("Allowed origins list to enable CORS, space separated"),
        default="",
    )
    is_active = models.BooleanField(
        default=True,
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_service_provider_credentials"
        verbose_name = _("service provider credentials")
        verbose_name_plural = _("service providers credentials")

    def __str__(self) -> str:
        return f"{self.service_provider} [is_active:{self.is_active}]"

    def clean(self) -> None:
        """Validate allowed origins URLs."""
        super().clean()

        if allowed_origins := self.allowed_origins.strip().split():
            validator = URLValidator(schemes=settings.TOKEN_EXCHANGE_ALLOWED_SCHEMES)
            for url in allowed_origins:
                validator(url)

    def set_client_secret(self, raw_secret: str, save: bool = False) -> None:
        """Set encrypted client_secret from a raw secret."""
        if self.client_secret:
            return
        self.client_secret = make_password(raw_secret)
        if save:
            self.save(update_fields=["client_secret"])

    def check_client_secret(self, raw_secret) -> bool:
        """Check given raw secret against encoded client secret."""
        return check_password(raw_secret, self.client_secret)


class TokenExchangeRule(BaseModel):
    """
    Defines a token exchange rule from one service provider to another.

    This model represents the authorization for a source service to exchange
    tokens for accessing a target service.
    """

    source_service = models.ForeignKey(
        ServiceProvider,
        related_name="exchange_out",
        on_delete=models.CASCADE,
        verbose_name=_("Source Service"),
        help_text=_("Service provider initiating the token exchange"),
    )
    target_service = models.ForeignKey(
        ServiceProvider,
        related_name="exchange_in",
        on_delete=models.CASCADE,
        verbose_name=_("Target Service"),
        help_text=_("Service provider receiving the exchanged token"),
    )
    exchanged_token_duration = models.DurationField(
        blank=True,
        default=get_default_exchanged_token_duration,
        validators=[validate_exchanged_token_duration],
        help_text=_("Duration of the generated token"),
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name=_("Is Active"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        unique_together = ("source_service", "target_service")
        db_table = "menshen_tx_rule"
        verbose_name = _("Token Exchange Rule")
        verbose_name_plural = _("Token Exchange Rules")

    def __str__(self) -> str:
        return f"{self.source_service} → {self.target_service}"


class ScopeGrant(BaseModel):
    """
    Defines a scope grant within a token exchange rule.

    Maps a source scope to a granted scope on the target service,
    with optional throttling constraints. Can perform downscoping
    (reducing privileges) or upscoping (elevating privileges)
    depending on the configuration.
    """

    rule = models.ForeignKey(
        TokenExchangeRule,
        on_delete=models.CASCADE,
        related_name="scope_grants",
        verbose_name=_("Exchange Rule"),
    )
    source_scope = models.CharField(
        max_length=255,
        verbose_name=_("Source Scope"),
        help_text=_("Scope from the source token"),
    )
    granted_scope = models.CharField(
        max_length=255,
        verbose_name=_("Granted Scope"),
        help_text=_("Scope granted on the target service"),
    )
    throttle_rate = models.CharField(
        blank=True,
        max_length=255,
        verbose_name=_("Throttle Rate"),
        help_text=_("Optional throttle rate (e.g., '5/h', '100/day')"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_tx_scope_grant"
        verbose_name = _("Scope Grant")
        verbose_name_plural = _("Scope Grants")
        unique_together = ("rule", "source_scope", "granted_scope")

    def __str__(self) -> str:
        return f"{self.source_scope} → {self.granted_scope} (rule: {self.rule.id})"


class ActionScope(BaseModel):
    """
    Defines an action scope that can grant access to multiple services.

    An action scope is a special scope that, when requested, can grant
    access to specific scopes on different target services.
    """

    name = models.CharField(
        max_length=255,
        unique=True,
        validators=[validate_action_scope_name],
        verbose_name=_("Action Name"),
        help_text=_("Unique identifier for this action scope, starts with 'action:'"),
    )
    description = models.TextField(
        blank=True,
        verbose_name=_("Description"),
        help_text=_("Human-readable description of this action"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_tx_action_scope"
        verbose_name = _("Action Scope")
        verbose_name_plural = _("Action Scopes")

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs) -> None:
        """Ensure the action name is stored in lowercase."""
        if self.name:
            self.name = self.name.lower()
        super().save(*args, **kwargs)


class ActionScopeGrant(BaseModel):
    """
    Defines a scope grant for an action on a specific target service.

    This model maps an action to specific scopes on a target service,
    with optional throttling constraints.
    """

    action = models.ForeignKey(
        ActionScope,
        on_delete=models.CASCADE,
        related_name="grants",
        verbose_name=_("Action Scope"),
    )
    target_service = models.ForeignKey(
        ServiceProvider,
        on_delete=models.CASCADE,
        related_name="action_grants",
        verbose_name=_("Target Service"),
    )
    granted_scope = models.CharField(
        max_length=255,
        verbose_name=_("Granted Scope"),
        help_text=_("Scope granted on the target service when action is used"),
    )
    throttle_rate = models.CharField(
        blank=True,
        max_length=255,
        verbose_name=_("Throttle Rate"),
        help_text=_("Optional throttle rate (e.g., '5/h', '100/day')"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_tx_action_scope_grant"
        verbose_name = _("Action Scope Grant")
        verbose_name_plural = _("Action Scope Grants")
        unique_together = ("action", "target_service", "granted_scope")

    def __str__(self) -> str:
        return f"{self.action.name} → {self.granted_scope} on {self.target_service}"


class TokenExchangeActionPermission(BaseModel):
    """
    Defines permissions for using an action within a token exchange rule.

    This model specifies which actions can be used within a token exchange
    and what source scopes are required to use them.
    """

    rule = models.ForeignKey(
        TokenExchangeRule,
        on_delete=models.CASCADE,
        related_name="action_permissions",
        verbose_name=_("Exchange Rule"),
    )
    action = models.ForeignKey(
        ActionScope,
        on_delete=models.CASCADE,
        related_name="permissions",
        verbose_name=_("Action Scope"),
    )
    required_source_scope = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Required Source Scope"),
        help_text=_("Scope required in source token to use this action (empty = no requirement)"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_tx_action_permission"
        verbose_name = _("Token Exchange Action Permission")
        verbose_name_plural = _("Token Exchange Action Permissions")
        unique_together = ("rule", "action")

    def __str__(self) -> str:
        return f"{self.action.name} in rule {self.rule.id}"


class ExchangedToken(ExportModelOperationsMixin("exchanged_token"), BaseModel):
    """
    Model representing an exchanged token according to RFC 8693.

    This model stores tokens that have been exchanged from an external SSO
    via the token exchange endpoint. It supports both opaque tokens and
    signed JWT tokens with key rotation.
    """

    token = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        verbose_name=_("Token"),
        help_text=_("HMAC-SHA256 hash of the actual token string (opaque or JWT)"),
    )
    token_type = models.CharField(
        max_length=50,
        choices=TokenTypeChoices.choices,
        default=TokenTypeChoices.ACCESS_TOKEN,
        verbose_name=_("Token Type"),
        help_text=_("The type of token as per RFC 8693"),
    )
    jwt_kid = models.CharField(
        max_length=255,
        blank=True,
        db_index=True,
        verbose_name=_("JWT Key ID"),
        help_text=_("The key ID used to sign the JWT token"),
    )
    subject_sub = models.CharField(
        max_length=255,
        blank=True,
        db_index=True,
        verbose_name=_("Subject Sub"),
        help_text=_("The subject identifier (sub) from the introspection"),
    )
    subject_email = models.EmailField(
        max_length=255,
        blank=True,
        db_index=True,
        verbose_name=_("Subject Email"),
        help_text=_("The subject email from the introspection"),
    )
    subject_iss = models.CharField(
        max_length=255,
        blank=True,
        default="",
        # Also a database default: the previous version does not set it (rolling deployments)
        db_default="",
        verbose_name=_("Subject Issuer"),
        help_text=_("The issuer (iss) of the subject token"),
    )
    target_sub = models.CharField(
        max_length=255,
        blank=True,
        default="",
        # Also a database default: the previous version does not set it (rolling deployments)
        db_default="",
        db_index=True,
        verbose_name=_("Target Sub"),
        help_text=_("The subject identifier (sub) for the target services identity provider"),
    )
    audiences = ArrayField(
        models.CharField(max_length=255),
        default=list,
        verbose_name=_("Audiences"),
        help_text=_("The audiences for this token (RFC 8693 supports multiple)"),
    )
    scope = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Scope"),
        help_text=_("Space-separated scopes for this token"),
    )
    grants = JSONField(
        null=True,
        blank=True,
        default=list,
        verbose_name=_("Grants"),
        help_text=_("List of grant objects with scope and throttling information"),
    )
    expires_at = models.DateTimeField(
        db_index=True,
        verbose_name=_("Expires At"),
        help_text=_("When this token expires"),
    )
    revoked_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_("Revoked At"),
        help_text=_("When this token was revoked (null if not revoked)"),
    )
    # null is intentional (DJ001 exception): NULL means "no actor token" and
    # is distinguished from a stored 64-char HMAC hash of a presented token.
    actor_token = models.CharField(  # noqa: DJ001
        max_length=64,
        blank=True,
        null=True,
        default=None,
        verbose_name=_("Actor Token"),
        help_text=_("HMAC-SHA256 hash of the actor token for delegation (RFC 8693)"),
    )
    may_act = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_("May Act"),
        help_text=_("The may_act claim for delegation (RFC 8693)"),
    )
    subject_token_jti = models.CharField(
        max_length=255,
        db_index=True,
        blank=True,  # Opaque access tokens have no jti field in introspection response
        verbose_name=_("Subject Token JTI"),
        help_text=_("The JTI of the original SSO token for traceability"),
    )
    subject_token_scope = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Subject Token Scope"),
        help_text=_("The original scopes from the SSO token"),
    )
    source_service = models.ForeignKey(
        ServiceProvider,
        on_delete=models.SET_NULL,
        related_name="exchanged_tokens",
        null=True,
        blank=True,
        verbose_name=_("Source Service"),
        help_text=_("The service provider that requested the token exchange"),
    )
    rules = models.ManyToManyField(
        TokenExchangeRule,
        blank=True,
        related_name="exchanged_tokens",
        db_table="menshen_tx_exchanged_token_rules",
        verbose_name=_("Rules"),
        help_text=_("The token exchange rules this token was issued under"),
    )

    class Meta:  # noqa: D106  # ty: ignore[invalid-attribute-override]
        db_table = "menshen_tx_exchanged_token"
        ordering = ["-created_at"]
        verbose_name = _("Exchanged Token")
        verbose_name_plural = _("Exchanged Tokens")
        indexes = [
            models.Index(fields=["subject_sub", "created_at"]),
            models.Index(fields=["subject_email", "created_at"]),
            models.Index(fields=["expires_at", "revoked_at"]),
        ]

    def __str__(self) -> str:
        identity = self.subject_email or self.subject_sub or "unknown"
        return f"{self.token_type} for {identity} (expires {self.expires_at})"

    def save(self, *args, **kwargs) -> None:
        """
        Override save to enforce token limit per user when creating a new token.

        This ensures that both tokens created through the view and tokens created
        directly in tests/fixtures will respect the per-user limit.
        """
        is_new = self._state.adding
        super().save(*args, **kwargs)

        if not is_new:
            return

        # Enforce token limit after creation to ensure created_at is set
        max_tokens = getattr(settings, "TOKEN_EXCHANGE_MAX_ACTIVE_TOKENS_PER_USER", None)
        if max_tokens is None:
            return

        # Filter by subject_sub or subject_email
        if self.subject_sub:
            active_tokens_qs = ExchangedToken.objects.filter(
                subject_sub=self.subject_sub,
                expires_at__gt=timezone.now(),
                revoked_at__isnull=True,
            )
        elif self.subject_email:
            active_tokens_qs = ExchangedToken.objects.filter(
                subject_email=self.subject_email,
                expires_at__gt=timezone.now(),
                revoked_at__isnull=True,
            )
        else:
            # No identity to group by
            return

        active_tokens_qs = active_tokens_qs.order_by("created_at")

        # Did we reach allowed user tokens limit?
        active_tokens_count = active_tokens_qs.count()
        if active_tokens_count <= max_tokens:
            return  # Not yet

        # Number to delete
        to_delete = active_tokens_count - max_tokens
        ExchangedToken.objects.filter(id__in=[t.id for t in active_tokens_qs[:to_delete]]).delete()
        logger.info(
            "token_limit_enforced",
            sub=self.subject_sub,
            email=self.subject_email,
            deleted=to_delete,
        )

    @property
    def source_audience_id(self) -> str:
        """Return the audience id of the source service, empty when it was deleted."""
        return self.source_service.audience_id if self.source_service else ""

    def is_expired(self) -> bool:
        """Check if the token has expired."""
        return timezone.now() >= self.expires_at

    def is_revoked(self) -> bool:
        """Check if the token has been revoked."""
        return self.revoked_at is not None

    def is_valid(self) -> bool:
        """
        Check if the token is valid.

        A token is valid if its source service still exists (i.e. has not been
        deleted), if it is not expired and if it has not been revoked.
        """
        return self.get_invalid_reason() is None

    def get_invalid_reason(self) -> InvalidTokenReason | None:
        """Return why this token is not valid, or None if it is valid."""
        if self.source_service is None:
            return InvalidTokenReason.SOURCE_SERVICE_DELETED
        if self.is_revoked():
            return InvalidTokenReason.REVOKED
        if self.is_expired():
            return InvalidTokenReason.EXPIRED
        return None

    def revoke(self) -> None:
        """Revoke this token, and count it in the metrics."""
        if self.is_revoked():
            return

        with transaction.atomic():
            # Lock the row: a concurrent revocation waits for this one to be
            # committed, then finds the token already revoked.
            revoked_at = (
                ExchangedToken.objects.select_for_update()
                .values_list("revoked_at", flat=True)
                .get(pk=self.pk)
            )
            if revoked_at is not None:
                self.revoked_at = revoked_at
                return

            self.revoked_at = timezone.now()
            self.save(update_fields=["revoked_at", "updated_at"])

        count_revoked(self)

    def to_introspection_response(self) -> IntrospectionResponse:
        """
        Convert this token to an RFC 7662 introspection response.

        Returns:
            dict: The introspection response payload

        """
        if not self.is_valid():
            return IntrospectionResponse(active=False)

        return IntrospectionResponse(
            active=True,
            scope=self.scope,
            username=self.subject_email or self.subject_sub,
            token_type=TokenType(self.token_type),
            exp=int(self.expires_at.timestamp()),
            iat=int(self.created_at.timestamp()),
            sub=self.subject_sub,
            email=self.subject_email,
            aud=self.audiences,
            jti=self._get_jti(),
            client_id=self.source_service.audience_id,  # ty: ignore
        )

    def _get_jti(self) -> str:
        """Extract or generate a JTI for this token."""
        if self.token_type == TokenTypeChoices.JWT:
            # For JWT tokens, we could extract the jti from the token itself
            # For now, we use a stable identifier
            return self.subject_token_jti
        # For opaque tokens, use the token hash as identifier (stable and unique)
        return self.token
