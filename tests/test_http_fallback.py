"""curl first, httpx as the fallback -- and a host that only answers httpx stops paying for curl."""

import subprocess
import types

import pytest

from market_recap.sources import http


@pytest.fixture
def wire(monkeypatch):
    """A fake curl and a fake httpx; returns the call log and the knobs."""
    calls = []
    state = {"curl": "hang", "httpx": "ok"}

    def run(args, capture_output):
        calls.append("curl")
        if state["curl"] == "ok":
            return types.SimpleNamespace(returncode=0, stdout=b"curl", stderr=b"")
        code = "000" if state["curl"] == "hang" else "500"
        return types.SimpleNamespace(returncode=28 if code == "000" else 22, stdout=b"",
                                     stderr=f"curl: failed\n{http._STATUS_PREFIX}{code}".encode())

    def httpx_get(url, headers, timeout):
        calls.append("httpx")
        if state["httpx"] != "ok":
            raise RuntimeError("httpx refused")
        return b"httpx"

    monkeypatch.setattr(http, "_CURL", "/usr/bin/curl")
    monkeypatch.setattr(http, "_HTTPX_FIRST", set())
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(http, "_httpx_get", httpx_get)
    return calls, state


def test_a_host_that_hangs_curl_but_answers_httpx_goes_to_httpx_first(wire):
    calls, _ = wire
    assert http.get_bytes("https://api.nasdaq.com/a") == b"httpx"
    assert calls == ["curl", "httpx"]
    calls.clear()
    assert http.get_bytes("https://api.nasdaq.com/b") == b"httpx"
    assert calls == ["httpx"]                      # no 45s of curl timeouts any more
    calls.clear()
    http.get_bytes("https://fred.stlouisfed.org/x")  # another host still starts with curl
    assert calls[0] == "curl"


def test_an_http_error_from_curl_is_not_a_reason_to_skip_it(wire):
    calls, state = wire
    state["curl"] = "http500"
    http.get_bytes("https://example.org/a")
    calls.clear()
    http.get_bytes("https://example.org/b")
    assert calls == ["curl", "httpx"]


def test_the_host_is_forgotten_when_httpx_fails_there(wire):
    calls, state = wire
    http.get_bytes("https://api.nasdaq.com/a")
    state.update(curl="ok", httpx="refused")
    calls.clear()
    assert http.get_bytes("https://api.nasdaq.com/b") == b"curl"
    assert calls == ["httpx", "curl"] and "api.nasdaq.com" not in http._HTTPX_FIRST
