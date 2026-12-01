import hashlib
import json
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from sqlalchemy.orm import Session
from src.models import Location, Category, Job, Business
from src.models.business import HIRING_FOR, add_label
from src.config import settings
from src.services.discovery_engine import GoogleMapsDiscoveryEngine, build_search_url
from src.services.normalizer import normalize_business_record
from src.services.geo_validator import validate_geo_distance
from src.services.deduplicator import generate_dedup_key, generate_business_id
from src.utils.logging import logger

def generate_job_id(location_id: str, category_id: str, hiring_for: str = "CSP",
                    label: Optional[str] = None) -> str:
    # A CSP job keeps the id it always had; a DC or State Head search of the same
    # place and category is a job of its own, and so is a labelled one (1 Dec 2026).
    s = f"{location_id}{category_id}" + ("" if hiring_for == "CSP" else f"|{hiring_for}")
    if label:
        s += f"|label:{label.lower()}"
    return hashlib.sha256(s.encode('utf-8')).hexdigest()[:16]


def _hiring_flags(hiring_for: Optional[str]) -> Dict[str, bool]:
    """A new business's for_csp / for_dc / for_state_head, from the job that found it."""
    mine = HIRING_FOR.get(hiring_for or "CSP", HIRING_FOR["CSP"])[0]
    return {col: col == mine for col, _ in HIRING_FOR.values()}

def generate_jobs(db: Session) -> dict:
    logger.info("Starting job generation...")

    from src.models.business import PARTNER_PERSONA

    locations = db.query(Location).all()
    # Partner organisation categories are searched at SBI branch PINs only;
    # see services/partners.py.
    categories = db.query(Category).filter(
        (Category.persona.is_(None)) | (Category.persona != PARTNER_PERSONA)
    ).all()

    if not locations or not categories:
        logger.warning("Locations or categories are empty. Cannot generate jobs.")
        return {"jobs_created": 0, "jobs_existing": 0, "total_jobs": 0, "message": "No locations or categories found."}

    existing_jobs_count = db.query(Job).count()
    jobs_created = 0

    existing_job_ids = {job.job_id for job in db.query(Job.job_id).all()}
    new_jobs = []

    for loc in locations:
        for cat in categories:
            job_id = generate_job_id(loc.location_id, cat.category_id)

            if job_id not in existing_job_ids:
                search_query = build_search_url(cat.category_name, loc.pincode, loc.latitude, loc.longitude)
                new_job = Job(
                    job_id=job_id,
                    location_id=loc.location_id,
                    category_id=cat.category_id,
                    status="PENDING",
                    search_query=search_query
                )
                new_jobs.append(new_job)

    if new_jobs:
        db.bulk_save_objects(new_jobs)
        db.commit()
        jobs_created = len(new_jobs)
        logger.info(f"Generated {jobs_created} new jobs.")
    else:
        logger.info("All jobs already exist.")

    total_jobs = db.query(Job).count()

    return {
        "jobs_created": jobs_created,
        "jobs_existing": total_jobs - jobs_created,
        "total_jobs": total_jobs,
        "message": "Job generation complete" if jobs_created > 0 else "All jobs already exist"
    }

