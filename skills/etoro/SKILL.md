---
name: etoro
description: Use or extend this repo's eToro Public API REST client for authenticated reads and fixtures. Covers the two required keys, correlation IDs, and endpoint response shapes.
---

# eToro Public API

- Import `EToroClient` from `league_api` and construct it with `ETORO_API_KEY` and `ETORO_USER_KEY`. Select Read permission for the user key and match its Demo or Real environment to the endpoint. The client sends both keys and creates a UUID for `x-request-id` on every attempt. [Authentication](https://api-portal.etoro.com/getting-started/authentication)
- Use a relative `/api/v1/...` path. `client.request("GET", "/api/v1/watchlists")` is the read-only smoke request. Preserve the endpoint's JSON and any pagination fields for the caller. Use the endpoint documentation for available query parameters. [Official API docs](https://api-portal.etoro.com/) · [Market data search example](https://api-portal.etoro.com/guides/get-instrument-id)
- Treat HTTP 429 as a rate limit and let the shared retry policy handle eligible requests. eToro applies quotas per user key. [Rate limits](https://api-portal.etoro.com/getting-started/rate-limits)
