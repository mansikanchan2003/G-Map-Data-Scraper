import uuid
import time
from fastapi import APIRouter, Depends, HTTPException, Body, BackgroundTasks
from sqlalchemy import case, func
from sqlalchemy.orm import Session
from src.database import get_db, SessionLocal
from src.models import Job, RunLog
from src.config import settings
from src.services import job_manager, work_queue
from src import roles
from src.utils.logging import logger
from typing import Optional, Dict, Any, List
from pydantic import BaseModel, Field
from datetime import datetime, timezone
import json

from src.utils import connectivity

router = APIRouter(prefix="/api/v1/discovery", tags=["Discovery"])

# Consecutive connection failures before a batch asks whether it is online.
OFFLINE_AFTER_FAILURES = 3

class BatchRequest(BaseModel):
    batch_size: int = Field(50, ge=1, le=500)
    delay_between_jobs_seconds: float = Field(2.0, ge=0.0, le=60.0)
    trigger_source: str = "api"
    # Restrict the batch to jobs whose location falls in these states.
    # Omitted means every pending job is eligible, which is the behaviour the
    # n8n daily workflow relies on.
    states: Optional[List[str]] = None
    # Narrower targeting: specific pincodes/anchor names, and specific
    # categories. All supplied filters are combined with AND.
    pincodes: Optional[List[str]] = None
    anchor_names: Optional[List[str]] = None
    categories: Optional[List[str]] = None
    # An exact list of jobs, which is how the autopilot runs the batch it
    # planned. Combined with the other filters like any of them.
    job_ids: Optional[List[str]] = None
    # Whose jobs: CSP (the default, and all the autopilot ever runs), DC, STATE_HEAD or OTHER.
    hiring_for: str = Field("CSP", pattern="^(CSP|CSP_NEAR_DC|DC|STATE_HEAD|OTHER)$")
    # Only the jobs with this label (1 Dec 2026); left out, a batch takes the unlabelled ones.
    label: Optional[str] = Field(None, max_length=60)
    # Up to this many extra seconds, chosen at random, after each job. A fixed
    # gap between searches is a machine's rhythm; a varying one is not.
    delay_jitter_seconds: float = Field(0.0, ge=0.0, le=120.0)
    # A batch takes tens of minutes. n8n waits for the result, but a browser
    # cannot hold the request open that long, so the dashboard starts it in
    # the background and follows the run instead.
    run_in_background: bool = False

class DiscoveryTarget(BaseModel):
    """A location or category that discovery can still be run against."""
    value: str
    label: str
    pending: int
    done: int


class DiscoveryTargets(BaseModel):
    states: List[str]
    locations: List[DiscoveryTarget]
    categories: List[DiscoveryTarget]


class CustomPlace(BaseModel):
    place: str                       # pincode, town or address
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    radius_km: Optional[float] = None
    # Businesses inherit these from the location, so a place added without them
    # produces rows that cannot be filtered by geography afterwards. Maps names
    # the state for a PIN code but never the district.
    state: Optional[str] = None
    district: Optional[str] = None
    tehsil: Optional[str] = None


class CustomRunRequest(BaseModel):
    """Run discovery on places and categories that are not in the spreadsheets."""
    places: List[CustomPlace] = Field(default_factory=list, max_length=50)
    categories: List[str] = Field(default_factory=list, max_length=50)
    batch_size: int = Field(25, ge=1, le=500)
    delay_between_jobs_seconds: float = Field(5.0, ge=0.0, le=60.0)
    run_now: bool = True
    # Who the search hires for: CSP, DC (District Coordinator), STATE_HEAD (13 Nov 2026), or
    # OTHER (1 Dec 2026), which needs a label.
    hiring_for: str = Field("CSP", pattern="^(CSP|CSP_NEAR_DC|DC|STATE_HEAD|OTHER)$")
    # The team's own label, put on every business these searches find (1 Dec 2026).
    label: Optional[str] = Field(None, max_length=60)


