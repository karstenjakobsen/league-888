# Slice 1 — Internal API library and three REST clients

Build one Python library for use inside this repository. It contains a shared HTTP transport and generic REST clients for Hyperliquid, eToro, and OKX. Use Python 3.14, `uv`, a local `.venv`, Ruff, a Makefile, and GitLab CI. Use strict typing and Pydantic for protocol structures with a defined schema.

Callers choose the endpoint, query parameters, and request body. Each client handles its provider's authentication, request conventions, and response envelope where applicable. Callers control when to request additional pages and retain access to provider pagination metadata.

The shared transport handles timeouts, typed errors, credential redaction, and bounded retries for transient failures and rate limits. It honors `Retry-After` within the retry policy and surfaces authentication and response validation failures immediately. Retry eligibility follows the operation's semantics, including Hyperliquid reads that use `POST`.

Slice 2 uses these clients for provider-specific data collection, the shared roster, and per-player history. Seven-player selections and weights belong to the match layer.

**Done when** CI verifies the shared transport and each client against representative fixtures, including rate limits and malformed responses, and a read-only smoke check retrieves real data from each provider using credentials where required.

> I think that a datawarehouse approach is not a bad idea. Start by getting traders and their history foreach vendor like etoro hyper etc using a cursor and hash. Then it’s easier to see the common overlap in data between vendors . Good ? Bad idea?

**Good idea. I’d make Slice 1 a small SQLite warehouse that preserves each vendor’s data in its original shape.** Then use actual records from Hyperliquid, eToro, and OKX to decide what belongs in the shared fighter, opponent, and bout models.

The main thing I’d separate is **the cursor, the source ID, and the hash**. They solve different problems.

| Field | What it does |
|---|---|
| **Cursor or checkpoint** | Tracks how far we’ve synced for each vendor, data stream, and trader where applicable. Use the vendor’s cursor when available, or a time range with a small overlap so we can pick up late records. |
| **Source record ID** | Identifies the same fill, trade, or position across syncs, scoped to its vendor and stream. |
| **Payload hash** | Tells us whether a record’s contents changed. A position can keep the same ID while its size, stop, or status changes. |

I’d start with two tables, **`source_records`** and **`sync_state`**. Keep the vendor payload, record type, source ID when available, payload hash, source timestamp when available, and observation time. Persist each fetched page and its checkpoint in one SQLite transaction so a failed run can safely resume. For snapshot feeds, preserve when the snapshot was observed. Two identical snapshots taken hours apart can both tell us something about how long an exposure persisted.

Then compare **what the records actually let us reconstruct**. Can we tell when exposure opened, increased, decreased, flipped, and closed? Do we know the size and price at each change? A Hyperliquid fill and an OKX closed position can both contribute to a bout history, but they offer different evidence for replaying a **Follow** or **Counter** strategy. That distinction should carry into the game layer.

**Slice 1 is done when** we can import a small roster and available history from each vendor, resume an interrupted import, rerun it without duplicating source events, and produce a coverage table showing what each feed supports. **Slice 2** can then turn that evidence into fighters, opponents, and bouts, with partial histories marked where the source leaves gaps.

> But could this not be potentially million users on each platform ? How do we decide ?

Yes. A platform could have millions of accounts, but **the number of traders you discover and the number whose full history you collect should be two different decisions**. The first slice needs enough data to compare vendors and build a playable roster. I’d start with **around 20 traders per platform**.

### How I’d choose the first 20

- **10 representative traders** across the instruments and trading styles the platform exposes. Include different activity levels, holding periods, and recent results. Sample within those groups so the first roster isn’t just the top of a leaderboard.
- **5 edge cases** to test the importer. Look for very active traders, long-held positions, partial closes, and sparse histories. The goal is to find where a vendor’s data stops being sufficient to reconstruct a bout.
- **5 wildcard slots** for wallets or profiles you explicitly want to inspect. Keep this path so you can add a fighter without waiting for them to appear in discovery.

Use a shared initial backfill window, say **30 days where available**, and record the coverage you actually got. One trader might have a complete month, while another might hit the vendor’s history cap after two days. The agent should be able to see that difference on the fighter card.

### How it scales after that

| Tier | What we collect | What moves a trader into it |
|---|---|---|
| **Discovered** | Source ID and whatever summary the vendor returns cheaply | Appears in a discovery feed or is added manually |
| **Scouted** | Recent history and a coverage check | Chosen for the initial sample or requested by a manager |
| **Active** | Incremental sync at the cadence required for the match | Drafted into an upcoming or ongoing match |

If five teams draft the same fighter, **sync that fighter once**. Give each vendor a request budget and prioritize active fighters ahead of scouting. A manager can request a new fighter by wallet or profile ID, and the league can make them draftable once their available data meets the match’s requirements.

That gives Slice 1 a concrete finish line: **import roughly 60 traders and report which sources let us reconstruct opens, size changes, and closes.** Let future roster growth follow what managers actually want to draft.

## First import — Hyperliquid data sample

