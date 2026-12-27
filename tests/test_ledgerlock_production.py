"""Public-mode smoke tests using the isolated application and synthetic fixtures."""

import hashlib
import json
import sqlite3
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from ledgerlock import api
from ledgerlock.investigator import Investigator
from ledgerlock.models import now
from ledgerlock.production import OPERATOR_COOKIE, PublicControls
from ledgerlock.provider import LiveProvider
from ledgerlock.scenarios import SCENARIOS
from ledgerlock.store import CaseLimit, InvestigationStore
from test_ledgerlock_live import adaptive

HOST = "ledgerlock.example.test"
ORIGIN = "https://" + HOST
CODE = "t" * 43  # A fixture, never a deployed operator code.


@pytest.fixture
def production(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGERLOCK_PRODUCTION", "1")
    monkeypatch.setenv("LEDGERLOCK_ALLOWED_HOSTS", HOST)
    monkeypatch.setenv("LEDGERLOCK_ENABLE_LIVE", "0")
    return tmp_path / "ledgerlock.sqlite"


def client(path):
    return TestClient(api.create_app(path), base_url=ORIGIN)


def session(browser):
    response = browser.post("/api/sessions")
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["session_token"]}


def enable_live(monkeypatch):
    monkeypatch.setenv("LEDGERLOCK_ENABLE_LIVE", "1")
    monkeypatch.setenv("LEDGERLOCK_OPERATOR_CODE_SHA256", hashlib.sha256(CODE.encode()).hexdigest())
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_URL", "https://integrate.api.nvidia.com/v1/")
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_MODEL", "test/structured-tool-model")
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_API_KEY", "mock-secret-never-serialized")
    monkeypatch.setenv("LEDGERLOCK_MAX_OUTPUT_TOKENS", "8192")
    monkeypatch.setenv("LEDGERLOCK_MAX_MODEL_CALLS", "50")
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_TIMEOUT_S", "60")
    monkeypatch.setenv("LEDGERLOCK_RUN_TIMEOUT_S", "300")


def test_public_scenarios_routes_refresh_and_process_restart(production):
    with client(production) as browser:
        assert browser.get("/").status_code == 200
        assert browser.get("/assets/dashboard.js").status_code == 200
        assert browser.get("/assets/index.html").status_code == 404
        assert browser.get("/assets/.env").status_code == 404
        assert browser.get("/healthz").json() == {"status": "ok"}
        assert browser.get("/readyz").json() == {"status": "ready"}
        assert browser.get("/api/capabilities").json() == {"live_ai": False}
        assert browser.get("/operator").status_code == 404
        assert len(browser.get("/api/scenarios").json()) == 3
        for route in ("/api/stop", "/api/payments", "/api/approve", "/admin", "/connectors", "/docs"):
            assert browser.get(route).status_code == 404
            assert browser.post(route).status_code == 404
        assert not any("/payment" in path or "/operator" in path for path in browser.get("/openapi.json").json()["paths"])
        owner, stranger = session(browser), session(browser)
        cases = {}
        for scenario, status in [("coordinated", "needs_review"), ("legitimate", "completed"), ("inconclusive", "needs_review")]:
            body = {"scenario": scenario}
            response = browser.post("/api/investigations", json=body, headers=owner)
            assert response.status_code == 201
            case = response.json()
            assert case["status"] == status and case["run"]["mode"] == "deterministic"
            cases[scenario] = case["id"]
            base = f"/api/investigations/{case['id']}"
            for suffix in ("", "/events", "/evidence", "/graph", "/verification-tasks"):
                assert browser.get(base + suffix, headers=owner).status_code == 200
                assert browser.get(base + suffix, headers=stranger).status_code == 404
                assert browser.get(base + suffix).status_code == 401
        duplicate = browser.post("/api/investigations", json={"scenario": "coordinated"}, headers=owner)
        assert duplicate.status_code == 200 and duplicate.json()["id"] == cases["coordinated"]
        base = f"/api/investigations/{cases['coordinated']}"
        task, = browser.get(base + "/verification-tasks", headers=owner).json()
        review_url = f"{base}/verification-tasks/{task['id']}/review"
        assert browser.post(review_url, json={"outcome": "confirmed"}, headers=stranger).status_code == 404
        assert browser.post(review_url, json={"outcome": "inconclusive"}, headers=owner).status_code == 200
    with client(production) as restarted:
        assert restarted.get(base, headers=owner).json()["status"] == "reviewed"
        assert restarted.get(base + "/verification-tasks", headers=owner).json()[0]["review"]["outcome"] == "inconclusive"
        assert restarted.get(base, headers=stranger).status_code == 404