@router.post("/custom-run")
def custom_discovery_run(
    payload: CustomRunRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """
    Adds places and categories, then optionally runs discovery on them.

    Places are resolved to coordinates through Google Maps, since a job cannot
    be built without them. Anything already known is reused rather than
    duplicated, so running the same target twice does not fragment the data.
    """
    from src.services.custom_target import ensure_category, ensure_location, generate_jobs_for
    from src.services.discovery_engine import GoogleMapsDiscoveryEngine

    if not payload.places or not payload.categories:
        raise HTTPException(status_code=400, detail="At least one place and one category are required.")
    from src.models.business import clean_label
    label = clean_label(payload.label)
    if payload.hiring_for == "OTHER" and not label:
        raise HTTPException(status_code=400, detail="Give the search a label: it says what \"Other\" is for.")

    categories, locations, errors = [], [], []

    for name in payload.categories:
        cat = ensure_category(db, name)
        if cat:
            categories.append(cat)

    # One browser for every place, rather than one per place.
    engine = GoogleMapsDiscoveryEngine(headless=settings.browser_headless)
    try:
        for p in payload.places:
            result = ensure_location(
                db, p.place, p.latitude, p.longitude, p.radius_km, engine=engine,
                state=p.state, district=p.district, tehsil=p.tehsil,
            )
            if "error" in result:
                errors.append({"place": p.place, "error": result["error"]})
            else:
                locations.append(result["location"])
    finally:
        engine.close()

    if not locations or not categories:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail={"message": "Nothing could be set up from this request.", "errors": errors},
        )

    db.commit()
    generated = generate_jobs_for(db, locations, categories, payload.hiring_for, label or None)

    response = {
        "status": "ready",
        "locations": [
            {"place": l.anchor_name, "pincode": l.pincode,
             "latitude": l.latitude, "longitude": l.longitude, "radius_km": l.radius_km,
             "state": l.state, "district": l.district, "tehsil": l.tehsil}
            for l in locations
        ],
        "categories": [c.category_name for c in categories],
        "hiring_for": payload.hiring_for,
        "label": label or None,
        "errors": errors,
        **generated,
    }

    if payload.run_now:
        batch = BatchRequest(
            batch_size=payload.batch_size,
            delay_between_jobs_seconds=payload.delay_between_jobs_seconds,
            trigger_source="custom_run",
            hiring_for=payload.hiring_for,
            label=label or None,
            anchor_names=[l.anchor_name for l in locations],
            categories=[c.category_name for c in categories],
        )
        eligible = apply_target_filters(
            db.query(Job).filter(Job.status == "PENDING"), batch
        ).limit(payload.batch_size).count()

        if eligible:
            _start_batch(batch, background_tasks, db)
            response["status"] = "started"
            response["jobs_queued"] = eligible
        else:
            response["status"] = "idle"
            response["jobs_queued"] = 0
            response["message"] = "These targets have no pending jobs left."

    return response


@router.get("/targets", response_model=DiscoveryTargets)
def discovery_targets(state: Optional[str] = None, hiring_for: str = "CSP", db: Session = Depends(get_db)):
    """
    What a discovery batch can be pointed at, with how much work is left.

    Counts are of jobs rather than locations or categories, because that is
    what a batch consumes -- a location with 0 pending has nothing to run even
    though it exists.
    """
    from src.models import Location, Category

    loc_q = (
        db.query(
            Location.anchor_name, Location.pincode, Location.district, Location.state,
            func.count(Job.job_id).filter(Job.status == "PENDING").label("pending"),
            func.count(Job.job_id).filter(Job.status.in_(("COMPLETED", "PARTIAL"))).label("done"),
        )
        .join(Job, (Job.location_id == Location.location_id) & (Job.hiring_for == hiring_for))
        .group_by(Location.anchor_name, Location.pincode, Location.district, Location.state)
    )
    if state:
        loc_q = loc_q.filter(func.lower(Location.state) == state.strip().lower())

    locations = [
        DiscoveryTarget(
            value=anchor,
            label=f"{anchor} · {pincode}" + (f" · {district}" if district else ""),
            pending=pending, done=done,
        )
        for anchor, pincode, district, _st, pending, done in loc_q.all() if anchor
    ]
    locations.sort(key=lambda t: (-t.pending, t.value))

    cat_q = (
        db.query(
            Category.category_name,
            func.count(Job.job_id).filter(Job.status == "PENDING").label("pending"),
            func.count(Job.job_id).filter(Job.status.in_(("COMPLETED", "PARTIAL"))).label("done"),
        )
        .join(Job, (Job.category_id == Category.category_id) & (Job.hiring_for == hiring_for))
        .group_by(Category.category_name)
    )
    if state:
        cat_q = cat_q.join(Location, Location.location_id == Job.location_id).filter(
            func.lower(Location.state) == state.strip().lower()
        )

    categories = [
        DiscoveryTarget(value=name, label=name, pending=pending, done=done)
        for name, pending, done in cat_q.all() if name
    ]
    categories.sort(key=lambda t: (-t.pending, t.value))

    states = [
        r[0] for r in db.query(Location.state).filter(Location.state.isnot(None))
        .distinct().order_by(Location.state).all()
    ]

    return DiscoveryTargets(states=states, locations=locations, categories=categories)


