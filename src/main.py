from fastapi import FastAPI, Depends
from sqlalchemy.orm import Session
from src.routers import (config, jobs, businesses, discovery, export, runs,
                         whatsapp, tracking, audience, template_studio, insights,
                         inbox, ai_calls, onboarding, applications, partners, agents, system, auth as auth_router)
from src.database import init_db, get_db
from src.utils.logging import setup_logging

from src.config import settings
from contextlib import asynccontextmanager
import logging
import os
import re

logger = logging.getLogger("gmap_scraper")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- Startup ---
    setup_logging()
    logger.info(
        "Starting Autonomous Google Maps Business Discovery Agent | "
        f"env={settings.environment} | db_backend={'postgresql' if settings.is_postgresql else 'sqlite'}"
    )
    init_db()

    # Someone has to be able to read the approvals queue before anyone can be
    # approved, so the first admin is seeded rather than requested.
    try:
        from src.database import SessionLocal
        from src.services.auth_service import ensure_bootstrap_admin
        db = SessionLocal()
        try:
            ensure_bootstrap_admin(db)
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Could not seed the bootstrap admin: {e}")

    # Documents saved on disk before 11 Dec 2026 move into DISHA's database (services/document_store).
    try:
        from src.database import SessionLocal
        from src.services import document_store
        db = SessionLocal()
        try:
            document_store.import_local_files(db)
            # And every file not yet encrypted is sealed, once DOCUMENTS_ENCRYPTION_KEY is set.
            document_store.encrypt_existing(db)
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Could not move older documents into the database: {e}")

    # Partner organisations: their categories, and jobs for every SBI branch
    # PIN. Idempotent, so a branch added later gets its jobs at the next start.
    try:
        from src.database import SessionLocal
        from src.services import partners as partner_orgs
        db = SessionLocal()
        try:
            made = partner_orgs.ensure_jobs(db)
            logger.info(f"partners event=JOBS_ENSURED {made}")
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Could not set up partner organisation jobs: {e}")

    # Button taps and replies recorded before the inbox existed, so their
    # conversations are there from the start. Copies nothing twice.
    try:
        from src.database import SessionLocal
        from src.services.inbox import backfill_from_leads
        db = SessionLocal()
        try:
            backfill_from_leads(db)
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Could not copy earlier replies into the inbox: {e}")
    logger.info("Database schema initialized")
    # What the team has taught the bot about how people ask.
    try:
        from src.database import SessionLocal
        from src.services import faq_learning
        db = SessionLocal()
        try:
            faq_learning.load(db)
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Could not load what the bot was taught: {e}")

    # This process's share of the background threads (src.roles: the API's in production,
    # all of them in development, the tests and staging).
    from src import background
    background.start()
    # Chat with DISHA's project index, built once in the background so the first question is quick.
    try:
        from src.services import disha_chat_index
        disha_chat_index.warm_in_background()
    except Exception as e:
        logger.error(f"Could not start building Chat with DISHA's index: {e}")
    yield
    # --- Shutdown ---
    background.stop()
    logger.info("Shutdown complete")


from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware

app = FastAPI(
    title="Autonomous Google Maps Business Discovery Agent",
    version="1.0.0",
    lifespan=lifespan
)

# ---------------------------------------------------------------------------
# GZip — compresses responses above 500 bytes. The JS bundle drops from
# ~775 KB to ~230 KB, and JSON API responses compress well too.
# ---------------------------------------------------------------------------
app.add_middleware(GZipMiddleware, minimum_size=500)

