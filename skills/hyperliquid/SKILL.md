---
name: hyperliquid
description: Use or extend this repo's Hyperliquid REST client for public API reads and fixtures. Covers endpoint payloads, mainnet and testnet, pagination, and retry behavior.
---

# Hyperliquid REST

- Import `HyperliquidClient` from `league_api` and use it as a context manager. For a public read, call `client.request("POST", "/info", json={"type": "allMids"})`. No API key is required. The request's `type` determines the response shape. Read the corresponding section of the [Info endpoint documentation](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint).
- Set `HYPERLIQUID_BASE_URL=https://api.hyperliquid-testnet.xyz` for a testnet smoke check. For account reads, use the actual account address in the selected endpoint payload. For time-range pagination, follow the endpoint's `startTime` rule and handle the page boundary in the caller. [Official API overview](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api)
- The shared transport retries `POST /info` because it is a read. Treat `/exchange` and signing as a separate task. Keep wallet signing keys out of this slice's environment. [Rate limits](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits) · [Signing](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/signing)
