"""Dedicated, synthetic-only LedgerLock API. No AP routes are mounted."""

import asyncio
import logging
import os
import re
import sqlite3
from contextlib import asynccontextmanager, suppress
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qs

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Path as ApiPath, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send

from .investigator import Investigator
from .models import (
    CaseEvidence, CaseStatus, ExecutionMode, Graph, Investigation, InvestigationStatus, Outcome, RunEvent,
    ScenarioId, ScenarioInfo, StrictModel, VerificationTask, now,
)
from .provider import ConfigurationError, LiveProvider, LiveSettings
from .production import OPERATOR_COOKIE, OPERATOR_TTL, PUBLIC_DEMO_COOKIE, ProductionBoundary, PublicControls
from .scenarios import SCENARIOS
from .store import PUBLIC_DEMO_RUN_LIMIT, RECOVERY_GRACE, CaseLimit, Conflict, InvestigationStore, NotFound, SessionGrant

Id = Annotated[str, ApiPath(pattern=r"^[0-9a-f]{32}$")]
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
bearer = HTTPBearer(auto_error=False)
STATIC = Path(__file__).with_name("static")
PUBLIC_ASSETS = {"dashboard.css", "dashboard.js", "network.js", "icons.svg", "shield.svg"}
LOGGER = logging.getLogger(__name__)