def execute_single_job(
    job_id: str,
    db: Session,
    custom_engine = None,
    page_override = None
) -> Dict[str, Any]:
    """
    Executes a single discovery job by ID:
    1. Loads job, location, and category
    2. Marks job RUNNING
    3. Runs discovery engine
    4. Normalizes, geo-validates, deduplicates, and saves results
    5. Updates job status and audit fields
    """
    job = db.query(Job).filter(Job.job_id == job_id).first()
    if not job:
        return {
            "status": "failed",
            "job_id": job_id,
            "query": "",
            "count": 0,
            "results": [],
            "error": f"Job with ID '{job_id}' not found"
        }

    loc = db.query(Location).filter(Location.location_id == job.location_id).first()
    cat = db.query(Category).filter(Category.category_id == job.category_id).first()

    if not loc or not cat:
        job.status = "FAILED"
        job.error_message = "Associated Location or Category not found"
        db.commit()
        return {
            "status": "failed",
            "job_id": job_id,
            "query": job.search_query,
            "count": 0,
            "results": [],
            "error": job.error_message
        }

    # Atomically lock and mark RUNNING to prevent race conditions
    now = datetime.now(timezone.utc)
    updated_count = db.query(Job).filter(
        Job.job_id == job_id,
        Job.status == "PENDING"
    ).update({
        "status": "RUNNING",
        "attempt_count": Job.attempt_count + 1,
        "last_attempt_at": now
    }, synchronize_session="fetch")

    if updated_count == 0:
        db.rollback()
        return {
            "status": "failed",
            "job_id": job_id,
            "query": job.search_query,
            "count": 0,
            "results": [],
            "error": "Job is no longer PENDING or could not be claimed safely.",
            # Another batch took it first (17 Nov 2026): not a failure, the other batch runs it.
            "job_status": "SKIPPED",
        }
    db.commit()
    db.refresh(job)

    try:
        local_engine_created = False
        try:
            if custom_engine:
                engine = custom_engine
            else:
                # The engine used to be constructed bare, so its constructor
                # defaults silently won and the tuning values in config.py had
                # no effect. Pass them through so timings are configurable.
                engine = GoogleMapsDiscoveryEngine(
                    headless=settings.browser_headless,
                    navigation_timeout_ms=settings.browser_timeout_ms,
                    element_timeout_ms=settings.element_timeout_ms,
                    delay_between_listings=settings.listing_delay_seconds,
                    max_scroll_attempts=settings.max_scroll_attempts,
                )
                local_engine_created = True

            job_payload = {
                "job_id": job.job_id,
                "category": cat.category_name,
                "pincode": loc.pincode,
                "latitude": loc.latitude,
                "longitude": loc.longitude,
                "radius_km": loc.radius_km or 20.0
            }

            # Execute discovery
            discovery_res = engine.execute_discovery(job_payload, page_override=page_override)
        finally:
            if local_engine_created:
                engine.close()

        raw_listings = discovery_res.get("results", [])
        raw_status = discovery_res.get("status", "failed")
        error_msg = discovery_res.get("error")
        blocked_reason = discovery_res.get("blocked_reason")

        saved_count = 0
        updated_count_biz = 0
        duplicate_count = 0
        unidentifiable_count = 0
        uncontactable_count = 0
        detail_extraction_failed_count = 0
        persisted_results = []

        if raw_status in ("success", "partial") and raw_listings:
            # business_id is derived without place_id, so two cards Google
            # returned for the same shop under different place_ids produce
            # different dedup_keys but an identical business_id. Both are new
            # as far as the database is concerned, so both got queued and the
            # insert failed on the primary key -- taking the whole job's
            # results with it. Track what this job has already queued.
            seen_business_ids = set()

            for item in raw_listings:
                if item.get("detail_extraction_failed"):
                    detail_extraction_failed_count += 1

                normalized = normalize_business_record(item)

                # A listing with no phone, no email and no website can never
                # be reached, so it is discarded now rather than stored. One
                # with a website is kept for the moment: enrichment runs
                # after this loop and reads an address off the site, and
                # dropping it here would throw away the lead before the only
                # step that could find its contact. Those that come out of
                # enrichment still uncontactable are removed below.
                #
                # Normalization has already run, so a toll-free helpline or a
                # foreign number is None by this point: the listing survives
                # only on a number that can actually be dialled.
                if not normalized["phone"] and not normalized["email"]                         and not normalized["website"]:
                    uncontactable_count += 1
                    continue

                # Geo distance validation
                is_valid, distance_km, geo_notes = validate_geo_distance(
                    business_lat=normalized.get("latitude"),
                    business_lng=normalized.get("longitude"),
                    target_lat=loc.latitude,
                    target_lng=loc.longitude,
                    radius_km=loc.radius_km or 20.0
                )

                # Deduplication
                dedup_key = generate_dedup_key(
                    name=normalized["name"],
                    address=normalized["address"],
                    phone=normalized["phone"],
                    place_id=normalized["place_id"],
                    maps_url=normalized["google_maps_url"]
                )

                if not dedup_key:
                    # No stable identity can be established. Discard as unresolved discovery.
                    unidentifiable_count += 1
                    continue

                biz_id = generate_business_id(
                    name=normalized["name"],
                    phone=normalized["phone"],
                    lat=normalized["latitude"],
                    lng=normalized["longitude"],
                    maps_url=normalized["google_maps_url"]
                )

                # dedup_key includes place_id but business_id does not, so a shop
                # Google re-lists under a new place_id looks new by dedup_key
                # while hashing to an existing business_id. Inserting it then
                # violated the primary key and rolled back the whole job, losing
                # every business it had found. Match on either identity.
                if biz_id in seen_business_ids:
                    # Already queued in this same job; nothing new to record.
                    duplicate_count += 1
                    continue

                existing_biz = db.query(Business).filter(
                    (Business.dedup_key == dedup_key) | (Business.business_id == biz_id)
                ).first()

                if existing_biz:
                    # Update existing record if richer data
                    updated_field = False
                    if not existing_biz.phone and normalized["phone"]:
                        existing_biz.phone = normalized["phone"]
                        updated_field = True
                    if not existing_biz.address and normalized["address"]:
                        existing_biz.address = normalized["address"]
                        updated_field = True
                    if not existing_biz.website and normalized["website"]:
                        existing_biz.website = normalized["website"]
                        updated_field = True
                    if not existing_biz.place_id and normalized["place_id"]:
                        existing_biz.place_id = normalized["place_id"]
                        updated_field = True
                    if existing_biz.latitude is None and normalized["latitude"] is not None:
                        existing_biz.latitude = normalized["latitude"]
                        existing_biz.longitude = normalized["longitude"]
                        existing_biz.distance_km = distance_km
                        existing_biz.is_valid = is_valid
                        existing_biz.validation_errors = json.dumps(geo_notes) if geo_notes else None
                        updated_field = True

                    # Found again by a search for someone else (a DC search finding
                    # a CSP's shop): it now counts for both.
                    flag = HIRING_FOR.get(job.hiring_for or "CSP", HIRING_FOR["CSP"])[0]
                    if not getattr(existing_biz, flag, False):
                        setattr(existing_biz, flag, True)
                        updated_field = True
                    # The search's own label goes on it too (1 Dec 2026).
                    if job.label and add_label(existing_biz, job.label):
                        updated_field = True

                    if updated_field:
                        updated_count_biz += 1
                    else:
                        duplicate_count += 1

                    persisted_results.append({
                        "business_id": existing_biz.business_id,
                        "name": existing_biz.name,
                        "phone": existing_biz.phone,
                        "address": existing_biz.address,
                        "is_valid": existing_biz.is_valid,
                        "distance_km": existing_biz.distance_km,
                        "is_duplicate": True
                    })
                else:
                    seen_business_ids.add(biz_id)
                    new_biz = Business(
                        business_id=biz_id,
                        job_id=job.job_id,
                        name=normalized["name"],
                        address=normalized["address"],
                        phone=normalized["phone"],
                        email=normalized["email"],
                        website=normalized["website"],
                        google_maps_url=normalized["google_maps_url"],
                        place_id=normalized["place_id"],
                        category=cat.category_name,
                        district=loc.district,
                        state=loc.state,
                        tehsil=loc.tehsil,
                        officename=loc.anchor_name,
                        latitude=normalized["latitude"],
                        longitude=normalized["longitude"],
                        distance_km=distance_km,
                        source_query=job.search_query,
                        dedup_key=dedup_key,
                        is_valid=is_valid,
                        validation_errors=json.dumps(geo_notes) if geo_notes else None,
                        **_hiring_flags(job.hiring_for),
                    )
                    if job.label:
                        add_label(new_biz, job.label)
                    db.add(new_biz)
                    saved_count += 1
                    persisted_results.append({
                        "business_id": biz_id,
                        "name": normalized["name"],
                        "phone": normalized["phone"],
                        "address": normalized["address"],
                        "is_valid": is_valid,
                        "distance_km": distance_km,
                        "is_duplicate": False
                    })

        # Update base job status
        completion_time = datetime.now(timezone.utc)
        job.listings_found = len(raw_listings)
        job.businesses_saved = saved_count
        job.completed_at = completion_time

        base_status = "COMPLETED"
        if raw_status == "blocked":
            base_status = "BLOCKED"
            job.blocked_reason = blocked_reason or "CAPTCHA or access restriction"
            job.error_message = error_msg
        elif raw_status == "failed":
            base_status = "FAILED"
            job.error_message = error_msg
        elif raw_status == "zero_results":
            base_status = "COMPLETED"
            job.error_message = None
        elif raw_status == "partial":
            base_status = "PARTIAL"
            job.error_message = f"Extracted {len(raw_listings)} listings with some detail extraction failures"
        else:
            base_status = "COMPLETED"
            job.error_message = None

        job.status = base_status
        db.commit()

        emails_found = 0
        emails_not_found = 0
        emails_failed = 0

        # Email Enrichment Phase
        try:
            businesses_in_job = db.query(Business).filter(Business.job_id == job.job_id).all()
            to_enrich_dicts = []

            for b in businesses_in_job:
                if b.website:
                    if b.email:
                        if not b.email_enrichment_status:
                            b.email_enrichment_status = "skipped_existing_email"
                    else:
                        to_enrich_dicts.append({
                            "business_id": b.business_id,
                            "name": b.name,
                            "website": b.website
                        })

            if to_enrich_dicts:
                from src.services.email_enricher import email_enricher
                enrichment_results = email_enricher.enrich_batch(to_enrich_dicts)

                now_dt = datetime.now(timezone.utc)
                for res in enrichment_results:
                    b_model = next((b for b in businesses_in_job if b.business_id == res["business_id"]), None)
                    if b_model:
                        if res["email"]:
                            b_model.email = res["email"]
                        b_model.email_source_url = res.get("email_source_url")
                        b_model.email_enrichment_status = res.get("email_enrichment_status")
                        b_model.email_enriched_at = now_dt

                        status_val = b_model.email_enrichment_status
                        if status_val == "found":
                            emails_found += 1
                        elif status_val in ("not_found", "no_website"):
                            emails_not_found += 1
                        elif status_val in ("error", "timeout", "blocked"):
                            emails_failed += 1

                if emails_failed > 0 and job.status == "COMPLETED":
                    job.status = "PARTIAL"
                    if not job.error_message:
                        job.error_message = "Enrichment partial failures"
                    else:
                        job.error_message += " | Enrichment partial failures"

                db.commit()
            else:
                db.commit() # commit the skipped statuses

            # Enrichment has had its turn. Anything still carrying neither a
            # phone nor an email is a row no campaign can ever use, so it
            # goes rather than sitting in the table inflating the count.
            stranded = db.query(Business).filter(
                Business.job_id == job.job_id,
                (Business.phone.is_(None)) | (Business.phone == ""),
            ).filter(
                (Business.email.is_(None)) | (Business.email == ""),
            ).all()
            for row in stranded:
                db.delete(row)
                uncontactable_count += 1
                saved_count -= 1
            if stranded:
                job.businesses_saved = max(0, saved_count)
                db.commit()
                logger.info(
                    f"job_manager job_id={job_id} event=UNCONTACTABLE_DROPPED "
                    f"count={len(stranded)}"
                )
        except Exception as enrich_err:
            logger.error(f"Email enrichment failed for Job {job_id}: {enrich_err}")
            if job.status == "COMPLETED":
                job.status = "PARTIAL"
                if not job.error_message:
                    job.error_message = "Enrichment phase failed"
                else:
                    job.error_message += " | Enrichment phase failed"
            db.commit()

        return {
            "status": "success" if job.status in ("COMPLETED", "PARTIAL") else "failed",
            "job_id": job.job_id,
            "job_status": job.status,
            "query": job.search_query,
            "listings_found": len(raw_listings),
            "businesses_saved": saved_count,
            "businesses_updated": updated_count_biz,
            "businesses_duplicate": duplicate_count,
            "unidentifiable_count": unidentifiable_count,
            "uncontactable_count": uncontactable_count,
            "detail_extraction_failed_count": detail_extraction_failed_count,
            "emails_found": emails_found,
            "emails_not_found": emails_not_found,
            "emails_failed": emails_failed,
            "results": persisted_results,
            "error": job.error_message,
            "blocked_reason": job.blocked_reason
        }

    except Exception as e:
        logger.error(f"Unexpected error executing job {job_id}: {e}")
        db.rollback()
        job.status = "FAILED"
        job.error_message = f"Internal System Error: {str(e)}"
        db.commit()
        return {
            "status": "failed",
            "job_id": job_id,
            "job_status": "FAILED",
            "query": job.search_query if job else "",
            "listings_found": 0,
            "businesses_saved": 0,
            "businesses_updated": 0,
            "businesses_duplicate": 0,
            "unidentifiable_count": 0,
            "uncontactable_count": 0,
            "detail_extraction_failed_count": 0,
            "emails_found": 0,
            "emails_not_found": 0,
            "emails_failed": 0,
            "results": [],
            "error": str(e),
            "blocked_reason": None
        }