# ---------------------------------------------------------------------------
# CORS — configurable via CORS_ORIGINS env var (comma-separated).
# Development defaults allow localhost Vite dev server.
# Production must set CORS_ORIGINS to actual frontend origin(s).
# Never use allow_origins=["*"] with credentials.
# ---------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Authentication gate
# ---------------------------------------------------------------------------
# Applied as middleware rather than a dependency on each router: a route added
# later is then protected by default, which is the safer direction to fail.
#
# The exemptions are the endpoints that cannot carry a session cookie:
#   /health, /ready              - probes, called by Docker and by monitoring
#   /api/v1/auth/*               - signing up and signing in
#   /r/{token}                   - campaign links, opened by recipients
#   /api/v1/whatsapp/webhook     - called by Meta, verified by signature
#   /api/v1/calls/voxomos/webhook - called by Voxomos, verified by a shared secret
# The onboarding upload page (/onboard/{token}) is outside /api/ altogether;
# its unguessable, expiring token is what admits the person filling it in.
# Everything under / that is not an API path falls through to the SPA shell,
# which has to load for the login page to exist at all.
PUBLIC_API_PREFIXES = (
    "/health",
    "/ready",
    "/api/v1/auth/",
    "/r/",
    "/api/v1/whatsapp/webhook",
    "/api/v1/calls/voxomos/webhook",
    # Its own key (X-API-Key), checked in the route.
    "/api/v1/call-recorder/",
    # Outside systems' leads (22 Dec 2026): each list its own key, each document link its own signature,
    # checked in the routes (routers/partner_leads).
    "/api/partner/v1/",
)


@app.middleware("http")
async def require_session(request, call_next):
    from starlette.responses import JSONResponse

    from src.services import audit

    path = request.url.path
    is_api = path.startswith("/api/") or path in ("/docs", "/redoc", "/openapi.json")
    who = None

    # A CORS preflight never carries the cookie and changes nothing; refusing
    # it made every JSON POST fail from the separately served dev frontend.
    if (is_api and request.method != "OPTIONS"
            and not any(path.startswith(p) for p in PUBLIC_API_PREFIXES)):
        from src.database import SessionLocal
        from src.services import auth_service

        token = request.cookies.get(auth_service.COOKIE_NAME, "")
        db = SessionLocal()
        try:
            # Called even for an empty token: the lookup rejects it anyway,
            # and short-circuiting here would put the decision in two places.
            user = auth_service.user_from_token(db, token)
        finally:
            db.close()

        if not user:
            return JSONResponse({"detail": "Not signed in"}, status_code=401)
        # Every change this user makes is written to the audit log below,
        # refused ones too (services/audit).
        who = user if audit.wanted(request.method, path) else None
        # Which chats this account's Inbox may show; the inbox routes read it.
        request.state.inbox_scope = getattr(user, "inbox_scope", None)

        # The demo account (services/demo_account): the routes read this to keep its campaigns to the demo number.
        from src.services import demo_account
        request.state.demo = getattr(user, "role", None) == demo_account.DEMO_ROLE

        # An account kept to part of the Inbox (Amit's: the chats not from
        # AutoGMap) may reply and work in the Inbox, and change nothing else:
        # no campaigns, templates or settings, whatever it calls.
        # The one exception (13 Nov 2026): a manager or operator kept to AutoGMap's own chats
        # (Kavya's account) may approve or reject a large campaign, as the second person
        # the maker-checker asks for. Launching one stays outside what such an account can do.
        approving = (request.state.inbox_scope == "autogmap"
                     and getattr(user, "role", None) in ("manager", "operator")
                     and request.method == "POST"
                     and re.fullmatch(r"/api/v1/whatsapp/campaigns/[^/]+/(approve|reject)", path) is not None)
        if (request.state.inbox_scope and request.method not in ("GET", "HEAD", "OPTIONS")
                and not approving
                and not path.startswith(("/api/v1/inbox/", "/api/v1/auth/"))):
            if who:
                audit.write(who, request.method, path, 403, {"refused": "inbox-only account"})
            return JSONResponse({"detail": "Your account can only work in the Inbox."}, status_code=403)

        # A view-only role is refused here, once, for every route there is
        # or will be: hiding the buttons would stop nobody who called the
        # API directly.
        # The demo account (14 Dec 2026, as asked) sees everything and saves nothing but the live demo.
        allowed = (demo_account.may_make_request(request.method, path, auth_service.READ_ONLY_SAFE_POSTS,
                                                 auth_service.READ_ONLY_REFUSED_READS)
                   if request.state.demo else auth_service.may_make_request(user, request.method, path))
        if not allowed:
            if who:
                audit.write(who, request.method, path, 403, {"refused": "demo" if request.state.demo else "view-only"})
            reading = request.method in ("GET", "HEAD")
            if request.state.demo:
                return JSONResponse({"detail": demo_account.REFUSED_READ if reading else demo_account.REFUSED},
                                    status_code=403)
            return JSONResponse(
                {"detail": "You have view-only access, so documents and exports cannot be opened from your account."
                 if reading else "You have view-only access, so this cannot be changed from your account."},
                status_code=403,
            )

    elif (is_api and path.startswith("/api/v1/auth/") and path != "/api/v1/auth/login"
          and audit.wanted(request.method, path)):
        # The account pages sit outside the gate (signing in must work without a
        # session), but an admin's changes to users there are audited all the same.
        from src.database import SessionLocal
        from src.services import auth_service
        db = SessionLocal()
        try:
            who = auth_service.user_from_token(db, request.cookies.get(auth_service.COOKIE_NAME, ""))
        finally:
            db.close()

    response = await call_next(request)
    # Basic browser protections on every answer (the standards review, 1 Nov 2026).
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if who:
        audit.write(who, request.method, path, response.status_code, getattr(request.state, "audit", None))
    return response


