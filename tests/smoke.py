import os
import sys
from collections.abc import Callable

from pydantic import SecretStr

from league_api import EToroClient, HyperliquidClient, OKXClient
from league_api.http import APIError
from league_api.hyperliquid import HYPERLIQUID_BASE_URL
from league_api.okx import OKX_BASE_URL, OKXCredentials


def hyperliquid() -> None:
    with HyperliquidClient(
        origin=os.getenv("HYPERLIQUID_BASE_URL") or HYPERLIQUID_BASE_URL
    ) as client:
        response = client.request("POST", "/info", json={"type": "allMids"})
        if not isinstance(response.data, dict) or not response.data:
            raise APIError("Hyperliquid returned no market prices")


def etoro() -> None:
    api_key, user_key = os.getenv("ETORO_API_KEY"), os.getenv("ETORO_USER_KEY")
    if not api_key or not user_key:
        raise ValueError("Set ETORO_API_KEY and ETORO_USER_KEY in .env")
    with EToroClient(api_key, user_key) as client:
        response = client.request("GET", "/api/v1/watchlists")
        if not isinstance(response.data, (dict, list)):
            raise APIError("eToro returned an unexpected watchlist response")


def okx() -> None:
    api_key = os.getenv("OKX_API_KEY")
    secret_key = os.getenv("OKX_SECRET_KEY")
    passphrase = os.getenv("OKX_PASSPHRASE")
    credentials = None
    if api_key or secret_key or passphrase:
        if not api_key or not secret_key or not passphrase:
            raise ValueError(
                "Set all three OKX credential variables or leave them blank"
            )
        credentials = OKXCredentials(
            api_key=SecretStr(api_key),
            secret_key=SecretStr(secret_key),
            passphrase=SecretStr(passphrase),
        )
    with OKXClient(
        credentials,
        origin=os.getenv("OKX_BASE_URL") or OKX_BASE_URL,
        demo=os.getenv("OKX_DEMO") == "1",
    ) as client:
        path = "/api/v5/account/config" if credentials else "/api/v5/public/time"
        data = client.request("GET", path).data
        if not isinstance(data, dict) or not data.get("data"):
            raise APIError("OKX returned no data")


def main(args: list[str]) -> int:
    checks: dict[str, Callable[[], None]] = {
        "hyperliquid": hyperliquid,
        "etoro": etoro,
        "okx": okx,
    }
    providers = args or list(checks)
    if any(provider not in checks for provider in providers):
        print("Use one or more of hyperliquid, etoro, okx", file=sys.stderr)
        return 2
    failed = False
    for provider in providers:
        try:
            checks[provider]()
        except (APIError, ValueError) as exc:
            print(f"{provider}: {exc}", file=sys.stderr)
            failed = True
        else:
            print(f"{provider}: passed")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
