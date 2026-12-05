import httpx

from .http import RestClient

HYPERLIQUID_BASE_URL = "https://api.hyperliquid.xyz"


class HyperliquidClient(RestClient):
    provider = "Hyperliquid"

    def __init__(
        self,
        *,
        origin: str = HYPERLIQUID_BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ):
        super().__init__(origin, transport=transport)

    def _is_retryable(self, method: str, path: str) -> bool:
        return (method == "POST" and path == "/info") or super()._is_retryable(
            method, path
        )
