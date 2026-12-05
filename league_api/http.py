from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import sleep
from typing import Self

import httpx
from pydantic import JsonValue, TypeAdapter, ValidationError

type QueryValue = str | int | float | bool | None
type Query = Mapping[str, QueryValue | Sequence[QueryValue]] | httpx.QueryParams

_JSON: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
_TIMEOUT = httpx.Timeout(10.0, connect=5.0).as_dict()
_TRANSIENT_STATUSES = {408, 500, 502, 503, 504}


class APIError(Exception):
    """An API failure with a message that omits request and response contents."""


class TransportError(APIError):
    pass


class ResponseError(APIError):
    def __init__(self, provider: str, status: int, code: str | None = None):
        self.status = status
        self.code = code
        detail = f"HTTP {status}" if code is None else f"HTTP {status}, code {code}"
        super().__init__(f"{provider} request failed ({detail})")


class AuthenticationError(ResponseError):
    pass


class RateLimitError(ResponseError):
    def __init__(self, provider: str, status: int, code: str | None = None):
        super().__init__(provider, status, code)
        self.retry_after: float | None = None


class InvalidResponseError(APIError):
    pass


@dataclass(frozen=True)
class APIResponse:
    status: int
    data: JsonValue = field(repr=False)
    headers: httpx.Headers = field(repr=False)


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdecimal():
        return float(value)
    try:
        date = parsedate_to_datetime(value)
    except ValueError, TypeError, OverflowError:
        return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=UTC)
    return max(0.0, (date - datetime.now(UTC)).total_seconds())


class RestClient:
    provider = "REST"

    def __init__(self, origin: str, *, transport: httpx.BaseTransport | None = None):
        try:
            url = httpx.URL(origin)
        except httpx.InvalidURL:
            raise ValueError("Invalid API origin") from None
        if (
            url.scheme != "https"
            or not url.host
            or url.userinfo
            or url.raw_path != b"/"
            or url.fragment
        ):
            raise ValueError(
                "API origin must be an HTTPS host without credentials or a path"
            )
        self._origin = url
        # Send below HTTPX's client-level logging so request URLs stay out of logs.
        self._transport = transport if transport is not None else httpx.HTTPTransport()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._transport.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Query | None = None,
        json: JsonValue = None,
        retryable: bool | None = None,
    ) -> APIResponse:
        """Send a relative API request and return its JSON payload and headers."""
        method = method.upper()
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError(
                "API endpoint must be a relative path starting with one slash"
            )
        try:
            url = self._origin.join(path)
        except httpx.InvalidURL:
            raise ValueError("Invalid API endpoint") from None
        if (
            (url.scheme, url.host, url.port)
            != (self._origin.scheme, self._origin.host, self._origin.port)
            or url.userinfo
            or url.fragment
        ):
            raise ValueError(
                "API endpoint must stay on the configured host and omit fragments"
            )
        if retryable is None:
            retryable = self._is_retryable(method, url.path)

        for attempt in range(3):
            request = httpx.Request(
                method,
                url,
                params=params,
                json=json,
                headers={"accept": "application/json"},
                extensions={"timeout": _TIMEOUT.copy()},
            )
            self._prepare(request)
            response: httpx.Response | None = None
            error: APIError
            try:
                response = self._transport.handle_request(request)
                response.request = request
                try:
                    return self._decode(request, response)
                finally:
                    response.close()
            except RateLimitError as exc:
                error = exc
            except ResponseError as exc:
                if (
                    isinstance(exc, AuthenticationError)
                    or exc.status not in _TRANSIENT_STATUSES
                ):
                    raise
                error = exc
            except (
                httpx.NetworkError,
                httpx.TimeoutException,
                httpx.RemoteProtocolError,
            ):
                error = TransportError(f"{self.provider} transport failure")
            except httpx.RequestError:
                raise TransportError(f"{self.provider} transport failure") from None

            delay = (
                _retry_after(response.headers.get("Retry-After"))
                if response is not None
                else None
            )
            if isinstance(error, RateLimitError):
                error.retry_after = delay
            if not retryable or attempt == 2 or (delay is not None and delay > 10):
                raise error
            sleep(delay if delay is not None else 0.25 * 2**attempt)

        raise AssertionError("Retry loop must return a response or raise an API error")

    def _is_retryable(self, method: str, path: str) -> bool:
        return method in {"GET", "HEAD", "OPTIONS"}

    def _prepare(self, request: httpx.Request) -> None:
        pass

    def _validate(self, data: JsonValue, status: int) -> None:
        pass

    def _decode(self, request: httpx.Request, response: httpx.Response) -> APIResponse:
        status = response.status_code
        if status in {401, 403}:
            raise AuthenticationError(self.provider, status)
        if status == 429:
            raise RateLimitError(self.provider, status)
        if not response.is_success:
            raise ResponseError(self.provider, status)
        if request.method == "HEAD" or status in {204, 205}:
            return APIResponse(status, None, response.headers)
        try:
            data = _JSON.validate_json(response.read())
        except ValidationError:
            raise InvalidResponseError(
                f"{self.provider} returned invalid JSON"
            ) from None
        self._validate(data, status)
        return APIResponse(status, data, response.headers)
