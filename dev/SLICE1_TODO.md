# Slice 1 TODO

Build one repo-internal API library with shared HTTP code and generic REST clients for Hyperliquid, eToro, and OKX. See [SLICE1.md](SLICE1.md).

## Project setup

- [x] Bootstrap a single Python 3.14 `uv` project with `.venv`, `uv.lock`, and Ruff. Verify that `make setup` installs the locked development dependencies and `make check` runs linting and formatting checks.
- [x] Create one importable internal library with shared HTTP code and a module per provider.
- [x] Enable strict type checking and add type checking and fixture tests to the Makefile.
- [x] Document the credential variables in [`.env.example`](../.env.example) and add a vendor skill for [Hyperliquid](../sklls/hyperliquid/SKILL.md), [eToro](../sklls/etoro/SKILL.md), and [OKX](../sklls/okx/SKILL.md).

## Shared HTTP transport

- [x] Implement a reusable REST transport with explicit timeouts and typed errors for transport failures, unsuccessful responses, authentication failures, and rate limits.
- [x] Bound retries for transient failures and rate limits. Honor `Retry-After` when supplied and expose the last failure when retrying would exceed the policy. Make eligibility explicit per operation so Hyperliquid's read-only `POST` requests can retry. Surface authentication and response validation failures immediately.
- [x] Keep credentials in headers and URLs out of client errors and request logs.

## Provider clients

- [x] Implement generic request methods for Hyperliquid, eToro, and OKX. Let callers supply the endpoint, query parameters, and request body as appropriate.
- [x] Handle authentication, request conventions, and provider error envelopes in each client. Use Pydantic for defined protocol structures and return endpoint payloads and available pagination metadata to callers.

## Verification

- [x] Add representative fixtures for each client. Verify request construction, successful responses, pagination metadata where applicable, rate limits, and malformed responses.
- [x] Test shared HTTP behavior for transient failures, retry exhaustion, `Retry-After`, authentication failures, and credential redaction. Include a retryable Hyperliquid read `POST` and a request that is ineligible for retry.
- [x] Configure GitLab CI to install from the lockfile on Python 3.14 and run Ruff, strict type checking, and the fixture tests.
- [x] Run read-only smoke requests against Hyperliquid and OKX public endpoints.
- [ ] Add eToro read credentials to `.env` and run `make smoke`. Set all three OKX credential variables to exercise an authenticated OKX read as well.