On 2026-12-05, we used the existing REST client to fetch 15 public mainnet responses. The raw JSON, request parameters, and observation times from this one-off probe are in the local SQLite file `.cache/hyperliquid-sample-20261205T164322Z.sqlite3`, in the `source_samples` table.

| Data | Request | What came back |
|---|---|---|
| Markets | `meta`, `spotMeta` | 235 default perp entries, 361 spot market entries, and 525 spot tokens. Spot market rows reference token indices. For example, `@107` resolves to HYPE/USDC. |
| Trader discovery | `recentTrades` for BTC and ETH perps | 10 trades per market and 25 distinct wallet addresses in the buyer and seller fields. We sampled three active wallets from these trades. Two had role `user` and one `subAccount`. This discovery method favors recently active wallets. |
| Current exposure | `clearinghouseState` | The three wallets had 59, 1, and 0 current positions on the default perp venue, respectively. |
| Trader history | `userFillsByTime` with `aggregateByTime=false` | The first responses contained 2,000, 1,050, and 442 fills over a requested seven-day window ending at 16:43 UTC. The capped wallet's first page spanned only about 22 minutes. |
| Market history | `candleSnapshot` for BTC | 24 closed hourly candles with open, high, low, close, volume, trade count, and interval timestamps. |

The next fill page used the first page's latest millisecond timestamp as its inclusive `startTime`. It returned 2,000 rows, three of which overlapped the first page. That left 3,997 unique fills across the two pages for that wallet. Keep the inclusive boundary and deduplicate by network, wallet, coin, timestamp, and `tid`. The first page had only 837 distinct source `hash` values across 2,000 fills, so retain `hash` as transaction metadata and compute any payload digest separately. Record the observed first and last fill times and whether pagination stopped at a cap. [Hyperliquid fill and pagination docs](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint) · [Trade ID definition](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions)

The fills exposed `startPosition`, `dir`, `side`, `sz`, `px`, `fee`, `feeToken`, and `closedPnl`. We saw opens, closes, and position flips. One wallet also traded spot and had outcome activity. Keep amounts as decimal strings in the raw payloads and test exposure reconstruction on one perp market first. Use the candle series as market context and keep open-position snapshots timestamped separately.

To inspect the stored response types and page sizes, run this query against the sample database.

```sql
SELECT stream, observed_at, json_array_length(payload_json) AS array_items
FROM source_samples
ORDER BY rowid;
```

## Hyperliquid SQLite importer

The provider boundary lives in `league_data.hyperliquid`. `HyperliquidSource` reads and validates market metadata, wallet profiles, and individual fill pages through the existing REST client. `HyperliquidStore` persists them, and `sync_fills` handles a bounded run with a saved cursor.

```sh
uv run --locked python -m league_data.hyperliquid --pages 2
```

The command defaults to `.cache/hyperliquid.sqlite3` and an initial seven-day window per wallet. It samples up to three wallets from BTC and ETH recent trades on a fresh database. Later runs resume those wallets, and positional wallet addresses let you pick a different set. `--database` selects a mainnet database and `--days` sets the initial window for wallets without checkpoints. Public reads require no API keys.

The initial database contains 596 market entries and 19,502 distinct fills from five wallets. Three subaccounts stopped at the page budget and can resume from their saved cursors. The two regular wallets reached the end of their requested windows.

- `markets` keeps default perp and spot metadata, with spot token names resolved to base and quote. `traders` keeps the public wallet role and provider profile payload.
- `fills` keeps the raw fields, the transaction hash, a payload digest, and queryable price, size, direction, and starting position. A fill's key is wallet, millisecond time, coin, and trade ID within this mainnet database.
- `fill_sync_state` saves the next inclusive timestamp together with each page in one transaction. A run stops at its page budget, the requested window end, or an inclusive timestamp that cannot advance. The requested window and saved cursor describe what was scanned. Hyperliquid's retention limits how far that can reach. [Hyperliquid fill history](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint#retrieve-a-users-fills-by-time)

## BTC bout replay

Run `uv run --locked python -m league_data.hyperliquid.replay` to read the warehouse and emit a JSON report. The fighter-card fields are `fill_count`, `first_fill_at`, and `last_fill_at` per wallet. Three subaccounts each had nearly 10,000 fills over observed spans ranging from 53 minutes to 38 hours. The two regular wallets had fewer fills across roughly six to seven days. The report also lists unresolved symbols with their fill counts. In this sample 3,224 fills remain unresolved, including `xyz:XYZ100` and `xyz:CRCL`.

The first replay used 5,058 BTC fills across four wallets and found 175 bouts. Of those, 170 had both an observed open and close, three closed with the opening missing, and two were open at their last observed fill. The replay found 2,827 partial closes and 31 reversals, with no position discontinuities or unorderable batches in this sample.

Each event carries its fill ID, price, timestamp, and signed position before and after the change. A reversal closes the old bout and opens the new one at the same fill. For fills in the same millisecond, the replay follows the position chain. It flags ambiguous batches and position discontinuities as gaps. An empty `opened_at_ms` means the opening was outside the observed sequence. These fields give us a concrete basis for comparison with the evidence available from eToro and OKX. [Hyperliquid fill fields](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint)
