# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a
Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Add `IdentityProvider` and `IdentityProviderCredentials` models (with
  credentials secrets encrypted at rest) and link service providers to their
  identity provider
- Add `rules`, `subject_iss` and `target_sub` fields to the `ExchangedToken`
  model
- Add `TOKEN_EXCHANGE_IDP_CREDENTIALS_ENCRYPTION_KEYS` setting to configure
  identity provider credentials encryption keys (required to store identity
  provider credentials)
- Migrate the identity provider configured with the `OIDC_*` settings to an
  `IdentityProvider` (with its credentials and other linked models)

## [v0.8.0] - 2026-12-14

### Added

- Add opt-in Prometheus metrics (django-prometheus) served on `/metrics` behind
  a bearer token (`PROMETHEUS_METRICS_ENABLED`, `PROMETHEUS_API_KEY`,
  `PROMETHEUS_METRICS_SSL_REDIRECT_EXEMPT`, `PROMETHEUS_DB_METRICS_ENABLED` and
  `PROMETHEUS_MULTIPROC_DIR` settings), including exchanged token operations
- Count issued and revoked exchanged tokens, and their introspections, by
  source and target services in the Prometheus metrics
- Add `backend.metrics`, `serviceMonitor`, `podMonitor` and `ingressMetrics`
  Helm chart values to scrape the backend metrics

### Fixed

- Revoke an exchanged token atomically, so that concurrent revocations of the
  same token do not overwrite its revocation date

## [v0.7.0] - 2026-11-26

### Added

- Add `SENTRY_TRACES_SAMPLE_RATE` and `SENTRY_PROFILES_SAMPLE_RATE` settings to
  configure Sentry performance tracing and profiling (disabled by default, only
  active when `SENTRY_DSN` is defined)
- Add `TOKEN_EXCHANGE_OPAQUE_TOKEN_LENGTH` and
  `TOKEN_EXCHANGE_OPAQUE_TOKEN_MIN_LENGTH` settings to configure the generated
  opaque token length and the minimum opaque token length accepted by the
  introspection and revocation endpoints (in characters, default to 43)
- Add `OIDC_OP_JWKS_ENDPOINT`, `OIDC_RS_PRIVATE_KEY_STR` and
  `OIDC_RS_ENCRYPTION_KEY_TYPE` settings to support the
  `JWTResourceServerBackend`
- Add a `client_id` claim to exchanged JWTs identifying the service provider
  that requested the token exchange (as its audience id), so that target
  services know which service requested the token

### Changed

- Strip leading and trailing whitespaces from the token of introspection and
  revocation requests, and require at least 43 characters (the length of an
  opaque token) instead of 32
- Switch backend logging to structured logging with `structlog`
- Use our own resource server backend class that adds debug logging info
- Log API endpoints failures with their reason

### Fixed

- Issue opaque access tokens even when `TOKEN_EXCHANGE_JWT_CURRENT_KID` is
  not set, instead of failing with HTTP 500 on the non-null `jwt_kid` column
- Only allow the service that requested a token exchange (source service) to
  revoke the exchanged token, instead of its target services (RFC 7009)
- Limit token exchange rule duration to `TOKEN_EXCHANGE_MAX_EXPIRES_IN` and set
  default to `TOKEN_EXCHANGE_DEFAULT_EXPIRES_IN`

## [v0.6.0] - 2026-11-03

### Added

- Add `TOKEN_EXCHANGE_API_DOCS_ENABLED` and
  `TOKEN_EXCHANGE_API_OPENAPI_ENABLED` settings to hide or disable the API
  documentation (interactive docs and OpenAPI schema), disabled by default and
  both enabled in development
- Add `TOKEN_EXCHANGE_API_DOCS_URL` and `TOKEN_EXCHANGE_API_OPENAPI_URL`
  settings to configure the API documentation urls (defaults to `/docs` and
  `/openapi.json`)

### Changed

#### Dependencies