app.include_router(auth_router.router)
app.include_router(config.router)
app.include_router(jobs.router)
app.include_router(businesses.router)
app.include_router(discovery.router)
app.include_router(export.router)
app.include_router(runs.router)
app.include_router(whatsapp.router)
# Short links live at the root (/r/{token}) so campaign URLs stay short.
app.include_router(tracking.router)
app.include_router(audience.router)
app.include_router(template_studio.router)
app.include_router(insights.router)
app.include_router(inbox.router)
app.include_router(ai_calls.router)
from src.routers import call_recorder  # noqa: E402
from src.routers import partner_leads  # noqa: E402
from src.routers import partner_inbox  # noqa: E402
app.include_router(call_recorder.router)
app.include_router(call_recorder.team)
app.include_router(partners.router)
app.include_router(applications.router)
app.include_router(partner_leads.router)
app.include_router(partner_inbox.router)
app.include_router(agents.router)
from src.routers import agent_desk as agent_desk_router  # noqa: E402
from src.services import campaign_planner, daily_brief, dropoff_rescuer, lead_priority  # noqa: E402,F401  (registers the daily agents)
app.include_router(agent_desk_router.router)
app.include_router(system.router)
from src.routers import demo as demo_router  # noqa: E402
app.include_router(demo_router.router)
from src.routers import chat as chat_router  # noqa: E402
app.include_router(chat_router.router)
from src.routers import website_nudges as website_nudges_router  # noqa: E402
app.include_router(website_nudges_router.router)
from src.routers import harness as harness_router  # noqa: E402
app.include_router(harness_router.router)
# Change it by chat: the Inbox's and Campaign Insights' actions register with services/chat_changes.
from src.services import chat_actions_goal, chat_actions_inbox  # noqa: E402,F401
# The document upload page, opened from WhatsApp by people with no account.
# Outside /api/, so the session gate never applies to it.
app.include_router(onboarding.router)


