"""Menshen client: API clients."""

import logging
from collections.abc import Callable, Mapping
from types import TracebackType
from typing import Self, TypeVar

import httpx2

from .exceptions import (
    APIError,
    InvalidTokenError,
    MenshenClientError,
    ServerTimeoutError,
    ServerUnavailableError,
)
from .protocol import PreparedRequest, TokenExchangeProtocol
from .schemas import (
    Configuration,
    IntrospectionRequest,
    IntrospectionResponse,
    RevocationRequest,
    TokenExchangeRequest,
    TokenExchangeResponse,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


class BaseTokenExchangeClient:
    """Token Exchange API client base class, sending requests with httpx2."""

    def __init__(self, config: Configuration) -> None:
        """Instantiate the API client."""
        self.config = config
        self.protocol = TokenExchangeProtocol(config)

    def _auth(self) -> httpx2.BasicAuth:
        """Get the API client authentication."""
        return httpx2.BasicAuth(self.config.client_id, self.config.client_secret)

    @staticmethod
    def _wrap_request_error(
        url: str, err: httpx2.HTTPError | httpx2.InvalidURL
    ) -> MenshenClientError:
        """Convert an HTTP client request error into a Menshen client error."""
        logger.warning("Menshen request to %s failed: %r", url, err)
        # TimeoutException is a TransportError subclass: it must be matched first
        match err:
            case httpx2.TimeoutException():
                return ServerTimeoutError(f"Menshen request timed out: {err}")
            case httpx2.TransportError():
                return ServerUnavailableError(f"Menshen is unavailable: {err}")
            case _:
                return MenshenClientError(f"Menshen request failed: {err}")

    @staticmethod
    def _post_kwargs(prepared: PreparedRequest) -> dict:
        """Get the httpx2 POST request arguments (auth and timeout are set on the session)."""
        kwargs: dict = {"data": prepared.data}
        if prepared.headers:
            kwargs["headers"] = prepared.headers
        return kwargs

    @staticmethod
    def _parse_response(api_response: httpx2.Response, parse: Callable[[int, str, str], T]) -> T:
        """Parse an API endpoint response, keeping the httpx2 status error as cause."""
        args = (api_response.status_code, api_response.text, str(api_response.url))
        try:
            api_response.raise_for_status()
        except httpx2.HTTPStatusError as status_error:
            try:
                # Always raises on non-2xx: let the protocol pick the error
                parse(*args)
            except (InvalidTokenError, APIError) as err:
                raise err from status_error
        return parse(*args)


class TokenExchangeClient(BaseTokenExchangeClient):
    """Token Exchange API client."""

    def __init__(self, config: Configuration) -> None:
        """Instantiate the API client."""
        super().__init__(config)
        self.session = httpx2.Client(auth=self._auth(), timeout=self.config.requests_timeout)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close the API client HTTP connections."""
        self.session.close()

    def _post(self, prepared: PreparedRequest, parse: Callable[[int, str, str], T]) -> T:
        """Perform POST request for an API endpoint."""
        try:
            api_response = self.session.post(prepared.url, **self._post_kwargs(prepared))
        except (httpx2.HTTPError, httpx2.InvalidURL) as err:
            raise self._wrap_request_error(prepared.url, err) from err
        return self._parse_response(api_response, parse)

    def exchange(
        self, request: TokenExchangeRequest, *, headers: Mapping[str, str] | None = None
    ) -> TokenExchangeResponse:
        """Request an exchange token."""
        return self._post(
            self.protocol.prepare_exchange(request, headers=headers),
            self.protocol.parse_exchange_response,
        )

    def introspect(
        self, request: IntrospectionRequest, *, headers: Mapping[str, str] | None = None
    ) -> IntrospectionResponse:
        """Introspect exchanged token."""
        return self._post(
            self.protocol.prepare_introspection(request, headers=headers),
            self.protocol.parse_introspection_response,
        )

    def revoke(
        self, request: RevocationRequest, *, headers: Mapping[str, str] | None = None
    ) -> None:
        """Revoke exchanged token."""
        self._post(
            self.protocol.prepare_revocation(request, headers=headers),
            self.protocol.parse_revocation_response,
        )


class TokenExchangeAsyncClient(BaseTokenExchangeClient):
    """Token Exchange API asynchronous client."""

    def __init__(self, config: Configuration) -> None:
        """Instantiate the API client."""
        super().__init__(config)
        self.session = httpx2.AsyncClient(auth=self._auth(), timeout=self.config.requests_timeout)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the API client HTTP connections."""
        await self.session.aclose()

    async def _post(self, prepared: PreparedRequest, parse: Callable[[int, str, str], T]) -> T:
        """Perform POST request for an API endpoint."""
        try:
            api_response = await self.session.post(prepared.url, **self._post_kwargs(prepared))
        except (httpx2.HTTPError, httpx2.InvalidURL) as err:
            raise self._wrap_request_error(prepared.url, err) from err
        return self._parse_response(api_response, parse)

    async def exchange(
        self, request: TokenExchangeRequest, *, headers: Mapping[str, str] | None = None
    ) -> TokenExchangeResponse:
        """Request an exchange token."""
        return await self._post(
            self.protocol.prepare_exchange(request, headers=headers),
            self.protocol.parse_exchange_response,
        )

    async def introspect(
        self, request: IntrospectionRequest, *, headers: Mapping[str, str] | None = None
    ) -> IntrospectionResponse:
        """Introspect exchanged token."""
        return await self._post(
            self.protocol.prepare_introspection(request, headers=headers),
            self.protocol.parse_introspection_response,
        )

    async def revoke(
        self, request: RevocationRequest, *, headers: Mapping[str, str] | None = None
    ) -> None:
        """Revoke exchanged token."""
        await self._post(
            self.protocol.prepare_revocation(request, headers=headers),
            self.protocol.parse_revocation_response,
        )
