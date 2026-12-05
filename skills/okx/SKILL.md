---
name: okx
description: Use or extend this repo's OKX V5 REST client for public and signed reads and fixtures. Covers regional origins, demo keys, signing bytes, response envelopes, and rate limits.
---

# OKX V5 REST

- Import `OKXClient` from `league_api`. Public reads such as `client.request("GET", "/api/v5/public/time")` need no credentials. For private reads, construct `OKXCredentials` from `OKX_API_KEY`, `OKX_SECRET_KEY`, and `OKX_PASSPHRASE` and pass it to the client. Use the REST origin specified for the account region. Demo keys require `demo=True`, which sends `x-simulated-trading: 1`. [OKX V5 guide](https://my.okx.com/docs-v5/en/)
- Sign the exact encoded path and query and the exact body bytes with a fresh UTC millisecond timestamp on each attempt. Keep the full response envelope available to the caller. A nonzero top-level `code` signals an API failure even with HTTP 200. Code `50011` is a rate limit. [REST authentication](https://my.okx.com/docs-v5/en/#rest-authentication) · [Rate limits](https://my.okx.com/docs-v5/en/#overview-rate-limits)