def test_live_requires_operator_cookie_and_token_throughout(production, monkeypatch):
    enable_live(monkeypatch)

    def provider(settings):
        assert settings.provider == "nvidia_nim" and settings.output_tokens == 4096 and settings.model_calls == 24
        return LiveProvider(settings, transport=httpx.MockTransport(adaptive))

    monkeypatch.setattr(api, "LiveProvider", provider)
    with client(production) as browser:
        owner = session(browser)
        body = {"mode": "live_ai", "scenario": "coordinated"}
        assert browser.get("/api/capabilities").json() == {"live_ai": False}
        assert browser.post("/api/investigations", json=body, headers={**owner, "X-Forwarded-For": "127.0.0.1"}).status_code == 403
        assert browser.post("/operator", data={"code": CODE}, headers={"Origin": "https://other.test"}).status_code == 403
        assert browser.post("/operator", data={"code": "bad"}, headers={"Origin": ORIGIN}).status_code == 401
        login = browser.post("/operator", data={"code": CODE}, headers={"Origin": ORIGIN}, follow_redirects=False)
        assert login.status_code == 303
        assert all(value in login.headers["set-cookie"] for value in (OPERATOR_COOKIE, "Secure", "HttpOnly", "SameSite=strict", "Path=/"))
        assert CODE not in login.headers["set-cookie"]
        assert browser.get("/api/capabilities").json() == {"live_ai": True}
        assert browser.post("/api/investigations", json=body).status_code == 401
        run = browser.post("/api/investigations", json=body, headers=owner)
        assert run.status_code == 202
        result = browser.get(run.headers["location"], headers=owner).json()
        assert result["run"]["mode"] == "live_ai" and result["status"] == "needs_review"
        assert result["run"]["stop_reason"] == "workflow_complete"
        assert "mock-secret-never-serialized" not in json.dumps(result)
        assert browser.post("/operator/logout", headers={"Origin": ORIGIN}, follow_redirects=False).status_code == 303
        assert browser.post("/api/investigations", json=body, headers=owner).status_code == 403


