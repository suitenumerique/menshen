# Menshen API client

`menshen_client` is an API client distributed as a Python's library to
integrate Menshen OAuth2 Token Exchange server in your autorization flow. It
has been designed to add few extra-dependencies to your project.

## Installation

The API client is available from PyPI and can be added to your project using:

```bash
uv add menshen_client
# or
pip install menshen_client
```

## Usage

### Configure the client

You can create your client configuration using the following snippet:

```python
from menshen_client import Configuration, TokenExchangeClient

# Configure the client
config = Configuration(
    client_id="acme",
    client_secret="super-secret",
    server_root_url="https://menshen.example.org",
    requests_timeout=1.5,  # This is optional (default: 3 seconds, None means no timeout)
    opaque_token_min_length=43,  # This is optional (default: 43 characters)
)

# Create the client instance
client = TokenExchangeClient(config=config)
```

In this example, the client identifier and secret are those provided by your
Menshen instance administrator that should have registered a service provider
for your service. The `server_root_url` is the root URL of your Menshen server.
The `opaque_token_min_length` should match your Menshen server
`TOKEN_EXCHANGE_OPAQUE_TOKEN_MIN_LENGTH` setting: it is used to validate opaque
tokens before sending them to the server.

The client keeps a pool of HTTP connections to your Menshen server. It is
recommended to create a single long-lived client instance for your
application and to close it when you no longer need it:

```python
client.close()
```

Alternatively, you can use the client as a context manager to automatically
close its connections:

```python
with TokenExchangeClient(config=config) as client:
    exchange_response = client.exchange(exchange_request)
```

### Token exchange request

To generate an exchange token given a subject token and a related token type
use:

```python
from menshen_client import (
    TokenExchangeRequest,
    TokenExchangeResponse,
    TokenType,
)

# Create the token exchange request
exchange_request = TokenExchangeRequest(
    subject_token="exampletoken",
    subject_token_type=TokenType.ACCESS_TOKEN,
    audience="https://target.example.org",
    scope="target:item:write",
)

# Get the exchanged token response
exchange_response: TokenExchangeResponse = client.exchange(exchange_request)
```

