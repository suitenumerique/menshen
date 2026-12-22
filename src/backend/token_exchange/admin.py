"""Menshen: admin configuration for the token_exchange application."""

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.options import BaseModelAdmin
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _

from .models import (
    ActionScope,
    ActionScopeGrant,
    ExchangedToken,
    IdentityProvider,
    IdentityProviderCredentials,
    ScopeGrant,
    ServiceProvider,
    ServiceProviderCredentials,
    TokenExchangeActionPermission,
    TokenExchangeRule,
)
from .utils import generate_client_secret, hash_token

STR_MAX_DISPLAY_LENGTH: int = 50


class WriteOnlyTextarea(forms.Textarea):
    """
    A textarea that never renders its value back, for multiline secrets.

    Unlike a password input, it keeps the line breaks (e.g. of a PEM private key).
    """

    def format_value(self, value):
        """Never render the value."""
        return


class IdentityProviderCredentialsForm(forms.ModelForm):
    """
    Identity provider credentials form.

    Secrets are write-only: they are never rendered back, and are left unchanged when
    submitted empty while editing existing credentials.
    """

    secret_fields: tuple[str, ...] = ("client_secret", "private_key")

    client_secret = forms.CharField(
        label=_("Client secret"),
        required=False,
        widget=forms.PasswordInput(render_value=False),
    )
    private_key = forms.CharField(
        label=_("Private key"),
        required=False,
        widget=WriteOnlyTextarea,
        help_text=_("Private key used to decrypt JWT introspection responses (PEM)"),
    )

    class Meta:  # noqa: D106
        model = IdentityProviderCredentials
        fields = ("identity_provider", "client_id", "client_secret", "private_key", "is_active")

    def clean_client_secret(self) -> str:
        """Require a client secret when creating credentials."""
        value = self.cleaned_data.get("client_secret", "")
        if not value and self._is_creation:
            raise forms.ValidationError(_("This field is required."))
        return value

    @property
    def _is_creation(self) -> bool:
        """Whether the form creates new credentials (pk has a default, hence is always set)."""
        return self.instance._state.adding  # noqa: SLF001

    def clean(self) -> dict:
        """Keep stored secrets when they are submitted empty."""
        cleaned_data = super().clean()
        if not self._is_creation:
            for field in self.secret_fields:
                if not cleaned_data.get(field):
                    cleaned_data[field] = getattr(self.instance, field)
        return cleaned_data


class IdentityProviderCredentialsSecretsMixin(BaseModelAdmin):
    """
    Hide the identity provider credentials secrets from users who cannot change them.

    Django displays read-only fields from the model instance, hence decrypted.
    """

    def get_fields(self, request, obj=None):
        """Remove the secret fields for users without the change permission."""
        fields = super().get_fields(request, obj)
        if self.has_change_permission(request, obj):
            return fields
        return [
            field for field in fields if field not in IdentityProviderCredentialsForm.secret_fields
        ]


class IdentityProviderCredentialsInline(
    IdentityProviderCredentialsSecretsMixin, admin.TabularInline
):
    """Inline admin for IdentityProviderCredentials."""

    model = IdentityProviderCredentials
    form = IdentityProviderCredentialsForm
    extra = 0
    fields = ["client_id", "client_secret", "private_key", "is_active"]


@admin.register(IdentityProvider)
class IdentityProviderAdmin(admin.ModelAdmin):
    """Admin interface for identity providers."""

    list_display = ("name", "issuer", "created_at", "updated_at")
    search_fields = ("name", "issuer")
    readonly_fields = ("created_at", "updated_at")
    inlines = [IdentityProviderCredentialsInline]


@admin.register(IdentityProviderCredentials)
class IdentityProviderCredentialsAdmin(IdentityProviderCredentialsSecretsMixin, admin.ModelAdmin):
    """Admin interface for identity providers credentials."""

    form = IdentityProviderCredentialsForm
    list_display = ("client_id", "identity_provider", "is_active", "created_at")
    list_filter = ("is_active", "identity_provider")
    search_fields = ("client_id", "identity_provider__name", "identity_provider__issuer")
    readonly_fields = ("created_at", "updated_at")
    actions = ("make_inactive",)

    @admin.action(description=_("Inactivate selected identity provider credentials"))
    def make_inactive(self, request, queryset):
        """Inactivate selected credentials."""
        queryset.update(is_active=False)


