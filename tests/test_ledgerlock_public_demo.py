"""Public Live AI admission and provider accounting with synthetic requests only."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from ledgerlock import api, production
from ledgerlock.investigator import Investigator
from ledgerlock.models import now
from ledgerlock.production import PUBLIC_DEMO_COOKIE
from ledgerlock.provider import LiveProvider, LiveSettings
from ledgerlock.scenarios import SCENARIOS
from ledgerlock.serve import _prepare_ephemeral
from ledgerlock.store import LIVE_WINDOW_SECONDS, CaseLimit, InvestigationStore
from test_ledgerlock_live import MODEL, SECRET, adaptive

ORIGIN = "https://ledgerlock.example.test"


@pytest.fixture
def public_demo(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGERLOCK_PRODUCTION", "1")
    monkeypatch.setenv("LEDGERLOCK_ALLOWED_HOSTS", "ledgerlock.example.test")
    monkeypatch.setenv("LEDGERLOCK_ENABLE_LIVE", "0")
    monkeypatch.setenv("LEDGERLOCK_ENABLE_PUBLIC_DEMO", "1")
    monkeypatch.setenv("LEDGERLOCK_PUBLIC_DEMO_DAILY_REQUEST_BUDGET", "120")
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_URL", "https://integrate.api.nvidia.com/v1/")
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_MODEL", "test/synthetic-model")
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_API_KEY", "fixture-sensitive-provider-key")
    return tmp_path / "ledgerlock.sqlite"


def owner(browser):
    return {"Authorization": "Bearer " + browser.post("/api/sessions").json()["session_token"], "Origin": ORIGIN}


def start(browser, headers, scenario="coordinated", mode="public_live_ai", **fields):
    return browser.post("/api/investigations", headers=headers, json={"mode": mode, "scenario": scenario, **fields})


def mock_provider(monkeypatch, status):
    provider_calls = []

    def reply(request):
        provider_calls.append(request.url.path)
        return httpx.Response(status, json={"error": "provider-sensitive-error"})

    def factory(settings, **kwargs):
        return LiveProvider(settings, transport=httpx.MockTransport(reply), **kwargs)

    monkeypatch.setattr(api, "LiveProvider", factory)
    return provider_calls


def test_disabled_by_default_and_ephemeral_storage_fails_closed(public_demo, monkeypatch):
    monkeypatch.delenv("LEDGERLOCK_ENABLE_PUBLIC_DEMO")
    with TestClient(api.create_app(public_demo), base_url=ORIGIN) as browser:
        assert browser.get("/api/capabilities").json() == {"live_ai": False}
        assert start(browser, owner(browser)).status_code == 403
    monkeypatch.setenv("LEDGERLOCK_ENABLE_PUBLIC_DEMO", "1")
    with pytest.raises(RuntimeError, match="persistent storage"):
        _prepare_ephemeral("RENDER_EXTERNAL_HOSTNAME")
    monkeypatch.setenv("LEDGERLOCK_PUBLIC_DEMO_DAILY_REQUEST_BUDGET", "0")
    with pytest.raises(ValueError, match="DAILY_REQUEST_BUDGET"):
        api.create_app(public_demo)


def test_public_access_scope_and_browser_quota_shared_across_bearers(public_demo, monkeypatch):
    monkeypatch.setattr(production, "monotonic", lambda: 120)
    calls = mock_provider(monkeypatch, 401)
    with TestClient(api.create_app(public_demo), base_url=ORIGIN) as browser:
        first = owner(browser)
        assert start(browser, first).status_code == 403
        caps = browser.get("/api/capabilities")
        assert caps.json() == {"live_ai": False, "public_demo": {
            "remaining": 2, "limit": 2, "daily_budget_exhausted": False}}
        assert all(part in caps.headers["set-cookie"] for part in (PUBLIC_DEMO_COOKIE, "HttpOnly", "Secure", "SameSite=strict"))
        assert browser.get("/operator").status_code == 404
        assert start(browser, first, mode="live_ai").status_code == 403
        assert start(browser, {}, scenario="legitimate").status_code == 401
        assert start(browser, first, prompt="arbitrary").status_code == 422
        assert start(browser, first, scenario="custom-financial-data").status_code == 422
        assert start(browser, {**first, "Origin": "https://foreign.test"}).status_code == 403
        accepted = start(browser, first)
        assert accepted.status_code == 202
        duplicate = start(browser, first)
        assert duplicate.status_code == 200 and duplicate.json()["id"] == accepted.json()["id"]
        assert browser.get("/api/capabilities").json()["public_demo"]["remaining"] == 1
        second = owner(browser)
        case_url = "/api/investigations/" + accepted.json()["id"]
        assert browser.get(case_url, headers=second).status_code == 404
        case = browser.get(case_url, headers=first)
        assert case.json()["status"] == "incomplete"
        assert case.json()["run"]["mode"] == "live_ai"
        assert case.json()["run"]["stop_reason"] == "provider_auth"
        assert "provider-sensitive-error" not in case.text
        assert "fixture-sensitive-provider-key" not in case.text + caps.text + browser.get("/assets/dashboard.js").text
        assert start(browser, second, "legitimate").status_code == 202
        limited = start(browser, owner(browser), "inconclusive")
        assert limited.status_code == 429 and "browser allowance" in limited.json()["detail"]
        assert browser.get("/api/capabilities").json()["public_demo"]["remaining"] == 0
        assert len(calls) == 2


def test_request_budget_counts_attempts_and_stops_retry_across_restart(public_demo, monkeypatch):
    monkeypatch.setenv("LEDGERLOCK_PUBLIC_DEMO_DAILY_REQUEST_BUDGET", "1")
    calls = mock_provider(monkeypatch, 503)
    with TestClient(api.create_app(public_demo), base_url=ORIGIN) as browser:
        browser.get("/api/capabilities")
        headers = owner(browser)
        started = start(browser, headers)
        assert started.status_code == 202
        result = browser.get("/api/investigations/" + started.json()["id"], headers=headers).json()
        assert result["status"] == "incomplete"
        assert result["run"]["stop_reason"] == "public_demo_budget"
        assert result["run"]["model_requests"] == 1
        assert len(calls) == 1
        cookies = browser.cookies
    with TestClient(api.create_app(public_demo), base_url=ORIGIN, cookies=cookies) as restarted:
        assert restarted.get("/api/capabilities").json()["public_demo"] == {
            "remaining": 1, "limit": 2, "daily_budget_exhausted": True}
        exhausted = start(restarted, owner(restarted), "legitimate")
        assert exhausted.status_code == 429 and "daily" in exhausted.json()["detail"]
    with sqlite3.connect(public_demo) as db:
        db.execute("UPDATE public_demo_requests SET created_at=?", (now().timestamp() - LIVE_WINDOW_SECONDS - 1,))
    assert InvestigationStore(public_demo, production=True).charge_public_demo_request(1)


def test_public_rate_limit_cannot_be_reset_with_bearer_or_forwarded_address(public_demo, monkeypatch):
    monkeypatch.setattr(production, "monotonic", lambda: 120)
    calls = mock_provider(monkeypatch, 401)
    with TestClient(api.create_app(public_demo), base_url=ORIGIN) as browser:
        browser.get("/api/capabilities")
        headers = owner(browser)
        assert start(browser, headers).status_code == 202
        for _ in range(3):
            assert start(browser, headers).status_code == 200
        limited = start(browser, {**owner(browser), "X-Forwarded-For": "192.0.2.80"}, "legitimate")
        assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
        assert "start rate" in limited.json()["detail"]
        assert len(calls) == 1


def test_public_synthetic_investigation_completes_with_mocked_model(public_demo, monkeypatch):
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_MODEL", MODEL)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_API_KEY", SECRET)
    monkeypatch.setenv("LEDGERLOCK_MAX_OUTPUT_TOKENS", "4096")

    def factory(settings, **kwargs):
        return LiveProvider(settings, transport=httpx.MockTransport(adaptive), **kwargs)

    monkeypatch.setattr(api, "LiveProvider", factory)
    with TestClient(api.create_app(public_demo), base_url=ORIGIN) as browser:
        browser.get("/api/capabilities")
        headers = owner(browser)
        accepted = start(browser, headers)
        assert accepted.status_code == 202
        case = browser.get(accepted.headers["location"], headers=headers).json()
        assert case["status"] == "needs_review"
        assert case["run"]["mode"] == "live_ai"
        assert case["run"]["stop_reason"] == "workflow_complete"
        with sqlite3.connect(public_demo) as db:
            assert db.execute("SELECT count(*) FROM public_demo_requests").fetchone()[0] == case["run"]["model_requests"]
            assert db.execute("SELECT count(*) FROM live_usage").fetchone()[0] == 0


def test_provider_budget_is_atomic_across_connections(public_demo):
    store = InvestigationStore(public_demo, production=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        charged = list(pool.map(store.charge_public_demo_request, [3] * 12))
    assert charged.count(True) == 3


def test_public_and_operator_share_one_concurrent_live_slot(public_demo):
    store = InvestigationStore(public_demo, production=True)
    settings = LiveSettings.from_env()

    def new_live_case():
        case = Investigator(SCENARIOS["coordinated"]).new_case()
        case.run.mode = "live_ai"
        case.run.model = settings.model
        return case

    def admit(public_start):
        owner_id = store.authenticate(store.open_session().session_token)
        demo = (store.open_public_demo_browser(), 120) if public_start else None
        case = new_live_case()
        try:
            store.insert(owner_id, case, public_demo=demo)
        except CaseLimit as error:
            return str(error)
        return "accepted"

    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = list(pool.map(admit, [True, True, False]))
    assert outcomes.count("accepted") == 1
    assert outcomes.count("another live investigation is running") == 2