def apply_target_filters(query, payload: "BatchRequest"):
    """
    Narrow a PENDING-job query to the requested states / pincodes /
    anchor names / categories. Comparisons are case-insensitive so
    "punjab" and "Punjab" behave the same. Filters combine with AND;
    passing none leaves the query untouched, which is what the n8n
    daily workflow relies on.
    """
    from src.models import Location, Category

    def clean(values):
        return [v.strip().lower() for v in (values or []) if v and v.strip()]

    # Only the hiring type asked for: a plain batch (the queue, n8n) never runs
    # a DC or State Head search, which are run by hand.
    query = query.filter(Job.hiring_for == (getattr(payload, "hiring_for", None) or "CSP"))
    # A label picks its own jobs; without one, a batch leaves labelled jobs to their own runs.
    from src.models.business import clean_label
    label = clean_label(getattr(payload, "label", None))
    query = query.filter(func.lower(Job.label) == label.lower()) if label else query.filter(Job.label.is_(None))

    states = clean(payload.states)
    pincodes = clean(payload.pincodes)
    anchors = clean(payload.anchor_names)
    categories = clean(payload.categories)

    if states or pincodes or anchors:
        query = query.join(Location, Location.location_id == Job.location_id)
        if states:
            query = query.filter(func.lower(Location.state).in_(states))
        if pincodes:
            query = query.filter(func.lower(Location.pincode).in_(pincodes))
        if anchors:
            query = query.filter(func.lower(Location.anchor_name).in_(anchors))

    if categories:
        query = query.join(Category, Category.category_id == Job.category_id)
        query = query.filter(func.lower(Category.category_name).in_(categories))

    if payload.job_ids:
        query = query.filter(Job.job_id.in_(payload.job_ids))

    return query


@router.post("/batch")
def run_batch_discovery(
    payload: BatchRequest = Body(default_factory=BatchRequest),
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db)
):
    """
    Processes a single batch of jobs.

    Synchronous by default, which is what the n8n workflow relies on: it calls
    this repeatedly until pending_jobs_remaining reaches 0. With
    run_in_background the batch is started and the run id returned immediately,
    for callers that cannot hold a request open for the length of a batch.
    """
    if payload.run_in_background:
        # Count first so the caller learns straight away whether the selection
        # actually matches anything.
        eligible = apply_target_filters(db.query(Job).filter(Job.status == "PENDING"), payload).limit(payload.batch_size).count()

        if eligible == 0:
            return {
                "status": "idle",
                "message": "No pending jobs match this selection.",
                "jobs_queued": 0,
            }

        started = payload.model_copy(update={"run_in_background": False})
        _start_batch(started, background_tasks, db)
        logger.info(
            f"discovery event=BATCH_QUEUED jobs={eligible} "
            f"states={payload.states} anchors={payload.anchor_names} "
            f"categories={payload.categories}"
        )
        return {
            "status": "started",
            "message": f"Discovery started for {eligible} job(s). Watch the latest run for progress.",
            "jobs_queued": eligible,
        }

    if roles.queue_scraping():
        # n8n waits for the result: the scraper runs it and the answer comes back here.
        task = work_queue.wait(work_queue.enqueue(db, work_queue.DISCOVERY_BATCH, payload.model_dump()),
                               BATCH_WAIT_SECONDS)
        if task.status == "FAILED":
            raise HTTPException(status_code=500, detail=f"The batch failed in the scraper: {task.error}")
        return task.result
    return _run_batch(payload, db)


