from collections import Counter
from dataclasses import dataclass
from re import fullmatch
from typing import Annotated, Literal, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
)

from league_api.http import APIResponse, InvalidResponseError

_PAGE_LIMIT = 2000
_ZERO_WALLET = "0x" + "0" * 40
type _Wallet = Annotated[str, Field(pattern=r"^0x[0-9a-fA-F]{40}$")]


class InfoClient(Protocol):
    def request(self, method: str, path: str, *, json: JsonValue) -> APIResponse: ...


class _Payload(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True, frozen=True)


class _MarketMetadata(_Payload):
    name: str


class _SpotPair(_MarketMetadata):
    tokens: Annotated[list[int], Field(min_length=2, max_length=2)]


class _SpotToken(_MarketMetadata):
    index: int


class _Perps(BaseModel):
    universe: list[_MarketMetadata]


class _Spot(BaseModel):
    universe: list[_SpotPair]
    tokens: list[_SpotToken]


class _Trade(BaseModel):
    users: list[_Wallet]


class TraderRole(_Payload):
    role: str


class Fill(_Payload):
    coin: str
    time: Annotated[int, Field(ge=0, le=2**63 - 1)]
    tid: Annotated[int, Field(ge=0)]
    hash: str
    px: str
    sz: str
    side: str
    dir: str
    startPosition: str
    closedPnl: str
    fee: str
    feeToken: str


_PERPS = TypeAdapter(_Perps)
_SPOT = TypeAdapter(_Spot)
_TRADES = TypeAdapter(list[_Trade])
_ROLE = TypeAdapter(TraderRole)
_FILLS = TypeAdapter(list[Fill])


@dataclass(frozen=True)
class Market:
    kind: Literal["perp", "spot"]
    symbol: str
    base: str
    quote: str | None
    metadata: _MarketMetadata


@dataclass(frozen=True)
class Trader:
    wallet: str
    profile: TraderRole


@dataclass(frozen=True)
class FillPage:
    fills: list[Fill]
    next_start_ms: int
    reached_end: bool


def wallet_address(value: str) -> str:
    if fullmatch(r"0x[0-9a-fA-F]{40}", value) is None or value == _ZERO_WALLET:
        raise ValueError("Expected a nonzero Hyperliquid wallet address")
    return value.lower()


class HyperliquidSource:
    """Translate Hyperliquid /info responses into provider data models."""

    def __init__(self, client: InfoClient):
        self._client = client

    def _read[T](
        self, operation: str, adapter: TypeAdapter[T], **fields: JsonValue
    ) -> T:
        payload: dict[str, JsonValue] = {"type": operation, **fields}
        response = self._client.request("POST", "/info", json=payload)
        try:
            return adapter.validate_python(response.data, strict=True)
        except ValidationError:
            raise InvalidResponseError(
                f"Invalid Hyperliquid {operation} response"
            ) from None

    def markets(self) -> list[Market]:
        perps = self._read("meta", _PERPS)
        spot = self._read("spotMeta", _SPOT)
        tokens = {token.index: token.name for token in spot.tokens}
        markets = [
            Market("perp", row.name, row.name, None, row) for row in perps.universe
        ]
        for pair in spot.universe:
            base, quote = pair.tokens
            if base not in tokens or quote not in tokens:
                raise InvalidResponseError(
                    "Hyperliquid spot pair references an unknown token"
                )
            markets.append(Market("spot", pair.name, tokens[base], tokens[quote], pair))
        return markets

    def discover_wallets(self, coins: tuple[str, ...], limit: int) -> list[str]:
        participants: Counter[str] = Counter()
        for coin in coins:
            for trade in self._read("recentTrades", _TRADES, coin=coin):
                participants.update(
                    wallet.lower() for wallet in trade.users if wallet != _ZERO_WALLET
                )
        return [wallet for wallet, _ in participants.most_common(limit)]

    def trader(self, wallet: str) -> Trader:
        wallet = wallet_address(wallet)
        return Trader(wallet, self._read("userRole", _ROLE, user=wallet))

    def fill_page(self, wallet: str, start_ms: int, end_ms: int) -> FillPage:
        if not 0 <= start_ms <= end_ms < 2**63:
            raise ValueError("Expected an ordered millisecond window")
        fills = self._read(
            "userFillsByTime",
            _FILLS,
            user=wallet_address(wallet),
            startTime=start_ms,
            endTime=end_ms,
            aggregateByTime=False,
        )
        if any(not start_ms <= fill.time <= end_ms for fill in fills):
            raise InvalidResponseError(
                "Hyperliquid fill timestamp is outside the requested window"
            )
        reached_end = len(fills) < _PAGE_LIMIT
        return FillPage(
            fills,
            end_ms if reached_end else max(fill.time for fill in fills),
            reached_end,
        )