@app.get("/health", tags=["Health"])
def health_check(db: Session = Depends(get_db)):
    """
    Liveness + database connectivity check.
    Returns HTTP 200 with status='healthy' when the API is alive and
    the database is reachable. Returns HTTP 200 with status='unhealthy'
    when the database is unreachable (so load-balancer probes can detect it).
    """
    from sqlalchemy import text
    from datetime import datetime, timezone

    db_status = "unhealthy"
    try:
        db.execute(text("SELECT 1"))
        db_status = "healthy"
    except Exception as exc:
        logger.error(f"Health check database failure: {exc}")

    overall = "healthy" if db_status == "healthy" else "unhealthy"
    return {
        "status": overall,
        "version": "1.0.0",
        "database": db_status,
        "db_backend": "postgresql" if settings.is_postgresql else "sqlite",
        "environment": settings.environment,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/ready", tags=["Health"])
def readiness_check(db: Session = Depends(get_db)):
    """
    Readiness probe. Identical to /health for this single-process deployment.
    Returns 503 via exception if database is not reachable.
    """
    from sqlalchemy import text
    from fastapi import HTTPException

    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error(f"Readiness check failed: {exc}")
        raise HTTPException(status_code=503, detail="Database not reachable")

    return {"status": "ready"}


@app.get("/api/v1/stats", tags=["Stats"])
def get_stats(db: Session = Depends(get_db)):
    from src.models import Location, Category, Job, Business, RunLog
    from src.models.business import CONTACTABLE, NOT_PARTNER
    try:
        last_run = db.query(RunLog).order_by(RunLog.started_at.desc()).first()
        last_run_dict = None
        if last_run:
            last_run_dict = {
                "run_id": last_run.run_id,
                "started_at": last_run.started_at.isoformat() if last_run.started_at else None,
                "status": last_run.status,
                "jobs_total": last_run.jobs_total,
                "jobs_completed": last_run.jobs_completed,
                "jobs_failed": last_run.jobs_failed,
                "businesses_discovered": last_run.businesses_discovered,
                "businesses_new": last_run.businesses_new,
                "businesses_updated": last_run.businesses_updated,
                "businesses_duplicate": last_run.businesses_duplicate,
                "email_enriched": last_run.email_enriched,
                "duration_seconds": last_run.duration_seconds,
            }

        # One pass over jobs and one over businesses (24 Dec 2026, the latency review): every open
        # browser asks for this every 15 s, and it was twelve separate counts. Same numbers.
        from sqlalchemy import func
        statuses = ("PENDING", "RUNNING", "COMPLETED", "PARTIAL", "FAILED", "BLOCKED")
        jobs = db.query(func.count(Job.job_id),
                        *[func.count(Job.job_id).filter(Job.status == s) for s in statuses]).one()
        biz = (db.query(func.count(Business.business_id),
                        func.count(Business.business_id).filter(Business.is_valid == True),  # noqa: E712
                        func.count(Business.business_id).filter(Business.is_valid == False))  # noqa: E712
               .filter(CONTACTABLE, NOT_PARTNER).one())
        return {
            "locations_count": db.query(Location).count(),
            "categories_count": db.query(Category).count(),
            "jobs": {"total": jobs[0], **{s.lower(): n for s, n in zip(statuses, jobs[1:])}},
            "businesses": {"total": biz[0], "valid": biz[1], "invalid": biz[2]},
            "last_run": last_run_dict,
        }
    except Exception as e:
        logger.error(f"Stats endpoint error: {e}")
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# Built frontend
# ---------------------------------------------------------------------------
# Serving the bundle from the API keeps the deployment to a single upstream
# port, which is what the reverse proxy in front of this expects: one
# location, one proxy_pass. It also makes the API same-origin, so there are no
# CORS rules to keep in step with the public URL.
#
# Mounted last so every API route above wins; the SPA only ever answers for
# paths nothing else claimed.
_FRONTEND_DIR = os.environ.get("FRONTEND_DIST_DIR", "/app/frontend_dist")

from fastapi.staticfiles import StaticFiles  # noqa: E402


class _HashedAssets(StaticFiles):
    """
    Vite names every file here by its content's hash, so a file never changes under its name:
    browsers may keep it for a year without asking again (24 Dec 2026, the latency review).
    Before, they had no Cache-Control and re-checked each page's code on every tab opened.
    index.html, which names the current files, stays uncached below.
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


if os.path.isdir(_FRONTEND_DIR):
    from fastapi.responses import FileResponse

    app.mount(
        "/assets",
        _HashedAssets(directory=os.path.join(_FRONTEND_DIR, "assets")),
        name="assets",
    )

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        """
        Hands back a real file when one exists, and index.html otherwise.

        The app routes on the URL hash, so deep links never reach the server as
        paths — but a favicon or a logo does, and those must not be answered
        with the HTML page.
        """
        candidate = os.path.normpath(os.path.join(_FRONTEND_DIR, full_path))
        # normpath collapses "..", so this rejects traversal out of the bundle.
        if (
            full_path
            and candidate.startswith(os.path.abspath(_FRONTEND_DIR))
            and os.path.isfile(candidate)
        ):
            return FileResponse(candidate)

        # index.html names the hashed bundle, so a cached copy pins the browser
        # to whichever build it was fetched with — a deploy then changes
        # nothing until someone thinks to hard-refresh. The assets it points at
        # are content-hashed and safe to cache; this file never is.
        return FileResponse(
            os.path.join(_FRONTEND_DIR, "index.html"),
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )

    logger.info(f"Serving frontend bundle from {_FRONTEND_DIR}")
else:
    logger.info(
        f"No frontend bundle at {_FRONTEND_DIR}; API-only mode "
        "(the Vite dev server serves the UI in development)"
    )