def drop_uncontactable(db: Session) -> int:
    """
    Removes businesses left with neither a phone nor an email by a job that
    never reached its own clean-up.

    A job saves website-only listings, looks for their email, and deletes
    the ones it finds none for. A job cut off in between — a restart, or a
    timeout that abandons it — leaves those rows behind for good. Rows of a
    job that is still RUNNING are left alone: it has not had its turn yet.
    """
    from src.models.business import CONTACTABLE

    running = db.query(Job.job_id).filter(Job.status == "RUNNING")
    stranded = db.query(Business).filter(~CONTACTABLE, ~Business.job_id.in_(running)).all()
    for row in stranded:
        db.delete(row)
    if stranded:
        db.commit()
        logger.info(f"job_manager event=UNCONTACTABLE_SWEPT count={len(stranded)}")
    return len(stranded)


def retry_job(job_id: str, db: Session) -> Dict[str, Any]:
    job = db.query(Job).filter(Job.job_id == job_id).first()
    if not job:
        return {"error": "Job not found", "job_id": job_id}

    prev_status = job.status
    job.status = "PENDING"
    job.error_message = None
    job.blocked_reason = None
    db.commit()

    return {
        "job_id": job.job_id,
        "previous_status": prev_status,
        "new_status": "PENDING",
        "attempt_count": job.attempt_count,
        "message": "Job queued for retry"
    }