@admin.register(ServiceProvider)
class ServiceProviderAdmin(admin.ModelAdmin):
    """Admin interface for service providers."""

    list_display = (
        "name",
        "audience_id",
        "identity_provider",
        "created_at",
        "updated_at",
    )
    list_filter = ("identity_provider",)
    search_fields = ("name", "audience_id")
    readonly_fields = ("created_at", "updated_at")


@admin.register(ServiceProviderCredentials)
class ServiceProviderCredentialsAdmin(admin.ModelAdmin):
    """Admin interface for service providers."""

    list_display = ("client_id", "service_provider", "allowed_origins", "is_active")
    list_filter = ("is_active", "service_provider")
    readonly_fields = ("client_secret", "created_at", "updated_at")
    actions = ("make_inactive",)

    def save_model(self, request, obj, form, change):
        """Generate the client secret when creating the model."""
        if not change:
            raw_secret = generate_client_secret(
                length=settings.TOKEN_EXCHANGE_CLIENT_SECRET_LENGTH,
                use_special_chars=settings.TOKEN_EXCHANGE_CLIENT_SECRET_USE_SPECIAL_CHARS,
            )
            obj.set_client_secret(raw_secret, save=False)
            messages.warning(
                request,
                mark_safe(  # noqa: S308
                    "Generated client_secret: "
                    f"<code>{raw_secret}</code> "
                    "(will only be displayed once)"
                ),
            )

        super().save_model(request, obj, form, change)

    @admin.action(description="Inactivate selected service provider credentials")
    def make_inactive(self, request, queryset):
        """Inactivate selected credentials."""
        queryset.update(is_active=False)


@admin.register(ExchangedToken)
class ExchangedTokenAdmin(admin.ModelAdmin):
    """Admin interface for ExchangedToken model."""

    list_display = [
        "token_display",
        "subject_sub",
        "subject_email",
        "source_service",
        "token_type",
        "audiences_display",
        "scope_display",
        "expires_at",
        "revoked_at",
        "status",
        "created_at",
    ]

    list_filter = [
        "token_type",
        "source_service",
        ("revoked_at", admin.EmptyFieldListFilter),
        "expires_at",
    ]

    search_fields = [
        "subject_sub",
        "subject_email",
        "target_sub",
        "subject_token_jti",
        "audiences",
        "source_service__name",
        "source_service__audience_id",
    ]

    readonly_fields = [
        "token",
        "jwt_kid",
        "actor_token",
        "may_act",
        "subject_token_jti",
        "subject_token_scope",
        "source_service",
        "subject_iss",
        "target_sub",
        "rules",
        "created_at",
        "status",
    ]

    date_hierarchy = "created_at"

    fieldsets = [
        (
            _("Token Information"),
            {
                "fields": [
                    "token",
                    "token_type",
                    "jwt_kid",
                ]
            },
        ),
        (
            _("User & Scopes"),
            {
                "fields": [
                    "subject_sub",
                    "subject_email",
                    "subject_iss",
                    "target_sub",
                    "source_service",
                    "rules",
                    "audiences",
                    "scope",
                    "subject_token_scope",
                ]
            },
        ),
        (
            _("Validity"),
            {
                "fields": [
                    "expires_at",
                    "revoked_at",
                    "created_at",
                ]
            },
        ),
        (
            _("Advanced (RFC 8693)"),
            {
                "fields": [
                    "actor_token",
                    "may_act",
                    "subject_token_jti",
                ],
                "classes": ["collapse"],
            },
        ),
    ]

    actions = ["revoke_selected_tokens"]

    def has_add_permission(self, request):
        """Disable manual creation - tokens should only be created via API."""
        return False

    @admin.display(description=_("Token"))
    def token_display(self, obj):
        """Display truncated token (hashed)."""
        if len(obj.token) > STR_MAX_DISPLAY_LENGTH:
            return f"{obj.token[:STR_MAX_DISPLAY_LENGTH]}…"
        return obj.token

    def get_search_results(self, request, queryset, search_term):
        """Allow searching exchanged tokens by their raw value."""
        queryset, use_distinct = super().get_search_results(request, queryset, search_term)
        search_term = search_term.strip()
        if search_term:
            queryset |= self.model.objects.filter(token=hash_token(search_term))
        return queryset, use_distinct

    @admin.display(description=_("Audiences"))
    def audiences_display(self, obj):
        """Display audiences as comma-separated list."""
        if not obj.audiences:
            return "-"
        return ", ".join(obj.audiences)

    @admin.display(description=_("Scope"))
    def scope_display(self, obj):
        """Display scope truncated."""
        if not obj.scope:
            return "-"
        if len(obj.scope) > STR_MAX_DISPLAY_LENGTH:
            return f"{obj.scope[:STR_MAX_DISPLAY_LENGTH]}…"
        return obj.scope

    @admin.display(description=_("Status"), boolean=True)
    def status(self, obj):
        """Display validity status with icon."""
        if obj.is_revoked():
            return False
        return obj.is_valid()

    @admin.action(description=_("Revoke selected tokens"))
    def revoke_selected_tokens(self, request, queryset):
        """Bulk action to revoke selected tokens."""
        count = 0
        for token in queryset:
            if not token.is_revoked():
                token.revoke()
                count += 1

        self.message_user(
            request,
            _("%d token(s) have been revoked.") % count,
        )


