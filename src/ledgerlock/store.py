"""Separate transactionally updated SQLite case records and opaque demo sessions."""

import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from .models import Investigation, Outcome, ReviewerOutcome, RunEvent, StrictModel, VerificationTask, new_id, now

SESSION_TTL = timedelta(hours=8)
CASE_LIMIT = 12
RECOVERY_GRACE = timedelta(seconds=10)
LIVE_WINDOW_SECONDS = 24 * 60 * 60
LIVE_DAILY_STARTS = 6
PUBLIC_SESSION_LIMIT = 2048
PUBLIC_CASE_LIMIT = 2048
PUBLIC_RUN_GRACE_SECONDS = 310
PUBLIC_DEMO_RUN_LIMIT = 2


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    pass


class CaseLimit(ValueError):
    pass


class SessionGrant(StrictModel):
    session_token: str
    expires_in_seconds: int


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class InvestigationStore:
    def __init__(self, path: Path, *, production: bool = False):
        self.path = Path(path)
        self.production = production
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables - {"demo_sessions", "investigations", "run_admissions", "live_usage",
                         "public_demo_browsers", "public_demo_requests"}:
                raise ValueError("use a dedicated LedgerLock database")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS demo_sessions(
                    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS investigations(
                    id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES demo_sessions(id),
                    status TEXT NOT NULL, body TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS investigation_owner ON investigations(owner_id);
            """)
            if production:
                db.executescript("""
                    CREATE INDEX IF NOT EXISTS demo_session_expiry ON demo_sessions(expires_at);
                    CREATE TABLE IF NOT EXISTS run_admissions(
                        case_id TEXT PRIMARY KEY REFERENCES investigations(id) ON DELETE CASCADE,
                        owner_id TEXT NOT NULL, scenario TEXT NOT NULL, mode TEXT NOT NULL, created_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS admission_owner ON run_admissions(owner_id, created_at);
                    CREATE INDEX IF NOT EXISTS admission_mode ON run_admissions(mode, created_at);
                    CREATE TABLE IF NOT EXISTS live_usage(case_id TEXT PRIMARY KEY, created_at REAL NOT NULL);
                    CREATE TABLE IF NOT EXISTS public_demo_browsers(
                        token_hash TEXT PRIMARY KEY, expires_at REAL NOT NULL, runs INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS public_demo_requests(created_at REAL NOT NULL);
                    CREATE INDEX IF NOT EXISTS public_demo_request_time ON public_demo_requests(created_at);
                """)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def open_session(self) -> SessionGrant:
        token = secrets.token_urlsafe(32)
        with self._connect() as db:
            if self.production:
                db.execute("BEGIN IMMEDIATE")
                self._purge(db, now().timestamp())
                if db.execute("SELECT count(*) FROM demo_sessions").fetchone()[0] >= PUBLIC_SESSION_LIMIT:
                    raise CaseLimit("demo session capacity reached")
            db.execute("INSERT INTO demo_sessions VALUES (?,?,?)",
                       (new_id(), _digest(token), (now() + SESSION_TTL).timestamp()))
        return SessionGrant(session_token=token, expires_in_seconds=int(SESSION_TTL.total_seconds()))

    def authenticate(self, token: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT id FROM demo_sessions WHERE token_hash=? AND expires_at>?",
                             (_digest(token), now().timestamp())).fetchone()
        return row[0] if row else None

    def public_demo_status(self, token: str, budget: int) -> tuple[int | None, bool]:
        with self._connect() as db:
            timestamp = now().timestamp()
            row = db.execute("SELECT runs FROM public_demo_browsers WHERE token_hash=? AND expires_at>?",
                             (_digest(token), timestamp)).fetchone()
            exhausted = self._public_demo_requests(db, timestamp) >= budget
            return (PUBLIC_DEMO_RUN_LIMIT - row[0] if row else None), exhausted

    def open_public_demo_browser(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM public_demo_browsers WHERE expires_at <= ?", (now().timestamp(),))
            if db.execute("SELECT count(*) FROM public_demo_browsers").fetchone()[0] >= PUBLIC_SESSION_LIMIT:
                raise CaseLimit("public Live AI browser session capacity reached")
            db.execute("INSERT INTO public_demo_browsers(token_hash, expires_at) VALUES (?,?)",
                       (_digest(token), (now() + SESSION_TTL).timestamp()))
        return token

    @staticmethod
    def _public_demo_requests(db: sqlite3.Connection, timestamp: float) -> int:
        return db.execute("SELECT count(*) FROM public_demo_requests WHERE created_at > ?",
                          (timestamp - LIVE_WINDOW_SECONDS,)).fetchone()[0]

    def charge_public_demo_request(self, budget: int) -> bool:
        """Atomically charge each attempted provider call, including retries."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            timestamp = now().timestamp()
            if self._public_demo_requests(db, timestamp) >= budget:
                return False
            db.execute("INSERT INTO public_demo_requests VALUES (?)", (timestamp,))
        return True

    def insert(self, owner: str, case: Investigation, *,
               public_demo: tuple[str, int] | None = None) -> Investigation | None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            mode = "public_live_ai" if public_demo else case.run.mode
            if self.production:
                timestamp = now().timestamp()
                if public_demo:
                    token, budget = public_demo
                    row = db.execute("SELECT runs FROM public_demo_browsers WHERE token_hash=? AND expires_at>?",
                                     (_digest(token), timestamp)).fetchone()
                    if row is None:
                        raise Conflict("public Live AI browser session expired. Reload the dashboard")
                existing = self._admit(db, owner, case, mode, timestamp)
                if existing is not None:
                    return existing
                if public_demo:
                    if row[0] >= PUBLIC_DEMO_RUN_LIMIT:
                        raise CaseLimit("public Live AI browser allowance exhausted")
                    if self._public_demo_requests(db, timestamp) >= budget:
                        raise CaseLimit("public Live AI daily provider request budget exhausted")
                    db.execute("UPDATE public_demo_browsers SET runs=runs+1 WHERE token_hash=?", (_digest(token),))
                if db.execute("SELECT count(*) FROM investigations").fetchone()[0] >= PUBLIC_CASE_LIMIT:
                    raise CaseLimit("demo case capacity reached")
            count = db.execute("SELECT count(*) FROM investigations WHERE owner_id=?", (owner,)).fetchone()[0]
            if count >= CASE_LIMIT:
                raise CaseLimit("demo session case limit reached")
            db.execute("INSERT INTO investigations VALUES (?,?,?,?)",
                       (case.id, owner, case.status, case.model_dump_json()))
            if self.production:
                db.execute("INSERT INTO run_admissions VALUES (?,?,?,?,?)",
                           (case.id, owner, case.scenario, mode, timestamp))
                if mode == "live_ai":
                    db.execute("INSERT INTO live_usage VALUES (?,?)", (case.id, timestamp))
        return None

    @staticmethod
    def _purge(db: sqlite3.Connection, timestamp: float) -> None:
        expiry = timestamp - PUBLIC_RUN_GRACE_SECONDS
        db.execute("DELETE FROM investigations WHERE owner_id IN (SELECT id FROM demo_sessions WHERE expires_at <= ?)", (expiry,))
        db.execute("DELETE FROM demo_sessions WHERE expires_at <= ?", (expiry,))
        db.execute("DELETE FROM live_usage WHERE created_at <= ?", (timestamp - LIVE_WINDOW_SECONDS,))
        db.execute("DELETE FROM public_demo_requests WHERE created_at <= ?", (timestamp - LIVE_WINDOW_SECONDS,))
        db.execute("DELETE FROM public_demo_browsers WHERE expires_at <= ?", (timestamp,))

    def _admit(self, db: sqlite3.Connection, owner: str, case: Investigation, mode: str,
               timestamp: float) -> Investigation | None:
        self._purge(db, timestamp)
        row = db.execute("""
            SELECT a.case_id, a.scenario, a.mode, i.status
            FROM run_admissions AS a JOIN investigations AS i ON i.id=a.case_id
            WHERE a.owner_id=? AND ((a.scenario=? AND a.mode=? AND a.created_at > ?)
                                  OR (i.status='running' AND a.created_at > ?))
            ORDER BY (i.status='running') DESC, a.created_at DESC LIMIT 1
        """, (owner, case.scenario, mode, timestamp - 15, timestamp - PUBLIC_RUN_GRACE_SECONDS)).fetchone()
        if row:
            case_id, scenario, existing_mode, status = row
            if scenario == case.scenario and existing_mode == mode:
                return self._get(db, owner, case_id)
            if status == "running":
                raise Conflict("another investigation is running for this session")
        if mode in {"live_ai", "public_live_ai"}:
            running = db.execute("""
                SELECT 1 FROM run_admissions AS a JOIN investigations AS i ON i.id=a.case_id
                WHERE a.mode IN ('live_ai','public_live_ai') AND a.created_at > ? AND i.status='running' LIMIT 1
            """, (timestamp - PUBLIC_RUN_GRACE_SECONDS,)).fetchone()
            if running:
                raise CaseLimit("another live investigation is running")
            if mode == "live_ai" and db.execute("SELECT count(*) FROM live_usage").fetchone()[0] >= LIVE_DAILY_STARTS:
                raise CaseLimit("daily live investigation allowance reached")
        return None

    def check_ready(self) -> None:
        with self._connect() as db:
            db.execute("SELECT id FROM investigations LIMIT 1").fetchone()

    def prune(self) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._purge(db, now().timestamp())

    def finish(self, owner: str, case: Investigation) -> None:
        self._update_running(owner, case)

    def checkpoint(self, owner: str, case: Investigation) -> None:
        self._update_running(owner, case)

    def _update_running(self, owner: str, case: Investigation) -> None:
        with self._connect() as db:
            result = db.execute(
                "UPDATE investigations SET status=?, body=? WHERE id=? AND owner_id=? AND status='running'",
                (case.status, case.model_dump_json(), case.id, owner),
            )
            if result.rowcount != 1:
                raise Conflict("case is no longer running")

    def get(self, owner: str, case_id: str) -> Investigation:
        with self._connect() as db:
            case = self._get(db, owner, case_id)
            if not self._expired(case):
                return case
            db.execute("BEGIN IMMEDIATE")
            case = self._get(db, owner, case_id)
            if self._expired(case):
                case.status, case.disposition = "incomplete", "inconclusive"
                case.summary = "The run was interrupted. Evidence collected before interruption is available."
                case.run.finished_at = now()
                case.run.stop_reason = "interrupted"
                case.run.timeline.append(RunEvent(sequence=len(case.run.timeline) + 1,
                                                  kind="investigation_stopped", status="stopped",
                                                  reason="interrupted", summary=case.summary))
                db.execute("UPDATE investigations SET status=?, body=? WHERE id=? AND owner_id=?",
                           (case.status, case.model_dump_json(), case.id, owner))
            return case

    @staticmethod
    def _expired(case: Investigation) -> bool:
        deadline = case.run.deadline_at or case.run.started_at + timedelta(minutes=5)
        return case.status == "running" and now() >= deadline + RECOVERY_GRACE

    @staticmethod
    def _get(db: sqlite3.Connection, owner: str, case_id: str) -> Investigation:
        row = db.execute("SELECT body FROM investigations WHERE id=? AND owner_id=?", (case_id, owner)).fetchone()
        if not row:
            raise NotFound("case or task not found")
        return Investigation.model_validate_json(row[0])

    def review(self, owner: str, case_id: str, task_id: str, outcome: Outcome) -> VerificationTask:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            case = self._get(db, owner, case_id)
            task = next((entry for entry in case.tasks if entry.id == task_id), None)
            if task is None:
                raise NotFound("case or task not found")
            if task.review:
                if task.review.outcome != outcome:
                    raise Conflict("verification task has already been reviewed")
                return task
            if case.status == "running":
                raise Conflict("review is available after the investigation stops")
            task.review = ReviewerOutcome(outcome=outcome, reviewer_id=owner)
            task.status = "reviewed"
            if case.status == "needs_review" and all(item.review for item in case.tasks):
                case.status = "reviewed"
            db.execute("UPDATE investigations SET status=?, body=? WHERE id=? AND owner_id=?",
                       (case.status, case.model_dump_json(), case.id, owner))
            return task
