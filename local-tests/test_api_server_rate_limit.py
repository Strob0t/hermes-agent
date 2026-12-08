"""Tests of the opt-in rate limit and /v2 aliases port (fork finding 317da66d5885) in the API server.

With ``gateway.api_server.rate_limit_per_minute: N`` (N > 0) the API server counts requests per client
IP in a sliding 60 s window and answers 429 from request N+1 on. The client IP is the peer address;
``X-Forwarded-For`` counts only when the peer is in ``gateway.api_server.trusted_proxies`` (or, when
that key is absent or empty, in the env ``HERMES_TRUSTED_PROXIES``). With ``v2_aliases: true`` the
routes ``GET /v2/health`` and ``GET /v2/models`` use the /v1 handlers. All keys are read once at
server init and are off by default. The tests show:
 - with the default config, 100 requests give no 429 and /v2/health is not routed;
 - with limit 5, request 6 from 1 IP gets 429 (with Retry-After) and another IP is not limited;
 - X-Forwarded-For from an untrusted peer is ignored; from a trusted proxy it is the bucket key;
 - the env fallback works only when the config key is empty;
 - with v2_aliases on, /v2/health gives the same answer as /health and /v2/models is routed;
 - the limiter drops stale buckets and caps the bucket count.
aiohttp is an optional extra, so the tests use a small stand-in for ``web``.
Each test uses its own temporary HERMES_HOME.
"""
import asyncio
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gateway.platforms import api_server
from gateway.platforms.api_server import APIServerAdapter


class _JsonResponse:
    def __init__(self, payload, status=200, headers=None):
        self.payload = payload
        self.status = status
        self.headers = headers or {}


class _StandinWeb:
    """The ``web`` surface used by the middleware and the health handler."""

    @staticmethod
    def middleware(func):
        return func

    @staticmethod
    def json_response(payload, status=200, headers=None):
        return _JsonResponse(payload, status, headers)


def request(remote="10.0.0.1", headers=None):
    return SimpleNamespace(remote=remote, headers=headers or {})


async def _ok(req):
    return _JsonResponse({"ok": True})


class _Case(unittest.TestCase):
    config_text = ""
    env = {}

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="hermes-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        env = patch.dict(os.environ, {"HERMES_HOME": self.home, "TERMINAL_ENV": "local", **self.env})
        env.start()
        self.addCleanup(env.stop)
        if "HERMES_TRUSTED_PROXIES" not in self.env:
            os.environ.pop("HERMES_TRUSTED_PROXIES", None)
        web = patch.object(api_server, "web", _StandinWeb)
        web.start()
        self.addCleanup(web.stop)
        if self.config_text:
            Path(self.home, "config.yaml").write_text(self.config_text, encoding="utf-8")
        from gateway.config import PlatformConfig
        self.api = APIServerAdapter(PlatformConfig(enabled=True, extra={"key": "test-key"}))

    def middleware(self):
        if self.api._rate_limiter is None:
            return None
        return api_server._make_rate_limit_middleware(self.api._rate_limiter, self.api._trusted_proxies)

    def hit(self, mw, **kwargs):
        return asyncio.run(mw(request(**kwargs), _ok)).status

    def routes(self):
        return {(m, p): h for m, p, h in self.api._http_route_table()}


class DefaultConfigTest(_Case):
    def test_no_limiter_and_no_v2_routes(self):
        self.assertIsNone(self.api._rate_limiter)
        self.assertIsNone(self.middleware())
        routes = self.routes()
        self.assertIn(("GET", "/health"), routes)
        self.assertNotIn(("GET", "/v2/health"), routes)
        self.assertNotIn(("GET", "/v2/models"), routes)

    def test_limiter_with_big_limit_would_not_matter_but_default_is_off(self):
        mw = api_server._make_rate_limit_middleware(api_server._RateLimiter(10**6), frozenset())
        self.assertEqual({self.hit(mw) for _ in range(100)}, {200})