class ScopeGrantInline(admin.TabularInline):
    """Inline admin for ScopeGrant."""

    model = ScopeGrant
    extra = 1
    fields = ["source_scope", "granted_scope", "throttle_rate"]


class TokenExchangeActionPermissionInline(admin.TabularInline):
    """Inline admin for TokenExchangeActionPermission."""

    model = TokenExchangeActionPermission
    extra = 1
    fields = ["action", "required_source_scope"]
    autocomplete_fields = ["action"]


@admin.register(TokenExchangeRule)
class TokenExchangeRuleAdmin(admin.ModelAdmin):
    """Admin interface for TokenExchangeRule model."""

    list_display = [
        "id",
        "source_service",
        "target_service",
        "exchanged_token_duration",
        "is_active",
        "created_at",
    ]

    list_filter = [
        "is_active",
        "created_at",
    ]

    search_fields = [
        "source_service__name",
        "target_service__name",
    ]

    autocomplete_fields = ["source_service", "target_service"]

    inlines = [ScopeGrantInline, TokenExchangeActionPermissionInline]

    fieldsets = [
        (
            _("Services"),
            {
                "fields": [
                    "source_service",
                    "target_service",
                ]
            },
        ),
        (
            _("Configuration"),
            {
                "fields": [
                    "exchanged_token_duration",
                    "is_active",
                ]
            },
        ),
    ]


@admin.register(ScopeGrant)
class ScopeGrantAdmin(admin.ModelAdmin):
    """Admin interface for ScopeGrant model."""

    list_display = [
        "id",
        "rule",
        "source_scope",
        "granted_scope",
        "throttle_rate",
    ]

    list_filter = [
        "rule__source_service",
        "rule__target_service",
    ]

    search_fields = [
        "source_scope",
        "granted_scope",
        "rule__source_service__name",
        "rule__target_service__name",
    ]

    autocomplete_fields = ["rule"]


class ActionScopeGrantInline(admin.TabularInline):
    """Inline admin for ActionScopeGrant."""

    model = ActionScopeGrant
    extra = 1
    fields = ["target_service", "granted_scope", "throttle_rate"]
    autocomplete_fields = ["target_service"]


@admin.register(ActionScope)
class ActionScopeAdmin(admin.ModelAdmin):
    """Admin interface for ActionScope model."""

    list_display = [
        "id",
        "name",
        "description",
        "created_at",
    ]

    search_fields = [
        "name",
        "description",
    ]

    inlines = [ActionScopeGrantInline]

    fieldsets = [
        (
            None,
            {
                "fields": [
                    "name",
                    "description",
                ]
            },
        ),
    ]


@admin.register(ActionScopeGrant)
class ActionScopeGrantAdmin(admin.ModelAdmin):
    """Admin interface for ActionScopeGrant model."""

    list_display = [
        "id",
        "action",
        "target_service",
        "granted_scope",
        "throttle_rate",
    ]

    list_filter = [
        "target_service",
        "action",
    ]

    search_fields = [
        "action__name",
        "target_service__name",
        "granted_scope",
    ]

    autocomplete_fields = ["action", "target_service"]


@admin.register(TokenExchangeActionPermission)
class TokenExchangeActionPermissionAdmin(admin.ModelAdmin):
    """Admin interface for TokenExchangeActionPermission model."""

    list_display = [
        "id",
        "rule",
        "action",
        "required_source_scope",
    ]

    list_filter = [
        "rule__source_service",
        "rule__target_service",
        "action",
    ]

    search_fields = [
        "action__name",
        "rule__source_service__name",
        "rule__target_service__name",
        "required_source_scope",
    ]

    autocomplete_fields = ["rule", "action"]
