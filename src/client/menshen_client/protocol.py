"""
Menshen client: transport-agnostic protocol.

This module prepares Menshen API requests and parses their responses without
sending anything: any HTTP library can be used to perform the requests.
"""

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from http import HTTPStatus
from typing import TypeVar

from .exceptions import APIError, InvalidTokenError, ResponseParsingError
from .schemas import (
    TOKEN_PATTERN,
    BaseTokenRequest,
    Configuration,
    IntrospectionRequest,
    IntrospectionResponse,
    RevocationRequest,
    TokenExchangeRequest,
    TokenExchangeResponse,
)

logger = logging.getLogger(__name__)

ResponseType = TypeVar("ResponseType", TokenExchangeResponse, IntrospectionResponse)


@dataclass
class PreparedRequest:
    """
    A Menshen API request, ready to be sent with any HTTP library.

    The `data` form fields must be sent form-urlencoded
    (`application/x-www-form-urlencoded`), never as JSON, and authenticated with
    HTTP Basic `auth` (client_id, client_secret).

    `data` and `auth` hold tokens and the client secret: they are excluded from
    the representation of the request, so that it can be logged.
    """

    method: str
    url: str
    data: dict[str, str] = field(repr=False)
    auth: tuple[str, str] = field(repr=False)
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float | None = None


class TokenExchangeProtocol:
    """Prepare Menshen API requests and parse their responses (no I/O)."""

    def __init__(self, config: Configuration) -> None:
        """Instantiate the protocol."""
        self.config = config

    # Requests

    def prepare_exchange(
        self, request: TokenExchangeRequest, *, headers: Mapping[str, str] | None = None
    ) -> PreparedRequest:
        """Prepare a token exchange request."""
        return self._prepare(self.config.token_url, request, headers)

    def prepare_introspection(
        self, request: IntrospectionRequest, *, headers: Mapping[str, str] | None = None
    ) -> PreparedRequest:
        """
        Prepare a token introspection request.

        Raises:
            InvalidTokenError: if the opaque token is malformed or too short.

        """
        self._validate_token(request)
        return self._prepare(self.config.introspection_url, request, headers)

    def prepare_revocation(
        self, request: RevocationRequest, *, headers: Mapping[str, str] | None = None
    ) -> PreparedRequest:
        """
        Prepare a token revocation request.

        Raises:
            InvalidTokenError: if the opaque token is malformed or too short.

        """
        self._validate_token(request)
        return self._prepare(self.config.revocation_url, request, headers)

    def _validate_token(self, request: BaseTokenRequest) -> None:
        """
        Validate the opaque token format before sending it to Menshen.

        JWTs (identified by their token type hint or by their shape) are not validated
        locally: the server is the only judge.

        Raises:
            InvalidTokenError: if the opaque token is malformed or too short.

        """
        if request.is_jwt:
            return
        if (
            not re.fullmatch(TOKEN_PATTERN, request.token)
            or len(request.token) < self.config.opaque_token_min_length
        ):
            raise InvalidTokenError("Invalid token format")

    def _prepare(
        self,
        url: str,
        request: TokenExchangeRequest | IntrospectionRequest | RevocationRequest,
        headers: Mapping[str, str] | None,
    ) -> PreparedRequest:
        """Prepare a POST request for an API endpoint."""
        logger.debug("Will request %s endpoint with: %s", url, request)
        return PreparedRequest(
            method="POST",
            url=url,
            # Unset optional fields should not be sent as empty form values
            data={key: str(value) for key, value in asdict(request).items() if value is not None},
            auth=(self.config.client_id, self.config.client_secret),
            headers=dict(headers or {}),
            timeout=self.config.requests_timeout,
        )

    # Responses

    def parse_exchange_response(
        self, status_code: int, body: str, url: str
    ) -> TokenExchangeResponse:
        """
        Parse a token exchange response.

        Raises:
            APIError: if the response has an error status code.
            ResponseParsingError: if the response body is invalid.

        """
        self._check_status(status_code, body, url, token_request=False)
        return self._parse_body(body, TokenExchangeResponse, "Invalid token exchange response")

    def parse_introspection_response(
        self, status_code: int, body: str, url: str
    ) -> IntrospectionResponse:
        """
        Parse a token introspection response.

        Raises:
            InvalidTokenError: if the server rejected the token.
            APIError: if the response has an error status code.
            ResponseParsingError: if the response body is invalid.

        """
        self._check_status(status_code, body, url, token_request=True)
        return self._parse_body(body, IntrospectionResponse, "Invalid introspection response")

    def parse_revocation_response(self, status_code: int, body: str, url: str) -> None:
        """
        Parse a token revocation response (its body is ignored).

        Raises:
            InvalidTokenError: if the server rejected the token.
            APIError: if the response has an error status code.

        """
        self._check_status(status_code, body, url, token_request=True)

    @staticmethod
    def _check_status(status_code: int, body: str, url: str, *, token_request: bool) -> None:
        """Raise a client error for any non-successful (non-2xx) status code."""
        if HTTPStatus.OK <= status_code < HTTPStatus.MULTIPLE_CHOICES:
            return
        # The server rejects malformed tokens with a validation error
        if token_request and status_code == HTTPStatus.UNPROCESSABLE_ENTITY:
            logger.debug("Token rejected by the server: %s", body)
            raise InvalidTokenError("Token rejected by the server")
        logger.warning("Menshen API error on %s: %s %s", url, status_code, body)
        raise APIError(
            f"Menshen API error: {status_code}", status_code=status_code, url=url, body=body
        )

    @staticmethod
    def _parse_body(
        body: str, response_klass: type[ResponseType], error_message: str
    ) -> ResponseType:
        """Parse a successful response body."""
        try:
            response = response_klass(**json.loads(body))
        except (TypeError, json.JSONDecodeError) as err:
            logger.error("%s: %s", error_message, err)
            raise ResponseParsingError(error_message) from err

        logger.debug("Successful response: %s", response)
        return response
