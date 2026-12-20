"""Tests for the cost-protection limits on /api/analyze.

Run from the backend directory:
    uv run --with pytest pytest
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

import limits
import server
from limits import DailyLimit, RateLimiter, client_ip_from_headers


# ---------- RateLimiter (per visitor, sliding window) ----------


def test_rate_limiter_allows_up_to_limit_then_blocks():
    now = [1000.0]
    rl = RateLimiter(max_requests=3, window_seconds=3600, clock=lambda: now[0])
    assert [rl.allow("a") for _ in range(4)] == [True, True, True, False]


def test_rate_limiter_is_per_key():
    rl = RateLimiter(max_requests=1, window_seconds=3600, clock=lambda: 0.0)
    assert rl.allow("a") is True
    assert rl.allow("b") is True
    assert rl.allow("a") is False


def test_rate_limiter_window_slides():
    now = [0.0]
    rl = RateLimiter(max_requests=1, window_seconds=60, clock=lambda: now[0])
    assert rl.allow("a") is True
    now[0] = 59.0
    assert rl.allow("a") is False
    now[0] = 61.0
    assert rl.allow("a") is True


def test_rate_limiter_zero_disables():
    rl = RateLimiter(max_requests=0, window_seconds=60, clock=lambda: 0.0)
    assert all(rl.allow("a") for _ in range(100))


# ---------- DailyLimit (all visitors combined) ----------


def test_daily_limit_blocks_after_limit_and_resets_next_day():
    day = ["2026-12-20"]
    dl = DailyLimit(max_per_day=2, today=lambda: day[0])
    assert [dl.allow() for _ in range(3)] == [True, True, False]
    day[0] = "2026-12-21"
    assert dl.allow() is True


def test_daily_limit_zero_disables():
    dl = DailyLimit(max_per_day=0, today=lambda: "d")
    assert all(dl.allow() for _ in range(100))


# ---------- Client IP ----------


def test_client_ip_uses_last_forwarded_for_entry():
    # The platform's proxy appends the real client IP; earlier entries can be faked by the client
    assert client_ip_from_headers("1.1.1.1, 203.0.113.9", "10.0.0.1") == "203.0.113.9"


def test_client_ip_falls_back_to_socket_address():
    assert client_ip_from_headers(None, "127.0.0.1") == "127.0.0.1"
    assert client_ip_from_headers("", None) == "unknown"


# ---------- Endpoint behaviour ----------


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    calls = []

    async def fake_analysis(code, language=None, filename=None):
        calls.append(code)
        return server.SecurityReport(summary="ok", issues=[]), "Python"

    monkeypatch.setattr(server, "run_security_analysis", fake_analysis)
    monkeypatch.setattr(server, "MAX_CODE_CHARS", 50)
    monkeypatch.setattr(server, "rate_limiter", RateLimiter(max_requests=2, window_seconds=3600))
    monkeypatch.setattr(server, "daily_limit", DailyLimit(max_per_day=100))
    monkeypatch.setattr(server, "analysis_slots", asyncio.Semaphore(2))
    c = TestClient(server.app)
    c.calls = calls
    return c


def test_oversized_code_rejected_with_413_and_not_analyzed(client):
    r = client.post("/api/analyze", json={"code": "x" * 51})
    assert r.status_code == 413
    assert "50" in r.json()["detail"]
    assert client.calls == []


def test_code_at_limit_accepted(client):
    assert client.post("/api/analyze", json={"code": "x" * 50}).status_code == 200


def test_per_visitor_rate_limit_returns_429(client):
    assert client.post("/api/analyze", json={"code": "a=1"}).status_code == 200
    assert client.post("/api/analyze", json={"code": "a=1"}).status_code == 200
    r = client.post("/api/analyze", json={"code": "a=1"})
    assert r.status_code == 429
    assert "hour" in r.json()["detail"]
    assert len(client.calls) == 2


def test_rate_limit_is_per_forwarded_ip(client):
    for _ in range(2):
        client.post("/api/analyze", json={"code": "a=1"}, headers={"X-Forwarded-For": "198.51.100.1"})
    r = client.post("/api/analyze", json={"code": "a=1"}, headers={"X-Forwarded-For": "198.51.100.2"})
    assert r.status_code == 200


def test_daily_limit_returns_429(client, monkeypatch):
    monkeypatch.setattr(server, "daily_limit", DailyLimit(max_per_day=1))
    assert client.post("/api/analyze", json={"code": "a=1"}).status_code == 200
    r = client.post("/api/analyze", json={"code": "a=1"}, headers={"X-Forwarded-For": "198.51.100.7"})
    assert r.status_code == 429
    assert "today" in r.json()["detail"]


def test_invalid_requests_do_not_use_up_quota(client):
    for _ in range(5):
        assert client.post("/api/analyze", json={"code": "   "}).status_code == 400
        assert client.post("/api/analyze", json={"code": "x" * 51}).status_code == 413
    assert client.post("/api/analyze", json={"code": "a=1"}).status_code == 200


def test_busy_server_returns_503(client, monkeypatch):
    busy = asyncio.Semaphore(1)
    asyncio.run(busy.acquire())  # the only slot is taken
    monkeypatch.setattr(server, "analysis_slots", busy)
    r = client.post("/api/analyze", json={"code": "a=1"})
    assert r.status_code == 503


def test_health_is_not_rate_limited(client):
    for _ in range(10):
        assert client.get("/health").status_code == 200


def test_env_int_reads_environment(monkeypatch):
    monkeypatch.setenv("SOME_LIMIT", "7")
    assert limits.env_int("SOME_LIMIT", 3) == 7
    monkeypatch.setenv("SOME_LIMIT", "not-a-number")
    assert limits.env_int("SOME_LIMIT", 3) == 3
    monkeypatch.delenv("SOME_LIMIT")
    assert limits.env_int("SOME_LIMIT", 3) == 3