- Upgrade `django-lasuite` to `1.0.0`
- Upgrade `psycopg` to `3.3.6`
- Upgrade `sentry-sdk` to `2.73.0`
- Upgrade `uvicorn` to `0.54.0`

### Fixed

- Return a proper 403 response when the introspected subject token user is not
  active
- Return a proper 422 error response instead of an internal Django error page
  when the subject token introspection response cannot be processed
  (`SuspiciousOperation` raised by the introspection backend)

## [v0.5.0] - 2026-10-29

### Added

- Add La Suite Find, Docs and Drive services to demo fixtures and the
  development Keycloak realm, with Docs and Drive to Find exchange rules

### Changed

- Simplify the documentation by removing the `resource` token request field
  (unsupported) and confusing optional request scope
- Hash emitted exchanged tokens (and actor tokens) at rest with HMAC-SHA256,
  and remove JWT signature re-verification at introspection/revocation time
- Improve core services method signature to inject a ServiceProvider instead of
  a simple audience string

#### Dependencies

- Upgrade `django` to `6.1.2`

### Fixed

- Exchanged JWTs remain valid until they expire, even after a signing key
  rotation
- Introspection response `client_id` now returns the audience id of the service
  provider that requested the token exchange instead of the resource server
  client id

## [v0.4.0] - 2026-10-25

### Added

- Allow to configure client secret generation complexity using the
  `TOKEN_EXCHANGE_CLIENT_SECRET_USE_SPECIAL_CHARS` configuration switch
- Allow `django-lasuite` logging configuration

### Changed

#### Dependencies

- Upgrade `django-lasuite` to `0.1.0`
- Upgrade `django-ninja` to `1.7.1`

### Fixed

- Restore alternate password hashers list to automatically upgrade users' hash
- Support client secrets containing percent sequences (see
  [Django-Ninja #1780](https://github.com/vitalik/django-ninja/pull/1780))
- Support subject opaque access token introspection
- Support missing or empty `email` field in token introspection response

### Security

- Upgrade `uv` to `0.13.4` and `certifi` to `2026.10.19` to remove the
  compromised emSign root CA certificate following the eMudhra security
  incident (see
  [GHSA-hq85-5cpj-mr62](https://github.com/advisories/GHSA-hq85-5cpj-mr62)
  and
  [GHSA-6q48-6c7w-9gw2](https://github.com/advisories/GHSA-6q48-6c7w-9gw2))

## [v0.3.0] - 2026-09-17

### Added

- Implement service provider credentials automated generation, encryption and
  validation

### Changed

- Remove `--app` flag in the container production command
- Remove unused OIDC authentication backend

### Fixed

- Allow bearer or mac introspected token types

### Removed

- Clean unused `django-cors-headers` configured dependency

## [v0.2.0] - 2026-07-29

### Changed

- Remove enums `Enum` suffix
- Switch from DRF to Django-Ninja API framework

#### Dependencies

- Upgrade `django` to `6.0.7`
- Upgrade `django-lasuite` to `0.0.27`
- Upgrade `drf-spectacular` to `0.30.0`
- Upgrade `sentry-sdk` to `2.66.1`
- Upgrade `uvicorn` to `0.51.0`

## [v0.1.0] - 2026-07-14

### Added

- Implement base Token Exchange (RFC 8693) endpoints

[unreleased]: https://github.com/suitenumerique/menshen/compare/v0.8.0...HEAD
[v0.8.0]: https://github.com/suitenumerique/menshen/releases/v0.8.0
[v0.7.0]: https://github.com/suitenumerique/menshen/releases/v0.7.0
[v0.6.0]: https://github.com/suitenumerique/menshen/releases/v0.6.0
[v0.5.0]: https://github.com/suitenumerique/menshen/releases/v0.5.0
[v0.4.0]: https://github.com/suitenumerique/menshen/releases/v0.4.0
[v0.3.0]: https://github.com/suitenumerique/menshen/releases/v0.3.0
[v0.2.0]: https://github.com/suitenumerique/menshen/releases/v0.2.0
[v0.1.0]: https://github.com/suitenumerique/menshen/releases/v0.1.0