def retry_all_jobs(db: Session, target_status: str = "FAILED") -> Dict[str, Any]:
    jobs_to_retry = db.query(Job).filter(Job.status == target_status).all()
    count = 0
    for j in jobs_to_retry:
        j.status = "PENDING"
        j.error_message = None
        j.blocked_reason = None
        count += 1
    db.commit()
    return {
        "jobs_retried": count,
        "message": f"{count} jobs queued for retry"
    }

def recover_stale_jobs(db: Session, max_age_minutes: int = 30) -> Dict[str, Any]:
    """Finds RUNNING jobs older than max_age_minutes and resets them to PENDING."""
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    threshold = now - timedelta(minutes=max_age_minutes)

    stale_jobs = db.query(Job).filter(
        Job.status == "RUNNING",
        Job.last_attempt_at < threshold
    ).all()

    count = 0
    for j in stale_jobs:
        j.status = "PENDING"
        j.error_message = "Recovered from stale RUNNING state"
        j.blocked_reason = None
        count += 1

    db.commit()
    logger.info(f"Recovered {count} stale RUNNING jobs.")
    return {"recovered_count": count}

def auto_retry_failed_jobs(db: Session, max_retries: int = 3) -> Dict[str, Any]:
    """Finds FAILED jobs with attempt_count < max_retries and sets them to PENDING."""
    failed_jobs = db.query(Job).filter(
        Job.status == "FAILED",
        Job.attempt_count < max_retries
    ).all()

    count = 0
    for j in failed_jobs:
        j.status = "PENDING"
        j.error_message = "Auto-queued for retry"
        count += 1

    db.commit()
    logger.info(f"Auto-retried {count} FAILED jobs.")
    return {"retried_count": count}