> For a full list of available fields in the token exchange request, please
> check the `TokenExchangeRequest` dataclass in the project's repository (and
> the [RFC 8693](https://www.rfc-editor.org/info/rfc8693/#name-request)).

The token exchange response contains the exchanged token that can be used to
query the target resource server:

```python
import requests

resources = requests.get(
    "https://target.example.org/external_api/v1.0/resource/",
    headers={
        "Authorization": f"Bearer {exchange_response.access_token}",
        "Content-Type": "application/json",
    },
)
```

> For a full list of available fields in the token exchange response, please
> check the `TokenExchangeResponse` dataclass in the project's repository (and
> the [RFC 8693](https://www.rfc-editor.org/info/rfc8693/#name-response)).

### Exchanged token instrospection

If you are the target resource server, you may want to introspect exchanged
tokens _via_ your autorization server instance using:

```python
from menshen_client import (
    IntrospectionRequest,
    IntrospectionResponse,
    TokenType,
)

# Create the token instrospection request
introspection_request = IntrospectionRequest(
    token="MZGYrOI1nQNTwCriw0iJaGk-iF7Fdk2pdJB8LMYuCF0",
    token_type_hint=TokenType.ACCESS_TOKEN,
)

# Get the token introspection response
introspection_response: IntrospectionResponse = client.introspect(introspection_request)

# Check if the token is still valid to access the resource and get user information
assert introspection_response.active
assert introspection_response.sub == "1234567890"
assert introspection_response.email == "jane.doe@example.org"
```

> For a full list of available fields in the token instrospection response,
> please check the `IntrospectionResponse` dataclass in the project's
> repository (and the [RFC
> 7662](https://www.rfc-editor.org/info/rfc7662/#section-2.2)).

### Exchanged token revocation

If for any reason, you want to revoke an exchaged token, you can query your
Menshen instance dedicated endpoint:

```python
from menshen_client import (
    RevocationRequest,
    TokenType,
)

# Create the token revocation request
revocation_request = RevocationRequest(
    token="MZGYrOI1nQNTwCriw0iJaGk-iF7Fdk2pdJB8LMYuCF0",
    token_type_hint=TokenType.ACCESS_TOKEN,
)

# Token revocation response is empty
client.revoke(revocation_request)
```

### Asynchronous client

If your project is asynchronous, you can use the `TokenExchangeAsyncClient`
instead. It shares the same configuration and the same methods as the
synchronous client, that need to be awaited:

```python
from menshen_client import TokenExchangeAsyncClient

async with TokenExchangeAsyncClient(config=config) as client:
    exchange_response = await client.exchange(exchange_request)
    introspection_response = await client.introspect(introspection_request)
    await client.revoke(revocation_request)
```

When the client is not used as a context manager, close its HTTP connections
using:

```python
await client.aclose()
```

### Request headers

All client methods accept optional extra request headers, _e.g._ to propagate
a request identifier:

```python
exchange_response = client.exchange(exchange_request, headers={"X-Request-ID": request_id})
```

### Using your own HTTP client

If your service sends its outgoing requests through its own HTTP stack (_e.g._
to add retries or structured logs), use the `TokenExchangeProtocol` instead of
the built-in clients. It prepares requests and parses responses without
sending anything, so that any HTTP library can be used:

```python
import requests

from menshen_client import TokenExchangeProtocol

protocol = TokenExchangeProtocol(config)
prepared = protocol.prepare_exchange(exchange_request, headers={"X-Request-ID": request_id})

with requests.Session() as session:
    response = session.post(
        prepared.url,
        data=prepared.data,
        auth=prepared.auth,
        headers=prepared.headers,
        timeout=prepared.timeout,
    )

exchange_response = protocol.parse_exchange_response(
    response.status_code, response.text, response.url
)
```

The `PreparedRequest` is a `POST` request: its `data` must be sent
form-urlencoded (never as JSON), with HTTP Basic `auth`. Its `data` and `auth`
fields hold tokens and the client secret, so they are excluded from its
representation.

The protocol exposes the following methods:

| Request                 | Response                         |
| ----------------------- | -------------------------------- |
| `prepare_exchange`      | `parse_exchange_response`        |
| `prepare_introspection` | `parse_introspection_response`   |
| `prepare_revocation`    | `parse_revocation_response`      |

`prepare_introspection` and `prepare_revocation` validate opaque tokens, and
the `parse_*` methods raise the same errors as the built-in clients (see
below). Network and transport errors are left to your HTTP library.

### Error handling

Introspection and revocation requests strip leading and trailing whitespaces
from the token. Before sending them to the server, the `introspect()` and
`revoke()` methods validate opaque tokens against Menshen's format (base64url
characters, at least `opaque_token_min_length` long), and raise an
`InvalidTokenError` for a malformed one (without any network call). JWTs
(hinted with `TokenType.JWT` or shaped as `header.payload.signature`) are not
validated locally. Any token rejected by the server also raises an
`InvalidTokenError`.

All errors raised by the client inherit from `MenshenClientError`, so you never
have to deal with the underlying HTTP client library exceptions:

```
MenshenClientError
├── InvalidTokenError         # malformed token, or rejected by the server
├── ResponseParsingError      # unexpected server response
├── APIError                  # error status code (status_code, url, body)
└── ServerUnavailableError    # network or transport failure
    └── ServerTimeoutError    # request timeout
```

With the built-in clients, the original HTTP client exception is kept as the
error `__cause__`:

```python
from menshen_client import InvalidTokenError, MenshenClientError

try:
    introspection_response = client.introspect(IntrospectionRequest(token=token))
except InvalidTokenError:
    ...  # invalid token: respond with a 401
except MenshenClientError:
    ...  # Menshen is unavailable or misconfigured: respond with a 503
```

## License

This work is released under the MIT License (see
[LICENSE](https://github.com/suitenumerique/menshen/blob/main/LICENSE)).

While this project is a public-driven initiative, our license choice is an
invitation for private sector actors to use, sell and contribute to it.
