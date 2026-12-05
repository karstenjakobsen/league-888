from base64 import b64encode
from datetime import UTC, datetime
from hmac import digest
from typing import Annotated

import httpx
from pydantic import BaseModel, Field, JsonValue, SecretStr, ValidationError

from .http import (
    AuthenticationError,
    InvalidResponseError,
    RateLimitError,
    ResponseError,
    RestClient,
)

OKX_BASE_URL = "https://openapi.okx.com"


class OKXCredentials(BaseModel):
    api_key: Annotated[SecretStr, Field(min_length=1)]
    secret_key: Annotated[SecretStr, Field(min_length=1)]
    passphrase: Annotated[SecretStr, Field(min_length=1)]


class _Envelope(BaseModel):
    code: Annotated[str, Field(strict=True, pattern=r"^(0|[0-9]{5})$")]
    msg: str
    data: JsonValue = None


class OKXClient(RestClient):
    provider = "OKX"

    def __init__(
        self,
        credentials: OKXCredentials | None = None,
        *,
        origin: str = OKX_BASE_URL,
        demo: bool = False,
        transport: httpx.BaseTransport | None = None,
    ):
        super().__init__(origin, transport=transport)
        self._credentials = credentials
        self._demo = demo

    def _prepare(self, request: httpx.Request) -> None:
        if self._demo:
            request.headers["x-simulated-trading"] = "1"
        credentials = self._credentials
        if credentials is None:
            return
        timestamp = (
            datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        )
        prefix = (timestamp + request.method).encode()
        message = prefix + request.url.raw_path + request.content
        signature = digest(
            credentials.secret_key.get_secret_value().encode(), message, "sha256"
        )
        request.headers.update(
            {
                "OK-ACCESS-KEY": credentials.api_key.get_secret_value(),
                "OK-ACCESS-SIGN": b64encode(signature).decode("ascii"),
                "OK-ACCESS-TIMESTAMP": timestamp,
                "OK-ACCESS-PASSPHRASE": credentials.passphrase.get_secret_value(),
            }
        )

    def _validate(self, data: JsonValue, status: int) -> None:
        try:
            envelope = _Envelope.model_validate(data)
        except ValidationError:
            raise InvalidResponseError(
                "OKX returned an invalid response envelope"
            ) from None
        code = envelope.code
        if code == "0":
            if "data" not in envelope.model_fields_set:
                raise InvalidResponseError("OKX response is missing data")
            return
        if code in {"50011", "50061"}:
            raise RateLimitError(self.provider, status, code)
        if code in {
            "50014",
            "50100",
            "50101",
            "50102",
            "50103",
            "50104",
            "50105",
            "50106",
            "50107",
            "50110",
            "50111",
            "50112",
            "50113",
            "50114",
        }:
            raise AuthenticationError(self.provider, status, code)
        raise ResponseError(self.provider, status, code)