def test_operator_form_preserves_https_origin_behind_tls_proxy(production, monkeypatch):
    enable_live(monkeypatch)
    # Render serves HTTPS to browsers and forwards HTTP with the public Host to Uvicorn.
    with TestClient(api.create_app(production), base_url=f"http://{HOST}") as browser:
        page = browser.get("/operator", headers={"X-Forwarded-Proto": "https"})
        assert page.status_code == 200
        assert page.headers["referrer-policy"] == "same-origin"
        assert "form-action 'self'" in page.headers["content-security-policy"]
        assert browser.get("/").headers["referrer-policy"] == "no-referrer"

        response = browser.post("/operator", data={"code": CODE},
                                headers={"Origin": ORIGIN, "X-Forwarded-Proto": "https"},
                                follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert all(flag in response.headers["set-cookie"] for flag in (OPERATOR_COOKIE, "Secure", "HttpOnly",
                                                                         "SameSite=strict", "Path=/"))

        forwarded = {"Origin": ORIGIN, "Host": "untrusted.test", "X-Forwarded-Host": HOST}
        assert browser.post("/operator", data={"code": CODE}, headers=forwarded).status_code == 400


@pytest.mark.parametrize("path", ("/operator", "/operator/logout"))
@pytest.mark.parametrize("origin", (None, "null", "https://other.test", f"http://{HOST}"))
def test_operator_forms_reject_untrusted_or_opaque_origins(production, monkeypatch, path, origin):
    enable_live(monkeypatch)
    headers = {"X-Forwarded-Host": "other.test", "X-Forwarded-Proto": "https"}
    if origin is not None:
        headers["Origin"] = origin
    with client(production) as browser:
        response = browser.post(path, data={"code": CODE}, headers=headers, follow_redirects=False)
        assert response.status_code == 403
        assert response.json() == {"detail": "origin is not authorized"}
        assert "set-cookie" not in response.headers


def test_live_provider_failure_is_reported_without_fallback(production, monkeypatch):
    enable_live(monkeypatch)
    monkeypatch.setattr(api, "LiveProvider", lambda cfg: LiveProvider(cfg, transport=httpx.MockTransport(
        lambda _: httpx.Response(401, json={"error": "private-provider-response"}))))
    with client(production) as browser:
        browser.post("/operator", data={"code": CODE}, headers={"Origin": ORIGIN})
        accepted = browser.post("/api/investigations", headers=session(browser),
                                json={"mode": "live_ai", "scenario": "coordinated"})
        # The case bearer remains required even while operator access is active.
        assert browser.get(accepted.headers["location"]).status_code == 401
    with sqlite3.connect(production) as db:
        body, = db.execute("SELECT body FROM investigations").fetchone()
        case = json.loads(body)
        assert case["status"] == "incomplete" and case["run"]["mode"] == "live_ai"
        assert case["run"]["stop_reason"] == "provider_auth"
        assert "private-provider-response" not in body


def test_production_security_headers_rate_limits_and_input_limits(production, monkeypatch):
    original = PublicControls.allow

    def allowance(self, bucket, identity, limit):
        return original(self, bucket, identity, {"sessions": 2}.get(bucket, limit))

    monkeypatch.setattr(PublicControls, "allow", allowance)
    with client(production) as browser:
        root = browser.get("/")
        for name in ("strict-transport-security", "referrer-policy", "permissions-policy", "content-security-policy"):
            assert name in root.headers
        assert root.headers["cache-control"] == "no-store"
        assert browser.get("/api/scenarios", headers={"Host": "untrusted.test"}).status_code == 400
        assert browser.post("/api/sessions", headers={"Origin": "https://untrusted.test"}).status_code == 403
        preflight = browser.options("/api/sessions", headers={"Origin": "https://untrusted.test", "Access-Control-Request-Method": "POST"})
        assert "access-control-allow-origin" not in preflight.headers
        owner = session(browser)
        oversized = browser.post("/api/investigations", headers=owner, content=b"x" * 4097)
        assert oversized.status_code == 413 and oversized.headers["cache-control"] == "no-store"
        bad = browser.post("/api/investigations", headers=owner, json={"scenario": "private-invalid-input"})
        assert bad.json() == {"detail": "invalid request"}
        session(browser)
        limited = browser.post("/api/sessions", headers={"X-Forwarded-For": "192.0.2.10"})
        assert limited.status_code == 429 and limited.headers["retry-after"] == "60"


def test_persistent_quota_concurrency_retention_and_interruption(production, monkeypatch):
    import ledgerlock.store as store_module

    monkeypatch.setattr(store_module, "LIVE_DAILY_STARTS", 1)
    db = InvestigationStore(production, production=True)
    grant = db.open_session()
    owner = db.authenticate(grant.session_token)
    stranger = db.authenticate(db.open_session().session_token)
    case = Investigator(SCENARIOS["coordinated"]).new_case()
    case.run.mode = "live_ai"
    case.run.deadline_at = now() - timedelta(seconds=11)
    other = case.model_copy(deep=True, update={"id": "5" * 32})
    assert db.insert(owner, case) is None
    assert db.insert(owner, other).id == case.id
    with pytest.raises(CaseLimit, match="another live"):
        db.insert(stranger, other)
    reopened = InvestigationStore(production, production=True)
    assert reopened.get(owner, case.id).run.stop_reason == "interrupted"
    with pytest.raises(CaseLimit, match="daily live"):
        reopened.insert(stranger, other)
    with sqlite3.connect(production) as conn:
        conn.execute("UPDATE demo_sessions SET expires_at=? WHERE id=?", (now().timestamp() - 311, owner))
    reopened.open_session()
    assert reopened.authenticate(grant.session_token) is None
    with sqlite3.connect(production) as conn:
        assert conn.execute("SELECT count(*) FROM investigations").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM run_admissions").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM live_usage").fetchone()[0] == 1