# How long a caller waiting on a batch (n8n) is held before it is told to look at the run.
BATCH_WAIT_SECONDS = 3 * 3600


def _start_batch(payload: "BatchRequest", background_tasks: BackgroundTasks, db: Session) -> None:
    """A batch started without waiting: queued for the scraper container, or run here in the background."""
    if roles.queue_scraping():
        work_queue.enqueue(db, work_queue.DISCOVERY_BATCH, payload.model_dump())
    else:
        background_tasks.add_task(_run_batch_detached, payload)


def _run_batch_detached(payload: "BatchRequest"):
    """Run a batch on its own session, since the request's is already closed."""
    db = SessionLocal()
    try:
        _run_batch(payload, db)
    except Exception:
        logger.exception("discovery event=BACKGROUND_BATCH_FAILED")
    finally:
        db.close()


def _run_job_with_timeout(job_id: str, db: Session, run_id: str) -> dict:
    """
    Runs one job, giving up on it after job_timeout_seconds.

    The work is blocking and synchronous, so it goes on its own thread with
    its own database session — a Session is not safe to share across threads.
    A thread that overruns cannot be killed, so it is abandoned, and the
    browsers it started are killed in its place: the job goes back to PENDING
    to be picked up again, and the batch moves on instead of stopping dead.
    """
    import threading

    from src.database import SessionLocal

    result: dict = {}

    def work():
        own_db = SessionLocal()
        try:
            result.update(job_manager.execute_single_job(job_id, own_db))
        except Exception as e:
            logger.exception(f"discovery run_id={run_id} job_id={job_id} event=JOB_ERROR")
            result.update({"job_status": "FAILED", "error": str(e)})
        finally:
            own_db.close()

    from src.utils import browser_processes

    worker = threading.Thread(target=work, daemon=True, name=f"job-{job_id[:8]}")
    worker.start()
    worker.join(timeout=settings.job_timeout_seconds)
    timed_out = worker.is_alive()

    # The thread can be abandoned but its browsers cannot: each is a few
    # hundred megabytes that nothing would ever close. Whatever this job
    # started and did not shut down is killed here, timeout or not — the
    # email step can leave one behind even when the job itself finishes.
    killed = browser_processes.kill_for_thread(worker.ident)
    if killed:
        logger.warning(f"discovery run_id={run_id} job_id={job_id} event=BROWSERS_KILLED count={killed}")

    if timed_out:
        logger.error(
            f"discovery run_id={run_id} job_id={job_id} event=JOB_TIMEOUT "
            f"after={settings.job_timeout_seconds}s — abandoning and continuing"
        )
        # With its browser gone the stuck call fails and the thread unwinds;
        # give it a moment so its own write lands before the reset below.
        if killed:
            worker.join(timeout=20)
        # Left RUNNING it would block the retry sweep too, so it is handed
        # back for another attempt rather than marked failed.
        db.query(Job).filter(Job.job_id == job_id).update(
            {"status": "PENDING",
             "error_message": f"Abandoned after {settings.job_timeout_seconds}s"},
            synchronize_session=False,
        )
        db.commit()
        return {"job_status": "TIMEOUT", "listings_found": 0, "businesses_saved": 0}

    return result