class DemoHTTPBoundary:
    """Limit structured request bodies and keep demo session responses out of caches."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def no_cache(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        if scope["method"] != "POST":
            await self.app(scope, receive, no_cache)
            return
        body = bytearray()
        try:
            async with asyncio.timeout(5):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > 4096:
                        await JSONResponse({"detail": "request too large"}, status_code=413)(scope, receive, no_cache)
                        return
                    body.extend(chunk)
                    if not message.get("more_body"):
                        break
        except TimeoutError:
            headers = {"Connection": "close"} if scope.get("http_version") == "1.1" else None
            await JSONResponse({"detail": "request body timeout"}, status_code=408, headers=headers)(scope, receive, no_cache)
            return

        pending = True

        async def read_body():
            nonlocal pending
            if pending:
                pending = False
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, read_body, no_cache)


class StartRequest(StrictModel):
    scenario: ScenarioId
    mode: Literal["deterministic", "live_ai", "public_live_ai"] = "deterministic"


class PublicDemoAvailability(StrictModel):
    remaining: int
    limit: int = PUBLIC_DEMO_RUN_LIMIT
    daily_budget_exhausted: bool


class ReviewRequest(StrictModel):
    outcome: Outcome


class EventPage(StrictModel):
    mode: ExecutionMode
    status: InvestigationStatus
    events: list[RunEvent]
    next_after: int
    has_more: bool


def _loopback(request: Request) -> bool:
    try:
        return bool(request.client and ip_address(request.client.host).is_loopback)
    except ValueError:
        return False


def create_app(db_path: Path | None = None) -> FastAPI:
    public = PublicControls() if os.environ.get("LEDGERLOCK_PRODUCTION") == "1" else None
    path = db_path or Path(os.environ.get("LEDGERLOCK_DB") or ".ledgerlock/investigations.sqlite")
    if public and not path.is_absolute():
        raise ValueError("Public mode requires an absolute LEDGERLOCK_DB on a persistent volume")
    store = InvestigationStore(path, production=public is not None)
    active_live: Investigation | None = None

    async def sweep_sessions() -> None:
        while True:
            await asyncio.sleep(300)
            try:
                await asyncio.to_thread(store.prune)
            except sqlite3.Error:
                LOGGER.warning("LedgerLock retention sweep failed")

    @asynccontextmanager
    async def lifespan(_app):
        if not public:
            yield
            return
        await asyncio.to_thread(store.prune)
        task = asyncio.create_task(sweep_sessions())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="LedgerLock AI", summary="Synthetic financial investigations", docs_url=None, redoc_url=None,
                  lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "invalid request"}, status_code=422)

    @app.exception_handler(NotFound)
    async def missing(_request: Request, _exc: NotFound) -> JSONResponse:
        return JSONResponse({"detail": "case or task not found"}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_request: Request, exc: Conflict) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(CaseLimit)
    async def case_limit(_request: Request, exc: CaseLimit) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=429, headers={"Retry-After": "60"})

    def owner(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)], request: Request) -> str:
        token = credentials.credentials if credentials else ""
        session_id = store.authenticate(token) if TOKEN.fullmatch(token) else None
        if session_id is None:
            raise HTTPException(401, "valid demo session required", headers={"WWW-Authenticate": "Bearer"})
        if public and not public.allow("owner", session_id, 160):
            raise HTTPException(429, "session request rate exceeded", headers={"Retry-After": "60"})
        return session_id

    def live_allowed(request: Request) -> bool:
        if public:
            return public.live_enabled and public.is_operator(request.cookies.get(OPERATOR_COOKIE, ""))
        return os.environ.get("LEDGERLOCK_ENABLE_LIVE") == "1" and _loopback(request)

    def public_demo_token(request: Request) -> str:
        token = request.cookies.get(PUBLIC_DEMO_COOKIE, "")
        return token if TOKEN.fullmatch(token) else ""

    @app.get("/healthz", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    def readiness() -> dict[str, str]:
        try:
            store.check_ready()
        except sqlite3.Error:
            raise HTTPException(503, "service is not ready") from None
        return {"status": "ready"}

    if public:
        @app.get("/operator", include_in_schema=False)
        def operator(request: Request) -> HTMLResponse:
            if not public.live_enabled:
                raise HTTPException(404, "not found")
            content = ('<p>Operator access is active. <a href="/">Open LedgerLock AI</a>.</p>'
                       '<form method="post" action="/operator/logout"><button>Sign out</button></form>'
                       if live_allowed(request) else
                       '<form method="post"><label>Private operator code '
                       '<input name="code" type="password" required maxlength="43" autocomplete="off">'
                       '</label> <button>Sign in</button></form>')
            return HTMLResponse('<!doctype html><html lang="en"><meta charset="utf-8">'
                                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                                '<title>LedgerLock AI operator</title><h1>LedgerLock AI operator</h1>' + content)

        @app.post("/operator", include_in_schema=False)
        async def operator_login(request: Request) -> RedirectResponse:
            if not public.live_enabled:
                raise HTTPException(404, "not found")
            if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
                raise HTTPException(415, "unsupported request format")
            try:
                fields = parse_qs((await request.body()).decode("ascii"), max_num_fields=1)
            except ValueError:
                raise HTTPException(400, "invalid request") from None
            token = public.log_in(fields.get("code", [""])[0])
            if token is None:
                raise HTTPException(401, "operator access denied")
            response = RedirectResponse("/", status_code=303)
            response.set_cookie(OPERATOR_COOKIE, token, max_age=OPERATOR_TTL, secure=True, httponly=True, samesite="strict")
            return response

        @app.post("/operator/logout", include_in_schema=False)
        async def operator_logout(request: Request) -> RedirectResponse:
            public.log_out(request.cookies.get(OPERATOR_COOKIE, ""))
            response = RedirectResponse("/", status_code=303)
            response.delete_cookie(OPERATOR_COOKIE, secure=True, httponly=True, samesite="strict")
            return response

    @app.get("/", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/api/capabilities")
    def capabilities(request: Request, response: Response) -> dict[str, bool | PublicDemoAvailability]:
        operator_live = live_allowed(request)
        public_demo = public is not None and public.public_demo_enabled
        if not operator_live and not public_demo:
            return {"live_ai": False}
        try:
            LiveSettings.from_env()
        except ConfigurationError:
            return {"live_ai": False}
        result: dict[str, bool | PublicDemoAvailability] = {"live_ai": operator_live}
        if public is not None and public_demo:
            remaining, exhausted = store.public_demo_status(public_demo_token(request), public.public_demo_budget)
            if remaining is None and not exhausted:
                peer = request.client.host if request.client else "unknown"
                if not (public.allow("public_demo_browsers", "all", 60)
                        and public.allow("public_demo_browser_peer", peer, 20)):
                    return result
                try:
                    token = store.open_public_demo_browser()
                except CaseLimit:
                    return result
                response.set_cookie(PUBLIC_DEMO_COOKIE, token, secure=True, httponly=True, samesite="strict")
                remaining = PUBLIC_DEMO_RUN_LIMIT
            result["public_demo"] = PublicDemoAvailability(
                remaining=PUBLIC_DEMO_RUN_LIMIT if remaining is None else remaining,
                daily_budget_exhausted=exhausted,
            )
        return result

    @app.get("/api/scenarios", response_model=list[ScenarioInfo])
    def scenarios() -> list[ScenarioInfo]:
        return [ScenarioInfo(id=s.id, title=s.title) for s in SCENARIOS.values()]

    @app.post("/api/sessions", status_code=201)
    def open_session() -> SessionGrant:
        return store.open_session()

    async def execute(investigator: Investigator, case: Investigation, session: str) -> None:
        nonlocal active_live
        # The synchronous demo returns the final snapshot. Live clients poll during provider calls.
        def checkpoint(current: Investigation) -> None:
            store.checkpoint(session, current)

        try:
            await investigator.run(case, checkpoint if investigator.live else None)
        finally:
            try:
                store.finish(session, case)
            except Conflict:
                # An expired run reclaimed by the store cannot overwrite the recovered result.
                pass
            finally:
                if investigator.live:
                    if active_live is case:
                        active_live = None
                    await investigator.live.client.close()

    @app.post("/api/investigations", response_model=CaseStatus, status_code=201, responses={202: {"model": CaseStatus}})
    async def start(body: StartRequest, request: Request, response: Response, background: BackgroundTasks,
                    session: str = Depends(owner)) -> CaseStatus:
        nonlocal active_live
        provider = None
        demo_admission = None
        if public and not (public.allow("starts_global", "all", 90) and public.allow("starts", session, 8)):
            raise HTTPException(429, "investigation start rate exceeded", headers={"Retry-After": "60"})
        if body.mode in {"live_ai", "public_live_ai"}:
            if body.mode == "public_live_ai":
                if not public or not public.public_demo_enabled:
                    raise HTTPException(403, "public Live AI is disabled")
                token = public_demo_token(request)
                if not token:
                    raise HTTPException(403, "open the dashboard to initialize a public Live AI browser session")
                peer = request.client.host if request.client else "unknown"
                if not (public.allow("public_demo_starts", "all", 12)
                        and public.allow("public_demo_peer", peer, 4)):
                    raise CaseLimit("public Live AI start rate exceeded")
                demo_admission = (token, public.public_demo_budget)
            elif not live_allowed(request):
                raise HTTPException(403, "live AI is disabled for this request")
            if not public and active_live and active_live.run.deadline_at and now() < active_live.run.deadline_at + RECOVERY_GRACE:
                raise HTTPException(429, "another live investigation is running")
            try:
                settings = LiveSettings.from_env()
                if public:
                    output = min(4096, settings.output_tokens)
                    reasoning = settings.nvidia_reasoning_budget
                    settings = settings.model_copy(update={"output_tokens": output,
                                                           "nvidia_reasoning_budget": min(reasoning, output - 1) if reasoning else None,
                                                           "model_calls": min(24, settings.model_calls),
                                                           "steps": min(28, settings.steps),
                                                           "tool_calls": min(36, settings.tool_calls),
                                                           "retries": min(1, settings.retries)})
                if demo_admission is not None:
                    budget = demo_admission[1]

                    async def charge_request() -> bool:
                        return await asyncio.to_thread(store.charge_public_demo_request, budget)

                    provider = LiveProvider(settings, charge_request=charge_request)
                else:
                    provider = LiveProvider(settings)
            except ConfigurationError:
                raise HTTPException(503, "live AI provider configuration is unavailable") from None
        investigator = Investigator(SCENARIOS[body.scenario], provider=provider)
        case = investigator.new_case()
        try:
            existing = store.insert(session, case, public_demo=demo_admission)
        except Exception:
            if provider:
                await provider.client.close()
            raise
        if existing is not None:
            if provider:
                await provider.client.close()
            response.status_code = 202 if existing.status == "running" else 200
            response.headers["Location"] = f"/api/investigations/{existing.id}"
            return existing
        if provider:
            active_live = case
            response.status_code = 202
            response.headers["Location"] = f"/api/investigations/{case.id}"
            background.add_task(execute, investigator, case, session)
        else:
            await execute(investigator, case, session)
        return case

    @app.get("/api/investigations/{case_id}", response_model=CaseStatus)
    def status(case_id: Id, session: str = Depends(owner)) -> CaseStatus:
        return store.get(session, case_id)

    @app.get("/api/investigations/{case_id}/events")
    def events(case_id: Id, after: Annotated[int, Query(ge=0)] = 0,
               limit: Annotated[int, Query(ge=1, le=100)] = 50, session: str = Depends(owner)) -> EventPage:
        case = store.get(session, case_id)
        timeline = case.run.timeline
        page = timeline[after:after + limit]
        cursor = page[-1].sequence if page else after
        return EventPage(mode=case.run.mode, status=case.status, events=page, next_after=cursor,
                         has_more=cursor < len(timeline))

    @app.get("/api/investigations/{case_id}/evidence")
    def evidence(case_id: Id, session: str = Depends(owner)) -> CaseEvidence:
        case = store.get(session, case_id)
        return CaseEvidence(evidence=case.evidence, findings=case.findings)

    @app.get("/api/investigations/{case_id}/graph")
    def graph(case_id: Id, session: str = Depends(owner)) -> Graph:
        return store.get(session, case_id).graph

    @app.get("/api/investigations/{case_id}/verification-tasks")
    def verification_tasks(case_id: Id, session: str = Depends(owner)) -> list[VerificationTask]:
        return store.get(session, case_id).tasks

    @app.post("/api/investigations/{case_id}/verification-tasks/{task_id}/review")
    def review(case_id: Id, task_id: Id, body: ReviewRequest, session: str = Depends(owner)) -> VerificationTask:
        return store.review(session, case_id, task_id, body.outcome)

    if public:
        @app.api_route("/assets/{filename}", methods=["GET", "HEAD"], include_in_schema=False)
        def public_asset(filename: str) -> FileResponse:
            if filename not in PUBLIC_ASSETS:
                raise HTTPException(404, "not found")
            return FileResponse(STATIC / filename)
    else:
        app.mount("/assets", StaticFiles(directory=STATIC), name="ledgerlock_assets")
    app.add_middleware(DemoHTTPBoundary)
    if public:
        app.add_middleware(ProductionBoundary, controls=public)
    return app
