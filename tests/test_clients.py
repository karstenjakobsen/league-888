from base64 import b64encode
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from hmac import digest
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

import httpx
from pydantic import SecretStr

from league_api import EToroClient, HyperliquidClient, OKXClient
from league_api.http import (
    AuthenticationError,
    InvalidResponseError,
    RateLimitError,
    ResponseError,
    TransportError,
)
from league_api.okx import OKXCredentials


class ClientTests(TestCase):
    def test_hyperliquid_info_retries_and_exchange_does_not(self) -> None:
        attempts: list[str] = []

        def send(request: httpx.Request) -> httpx.Response:
            attempts.append(request.url.path)
            if len(attempts) == 1:
                raise httpx.ReadTimeout("timed out", request=request)
            if request.url.path == "/info":
                self.assertEqual(request.content, b'{"type":"allMids"}')
                return httpx.Response(200, json={"BTC": "52000"})
            return httpx.Response(503)

        with (
            HyperliquidClient(transport=httpx.MockTransport(send)) as client,
            patch("league_api.http.sleep") as wait,
        ):
            info = client.request("post", "/info", json={"type": "allMids"})
            with self.assertRaises(ResponseError):
                client.request("POST", "/exchange", json={"action": {}})
            wait.assert_called_once_with(0.25)

        self.assertEqual(info.data, {"BTC": "52000"})
        self.assertEqual(attempts, ["/info", "/info", "/exchange"])

    def test_etoro_auth_pagination_and_retry_after(self) -> None:
        uuids: list[UUID] = []

        def send(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.params["page"], "2")
            self.assertEqual(request.headers["x-api-key"], "app-key")
            self.assertEqual(request.headers["x-user-key"], "user-key")
            uuids.append(UUID(request.headers["x-request-id"]))
            if len(uuids) == 1:
                return httpx.Response(429, headers={"Retry-After": "2"})
            return httpx.Response(
                200, json={"items": [], "page": 2}, headers={"X-Total-Pages": "3"}
            )

        with (
            EToroClient(
                "app-key", "user-key", transport=httpx.MockTransport(send)
            ) as client,
            patch("league_api.http.sleep") as wait,
        ):
            response = client.request("GET", "/api/v1/example", params={"page": 2})
            wait.assert_called_once_with(2.0)
        self.assertEqual(response.data, {"items": [], "page": 2})
        self.assertEqual(response.headers["x-total-pages"], "3")
        self.assertEqual(len(set(uuids)), 2)

    def test_okx_signs_the_exact_request_and_preserves_envelope(self) -> None:
        credentials = OKXCredentials(
            api_key=SecretStr("api-key"),
            secret_key=SecretStr("secret"),
            passphrase=SecretStr("phrase"),
        )
        wire_path = b"/api/v5/example?cursor=a%2Bb"
        wire_body = b'{"instId":"BTC-USDT"}'
        envelope = {"code": "0", "msg": "", "data": [{"value": "1"}], "cursor": "next"}

        def send(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.headers["ok-access-key"], "api-key")
            self.assertEqual(request.headers["ok-access-passphrase"], "phrase")
            self.assertEqual(request.headers["x-simulated-trading"], "1")
            timestamp = request.headers["ok-access-timestamp"]
            datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ")
            self.assertEqual(request.url.raw_path, wire_path)
            self.assertEqual(request.content, wire_body)
            signature = b64encode(
                digest(
                    b"secret",
                    timestamp.encode() + b"POST" + wire_path + wire_body,
                    "sha256",
                )
            )
            self.assertEqual(request.headers["ok-access-sign"], signature.decode())
            return httpx.Response(200, json=envelope)

        with OKXClient(
            credentials, demo=True, transport=httpx.MockTransport(send)
        ) as client:
            response = client.request(
                "POST",
                "/api/v5/example",
                params={"cursor": "a+b"},
                json={"instId": "BTC-USDT"},
            )
        self.assertEqual(response.data, envelope)

    def test_okx_maps_application_errors_and_bounds_retries(self) -> None:
        def send(request: httpx.Request) -> httpx.Response:
            self.assertNotIn("ok-access-key", request.headers)
            code = request.url.params["code"]
            return httpx.Response(
                200, json={"code": code, "msg": "echoed credentials", "data": []}
            )

        with (
            OKXClient(transport=httpx.MockTransport(send)) as client,
            patch("league_api.http.sleep") as wait,
        ):
            with self.assertRaises(AuthenticationError) as auth:
                client.request("GET", "/api/v5/public/time", params={"code": "50113"})
            self.assertEqual(auth.exception.code, "50113")
            wait.assert_not_called()
            with self.assertRaises(RateLimitError) as rate:
                client.request("GET", "/api/v5/public/time", params={"code": "50011"})
            self.assertEqual(rate.exception.code, "50011")
            self.assertNotIn("echoed credentials", str(rate.exception))
            self.assertEqual(wait.call_count, 2)

    def test_retry_after_date_over_limit_stops_without_sleeping(self) -> None:
        later = format_datetime(datetime.now(UTC) + timedelta(minutes=2), usegmt=True)

        def send(_: httpx.Request) -> httpx.Response:
            return httpx.Response(429, headers={"Retry-After": later})

        with (
            HyperliquidClient(transport=httpx.MockTransport(send)) as client,
            patch("league_api.http.sleep") as wait,
        ):
            with self.assertRaises(RateLimitError) as rate:
                client.request("POST", "/info", json={"type": "allMids"})
            wait.assert_not_called()
        self.assertGreater(rate.exception.retry_after or 0, 100)

    def test_malformed_provider_responses_are_not_retried(self) -> None:
        with (
            HyperliquidClient(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, text="broken")
                )
            ) as hyperliquid,
            EToroClient(
                "app-key",
                "user-key",
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, text="broken")
                ),
            ) as etoro,
            OKXClient(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, json={"code": "0", "msg": ""})
                )
            ) as okx,
            patch("league_api.http.sleep") as wait,
        ):
            for client, method, path in [
                (hyperliquid, "POST", "/info"),
                (etoro, "GET", "/api/v1/watchlists"),
                (okx, "GET", "/api/v5/public/time"),
            ]:
                with (
                    self.subTest(provider=client.provider),
                    self.assertRaises(InvalidResponseError),
                ):
                    client.request(method, path)
            wait.assert_not_called()

    def test_http_errors_and_transport_failures_omit_secrets(self) -> None:
        def send(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/timeout":
                raise httpx.ReadTimeout(str(request.url), request=request)
            return httpx.Response(401, text=request.headers["x-api-key"])

        with EToroClient(
            "app-secret", "user-secret", transport=httpx.MockTransport(send)
        ) as client:
            with (
                self.assertRaises(AuthenticationError) as auth,
                patch("league_api.http.sleep") as wait,
            ):
                client.request("GET", "/private", params={"token": "url-secret"})
            wait.assert_not_called()
            with self.assertRaises(TransportError) as transport:
                client.request("GET", "/timeout?token=url-secret", retryable=False)
        self.assertNotIn("secret", str(auth.exception))
        self.assertNotIn("secret", str(transport.exception))

    def test_credentials_cannot_follow_redirects_or_use_an_absolute_endpoint(
        self,
    ) -> None:
        destinations: list[str] = []

        def send(request: httpx.Request) -> httpx.Response:
            destinations.append(request.url.host)
            return httpx.Response(
                302, headers={"Location": "https://unrelated.example/path"}
            )

        with EToroClient(
            "app-key", "user-key", transport=httpx.MockTransport(send)
        ) as client:
            with self.assertRaises(ValueError):
                client.request("GET", "https://unrelated.example/path")
            with self.assertRaises(ResponseError):
                client.request("GET", "/api/v1/watchlists")
        self.assertEqual(destinations, ["public-api.etoro.com"])