def _run_batch(payload: "BatchRequest", db: Session):
    start_time = time.time()


    # Check pending jobs.
    #
    # Spread across locations rather than taking whatever the table returns
    # first. Jobs are generated location by location, so an unordered LIMIT
    # drains one town's whole category list before reaching the next — a
    # 25-job batch covered two locations out of thirteen. Ranking within each
    # location and ordering by that rank takes one job per location, then the
    # second from each, and so on.
    from sqlalchemy import func as sa_func

    ranked = (
        apply_target_filters(db.query(Job).filter(Job.status == "PENDING"), payload)
        .add_columns(
            sa_func.row_number()
            .over(partition_by=Job.location_id, order_by=Job.job_id)
            .label("rank_in_location")
        )
        .subquery()
    )
    pending_jobs = (
        db.query(Job)
        .join(ranked, Job.job_id == ranked.c.job_id)
        .order_by(ranked.c.rank_in_location, Job.location_id)
        .limit(payload.batch_size)
        .all()
    )

    if not pending_jobs:
        return {
            "status": "completed",
            "message": "No pending jobs to process.",
            "jobs_processed": 0,
            "pending_jobs_remaining": 0
        }

    run_id = str(uuid.uuid4())
    run_log = RunLog(
        run_id=run_id,
        trigger_source=payload.trigger_source,
        status="RUNNING",
        started_at=datetime.now(timezone.utc),
        # The planned size, so /status can show progress while it runs. The
        # finished run overwrites it with the number actually attempted.
        jobs_total=len(pending_jobs),
    )
    db.add(run_log)
    db.commit()

    attempted = 0
    completed = 0
    failed = 0
    skipped = 0
    blocked = 0
    discovered = 0
    saved = 0
    updated_businesses = 0
    duplicate_businesses = 0
    emails_found_total = 0
    emails_not_found_total = 0
    emails_failed_total = 0
    unidentifiable_total = 0
    detail_extraction_failed_total = 0
    errors = []

    try:
        cancelled = False
        offline = False
        network_failures = []   # consecutive jobs that failed on the connection
        for job in pending_jobs:
            # /discovery/stop marks the active run CANCELLING. Checking it here
            # lets a batch wind down between jobs instead of needing the whole
            # backend restarted, which would also kill anything else running in
            # the process (a WhatsApp campaign, for instance).
            db.refresh(run_log)
            if run_log.status == "CANCELLING":
                cancelled = True
                logger.info(
                    f"discovery run_id={run_id} event=BATCH_CANCELLED "
                    f"processed={attempted} remaining={len(pending_jobs) - attempted}"
                )
                break

            res = _run_job_with_timeout(job.job_id, db, run_id)
            status = res.get("job_status")
            if status == "SKIPPED":
                # Another batch running at the same time took this job first; it is
                # neither this batch's work nor a failure (16 of 50 showed as failed, 17 Nov 2026).
                skipped += 1
                continue
            attempted += 1

            if status in ("COMPLETED", "PARTIAL"):
                completed += 1
            elif status == "BLOCKED":
                blocked += 1
            else:
                failed += 1

            discovered += res.get("listings_found", 0)
            saved += res.get("businesses_saved", 0)
            updated_businesses += res.get("businesses_updated", 0)
            duplicate_businesses += res.get("businesses_duplicate", 0)
            unidentifiable_total += res.get("unidentifiable_count", 0)
            detail_extraction_failed_total += res.get("detail_extraction_failed_count", 0)
            emails_found_total += res.get("emails_found", 0)
            emails_not_found_total += res.get("emails_not_found", 0)
            emails_failed_total += res.get("emails_failed", 0)

            if res.get("error"):
                errors.append({"job_id": job.job_id, "error": res["error"]})

            # Progress for /status. Only these columns are written, so a
            # CANCELLING set by /stop in the meantime is not overwritten.
            run_log.jobs_attempted = attempted
            run_log.jobs_completed = completed
            run_log.jobs_failed = failed
            # What the batch has found so far, too: the Dashboard showed "+0 new"
            # until the end of a running batch (17 Nov 2026).
            run_log.businesses_discovered = discovered
            run_log.businesses_new = saved
            run_log.businesses_updated = updated_businesses
            run_log.businesses_duplicate = duplicate_businesses
            run_log.email_found = emails_found_total
            run_log.email_enriched = emails_found_total + emails_not_found_total + emails_failed_total
            db.commit()

            if blocked > 0:
                break

            # Three jobs in a row failing on the connection, and a direct
            # check agreeing, is the internet being down rather than three
            # bad searches. Carrying on would only fail the rest of the batch
            # the same way, and every batch after it.
            if status not in ("COMPLETED", "PARTIAL") and connectivity.looks_like_network_failure(res.get("error")):
                network_failures.append(job.job_id)
            else:
                network_failures = []
            if len(network_failures) >= OFFLINE_AFTER_FAILURES and not connectivity.is_online():
                offline = True
                logger.error(
                    f"discovery run_id={run_id} event=BATCH_OFFLINE "
                    f"processed={attempted} remaining={len(pending_jobs) - attempted}"
                )
                break

            import random
            time.sleep(payload.delay_between_jobs_seconds
                       + random.uniform(0, payload.delay_jitter_seconds))

    except Exception as e:
        errors.append({"batch_error": str(e)})
    finally:
        duration = round(time.time() - start_time, 2)
        try:
            # Whatever a timed-out job in this batch left half-saved.
            job_manager.drop_uncontactable(db)
        except Exception:
            db.rollback()
            logger.exception(f"discovery run_id={run_id} event=UNCONTACTABLE_SWEEP_FAILED")
        if offline:
            # These searches were never really made, so they go back in the
            # queue without the attempt being held against them.
            db.query(Job).filter(Job.job_id.in_(network_failures), Job.status == "FAILED").update(
                {"status": "PENDING",
                 "attempt_count": case((Job.attempt_count > 0, Job.attempt_count - 1), else_=0),
                 "error_message": "No internet connection; returned to the queue"},
                synchronize_session=False)
            db.commit()
        # Mirror the batch's own filters so the caller can drain one target
        # without unrelated pending jobs making it look unfinished.
        remaining = apply_target_filters(db.query(Job).filter(Job.status == "PENDING"), payload).count()

        # Update RunLog
        run_log = db.query(RunLog).filter(RunLog.run_id == run_id).first()
        if run_log:
            # `errors` also carries per-job advisories such as "Enrichment
            # partial failures", which only mean a website did not yield an
            # email. Treating any entry as failure marked every successful
            # batch FAILED, so the run's status follows the job outcomes and
            # only a batch-level exception counts as a real failure.
            batch_error = any("batch_error" in e for e in errors)
            if cancelled:
                run_log.status = "CANCELLED"
            elif offline:
                run_log.status = "OFFLINE"
            elif batch_error:
                run_log.status = "FAILED"
            elif blocked > 0:
                run_log.status = "BLOCKED"
            elif failed > 0 and completed == 0:
                run_log.status = "FAILED"
            elif failed > 0:
                run_log.status = "PARTIAL"
            else:
                run_log.status = "COMPLETED"
            run_log.jobs_attempted = attempted
            run_log.jobs_completed = completed
            run_log.jobs_failed = failed
            run_log.jobs_total = attempted
            run_log.businesses_discovered = discovered
            run_log.businesses_new = saved
            run_log.businesses_updated = updated_businesses
            run_log.businesses_duplicate = duplicate_businesses
            run_log.email_enriched = emails_found_total + emails_not_found_total + emails_failed_total
            run_log.email_found = emails_found_total
            run_log.email_not_found = emails_not_found_total
            run_log.email_failed = emails_failed_total
            run_log.errors_count = len(errors)
            run_log.duration_seconds = duration
            run_log.error_summary = json.dumps(errors) if errors else None
            run_log.completed_at = datetime.now(timezone.utc)
            db.commit()

    return {
        # A dead connection reads as "blocked" to callers that only know the
        # older outcomes (the n8n workflow stops on it rather than looping);
        # `offline` says which kind of stop it was.
        "status": "cancelled" if cancelled else ("blocked" if (blocked or offline) else "completed"),
        "offline": offline,
        "run_id": run_id,
        "jobs_processed": attempted,
        "jobs_completed": completed,
        "jobs_failed": failed,
        "businesses_saved": saved,
        "unidentifiable_total": unidentifiable_total,
        "detail_extraction_failed_total": detail_extraction_failed_total,
        "pending_jobs_remaining": remaining,
        "duration_seconds": duration,
        "errors": errors
    }

