# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a
Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [v0.5.0] - 2026-12-11

### Added

- Add `TokenExchangeProtocol`, a transport-agnostic API preparing requests
  (`PreparedRequest`) and parsing responses, to use Menshen with any HTTP
  library
- Add an optional `headers` argument to the `exchange`, `introspect` and
  `revoke` client methods

### Changed

- Build `TokenExchangeClient` and `TokenExchangeAsyncClient` on top of
  `TokenExchangeProtocol`: request and response logs are now emitted by the
  `menshen_client.protocol` logger (instead of `menshen_client.clients`)

## [v0.4.0] - 2026-11-19

### Added

- Validate opaque exchanged tokens before sending them to Menshen
- Raise an `InvalidTokenError` when an exchanged token is not valid (opaque and
  JWT cases)
- Add `opaque_token_min_length` configuration (default to 43 characters), in
  sync with the server's `TOKEN_EXCHANGE_OPAQUE_TOKEN_MIN_LENGTH` setting
- Add a `MenshenClientError` base exception for all client errors

### Changed

- Wrap `httpx2` errors in client exceptions: `APIError` for error status codes,
  `ServerUnavailableError` for transport failures and `ServerTimeoutError`
  for timeouts (breaking: `httpx2` exceptions are no longer raised)

## [v0.3.0] - 2026-11-02

### Added

- Add `TokenExchangeClient.close()` method and allow to use the client as a
  context manager to close its HTTP connections
- Add `TokenExchangeAsyncClient`, an asynchronous version of the
  `TokenExchangeClient`

### Changed

- Migrate `TokenExchangeClient` from `requests` to `httpx2`. This is a
  breaking change: API errors now raise `httpx2.HTTPStatusError` and request
  timeouts raise `httpx2.TimeoutException` (instead of `requests` exceptions).
  Note that `httpx2` relies on the system certificate store (via `truststore`)
  instead of `certifi` to verify TLS certificates. If your test suite mocks
  the client HTTP requests with `responses` (that only intercepts `requests`),
  you will need to migrate your tests to an `httpx2` mocking library such as
  `httpx2-pytest`.
- Rename the `menshen_client.client` module to `menshen_client.clients` (use
  `from menshen_client import TokenExchangeClient` instead of importing from
  the module)

#### Dependencies

- Replace `requests` by `httpx2`

## [v0.2.0] - 2026-10-12

### Added

- Add `requests_timeout` parameter to `Configuration` used as the default value
  for every API request

## [v0.1.0] - 2026-09-21

### Added

- Add base Menshen API client

[Unreleased]: https://github.com/suitenumerique/menshen/compare/v0.5.0-client...HEAD
[v0.5.0]: https://github.com/suitenumerique/menshen/releases/v0.5.0-client
[v0.4.0]: https://github.com/suitenumerique/menshen/releases/v0.4.0-client
[v0.3.0]: https://github.com/suitenumerique/menshen/releases/v0.3.0-client
[v0.2.0]: https://github.com/suitenumerique/menshen/releases/v0.2.0-client
[v0.1.0]: https://github.com/suitenumerique/menshen/releases/v0.1.0-client
