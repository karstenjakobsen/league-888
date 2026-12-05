from uuid import uuid4

import httpx

from .http import RestClient

ETORO_BASE_URL = "https://public-api.etoro.com"


class EToroClient(RestClient):
    provider = "eToro"

    def __init__(
        self,
        api_key: str,
        user_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ):
        if not api_key.strip() or not user_key.strip():
            raise ValueError("eToro requires both an API key and a user key")
        self._api_key = api_key
        self._user_key = user_key
        super().__init__(ETORO_BASE_URL, transport=transport)

    def _prepare(self, request: httpx.Request) -> None:
        request.headers.update(
            {
                "x-api-key": self._api_key,
                "x-user-key": self._user_key,
                "x-request-id": str(uuid4()),
            }
        )