@router.get("/status")
def get_discovery_status(db: Session = Depends(get_db)):
    """
    The batch running right now, if any, and how far it has got.

    Read from the run log and the jobs table rather than held in memory, so
    it is right whichever path started the batch — the dashboard, n8n or the
    autopilot.
    """
    active = (
        db.query(RunLog)
        .filter(RunLog.status.in_(("RUNNING", "CANCELLING")))
        .order_by(RunLog.started_at.desc())
        .first()
    )
    if not active:
        return {
            "is_running": False, "current_run_id": None, "started_at": None,
            "jobs_processed": 0, "jobs_total": 0, "current_job_id": None,
            "stop_requested": False,
        }

    current = (
        db.query(Job.job_id)
        .filter(Job.status == "RUNNING")
        .order_by(Job.last_attempt_at.desc())
        .first()
    )
    return {
        "is_running": True,
        "current_run_id": active.run_id,
        "started_at": active.started_at.isoformat() if active.started_at else None,
        "jobs_processed": active.jobs_attempted or 0,
        "jobs_total": active.jobs_total or 0,
        "current_job_id": current[0] if current else None,
        "stop_requested": active.status == "CANCELLING",
    }

@router.post("/stop")
def stop_discovery(db: Session = Depends(get_db)):
    """
    Asks the active discovery batch to stop after the job it is on.

    The batch checks this between jobs, so the running job still finishes and
    its businesses are saved. Nothing is killed mid-flight, and any campaign
    sharing the process is unaffected.
    """
    active = (
        db.query(RunLog)
        .filter(RunLog.status == "RUNNING")
        .order_by(RunLog.started_at.desc())
        .first()
    )
    if not active:
        return {"status": "idle", "message": "No discovery batch is running."}

    active.status = "CANCELLING"
    db.commit()
    logger.info(f"discovery run_id={active.run_id} event=STOP_REQUESTED")
    return {
        "status": "cancelling",
        "run_id": active.run_id,
        "message": "Stop requested. The batch will finish the job it is on and then stop.",
    }


