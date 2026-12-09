"""Tests of the opt-in read-timeout stop of the local server fingerprint (finding 4afb56571f81).

``agent.local_probe_stop_on_read_timeout`` (default off): a ReadTimeout in ``detect_local_server_type``
ends the probe waterfall. The verdict stays in memory only and the host is not blackholed.
The tests show:
 - default off: a ReadTimeout on every path still tries one path per server type;
 - key on: one request, no disk cache write, no blackhole, one more probe after the failure TTL;
 - key on: fast 404 answers still try all 5 paths.
"""
from unittest.mock import patch

import httpx
import pytest

from agent import model_metadata
from hermes_cli.config_defaults import DEFAULT_CONFIG

URL = "http://10.0.0.93:30080/v1"
ROOT = "http://10.0.0.93:30080"
ALL_PATHS = ["/api/v1/models", "/api/tags", "/v1/props", "/props", "/version"]


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    model_metadata._endpoint_blackhole_cache.clear()
    model_metadata._endpoint_probe_path_cache.clear()
    monkeypatch.setattr(model_metadata, "_local_probe_disk_cache_path", lambda: tmp_path / "probes.json", raising=False)
    yield
    model_metadata._endpoint_blackhole_cache.clear()
    model_metadata._endpoint_probe_path_cache.clear()


def _serve(monkeypatch, handler):
    requests = []

    def respond(request):
        requests.append(request.url.path)
        return handler(request)

    real_client = httpx.Client
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    return requests


def _timeout(request):
    raise httpx.ReadTimeout("server did not answer", request=request)


def _set_key(value):
    cfg = {"agent": {"local_probe_stop_on_read_timeout": value}}
    return patch("hermes_cli.config.load_config", return_value=cfg)


def test_default_is_off():
    assert DEFAULT_CONFIG["agent"]["local_probe_stop_on_read_timeout"] is False


def test_off_runs_full_waterfall_on_read_timeout(monkeypatch):
    requests = _serve(monkeypatch, _timeout)
    with _set_key(False):
        assert model_metadata.detect_local_server_type(URL) is None
    assert requests == ["/api/v1/models", "/api/tags", "/v1/props", "/version"]


def test_on_read_timeout_stops_waterfall_and_caches_in_memory_only(monkeypatch, tmp_path):
    requests = _serve(monkeypatch, _timeout)
    with _set_key(True):
        assert model_metadata.detect_local_server_type(URL) is None
        assert requests == ["/api/v1/models"]
        assert model_metadata._endpoint_blackholed(URL) is False
        assert not (tmp_path / "probes.json").exists()

        assert model_metadata.detect_local_server_type(URL) is None
        assert requests == ["/api/v1/models"]

        model_metadata._endpoint_probe_path_cache[ROOT] = (
            None, model_metadata.time.monotonic() - model_metadata._ENDPOINT_PROBE_FAILURE_TTL_SECONDS - 1)
        assert model_metadata.detect_local_server_type(URL) is None
    assert requests == ["/api/v1/models", "/api/v1/models"]


def test_on_not_found_still_tries_all_paths(monkeypatch):
    requests = _serve(monkeypatch, lambda request: httpx.Response(404, request=request))
    with _set_key(True):
        assert model_metadata.detect_local_server_type(URL) is None
    assert requests == ALL_PATHS