class LimitTest(_Case):
    config_text = "gateway:\n  api_server:\n    rate_limit_per_minute: 5\n"

    def test_sixth_request_is_limited_and_other_ip_is_not(self):
        mw = self.middleware()
        self.assertEqual([self.hit(mw) for _ in range(5)], [200] * 5)
        resp = asyncio.run(mw(request(), _ok))
        self.assertEqual(resp.status, 429)
        self.assertEqual(resp.headers["Retry-After"], "60")
        self.assertEqual(resp.payload["error"]["type"], "rate_limit_error")
        self.assertEqual(self.hit(mw, remote="10.0.0.2"), 200)

    def test_forwarded_for_from_untrusted_peer_is_ignored(self):
        mw = self.middleware()
        for i in range(5):
            self.assertEqual(self.hit(mw, headers={"X-Forwarded-For": f"1.1.1.{i}"}), 200)
        self.assertEqual(self.hit(mw, headers={"X-Forwarded-For": "1.1.1.99"}), 429)


class TrustedProxyTest(_Case):
    config_text = ("gateway:\n  api_server:\n    rate_limit_per_minute: 2\n"
                   "    trusted_proxies: ['192.168.1.1']\n")

    def test_forwarded_for_from_trusted_proxy_is_the_key(self):
        mw = self.middleware()
        proxy = {"remote": "192.168.1.1"}
        self.assertEqual(self.hit(mw, headers={"X-Forwarded-For": "7.7.7.7"}, **proxy), 200)
        self.assertEqual(self.hit(mw, headers={"X-Forwarded-For": "7.7.7.7"}, **proxy), 200)
        self.assertEqual(self.hit(mw, headers={"X-Forwarded-For": "7.7.7.7"}, **proxy), 429)
        self.assertEqual(self.hit(mw, headers={"X-Forwarded-For": "8.8.8.8"}, **proxy), 200)

    def test_env_is_ignored_when_key_is_set(self):
        with patch.dict(os.environ, {"HERMES_TRUSTED_PROXIES": "10.0.0.1"}):
            self.assertEqual(APIServerAdapter._resolve_trusted_proxies(), frozenset({"192.168.1.1"}))


class EnvFallbackTest(_Case):
    config_text = "gateway:\n  api_server:\n    rate_limit_per_minute: 1\n"
    env = {"HERMES_TRUSTED_PROXIES": "192.168.1.1, 192.168.1.2"}

    def test_env_used_when_key_is_empty(self):
        mw = self.middleware()
        hdr = {"X-Forwarded-For": "7.7.7.7"}
        self.assertEqual(self.hit(mw, remote="192.168.1.2", headers=hdr), 200)
        self.assertEqual(self.hit(mw, remote="192.168.1.1", headers=hdr), 429)


class V2AliasTest(_Case):
    config_text = "gateway:\n  api_server:\n    v2_aliases: true\n"

    def test_v2_routes_use_the_v1_handlers(self):
        routes = self.routes()
        self.assertEqual(routes[("GET", "/v2/health")], routes[("GET", "/health")])
        self.assertEqual(routes[("GET", "/v2/models")], routes[("GET", "/v1/models")])
        a = asyncio.run(routes[("GET", "/v2/health")](request()))
        b = asyncio.run(routes[("GET", "/health")](request()))
        self.assertEqual((a.status, a.payload), (b.status, b.payload))
        self.assertIsNone(self.api._rate_limiter)


class LimiterCleanupTest(unittest.TestCase):
    def test_stale_buckets_are_dropped_and_count_is_capped(self):
        limiter = api_server._RateLimiter(5, window_seconds=60, max_buckets=3)
        for i in range(6):
            limiter.check(f"ip{i}")
        limiter._buckets["old"] = [0.0]
        limiter._cleanup(limiter._last_cleanup + 1)
        self.assertNotIn("old", limiter._buckets)
        self.assertEqual(len(limiter._buckets), 3)


if __name__ == "__main__":
    unittest.main()