# --- Autopilot ---------------------------------------------------------------
# Rounds of batches, one state at a time, run on their own. See
# src/services/discovery_autopilot.py for how a round is planned and paced.

class AutopilotSettings(BaseModel):
    enabled: Optional[bool] = None
    batch_size: Optional[int] = None
    batches_per_round: Optional[int] = None
    gap_between_rounds_minutes: Optional[float] = None
    gap_between_batches_seconds: Optional[List[float]] = None
    job_delay_seconds: Optional[float] = None
    job_delay_jitter_seconds: Optional[float] = None
    daily_batch_target: Optional[int] = None
    continue_after_target: Optional[bool] = None
    retry_failed_jobs: Optional[bool] = None
    states: Optional[List[str]] = None


@router.get("/autopilot")
def autopilot_status(db: Session = Depends(get_db)):
    from src.services import discovery_autopilot
    return discovery_autopilot.status(db)


@router.put("/autopilot")
def autopilot_update(payload: AutopilotSettings, db: Session = Depends(get_db)):
    """Switches the autopilot on or off, or changes how it paces itself."""
    from src.services import discovery_autopilot
    try:
        discovery_autopilot.save_settings(db, payload.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    logger.info(f"discovery event=AUTOPILOT_SETTINGS {payload.model_dump(exclude_none=True)}")
    return discovery_autopilot.status(db)


@router.post("/autopilot/clear-cooldown")
def autopilot_clear_cooldown(db: Session = Depends(get_db)):
    """Ends a CAPTCHA cool-down early. The slower pace after it stays."""
    from src.services import discovery_autopilot as ap
    state = ap.get_state(db)
    state["cooldown_until"] = None
    # The same button ends a wait for the connection: it is checked again on
    # the next step rather than at the scheduled time.
    state["offline_until"] = None
    ap._event(state, "COOLDOWN_CLEARED", "Pause ended by hand.")
    ap._write(db, ap.STATE_KEY, state)
    return ap.status(db)
