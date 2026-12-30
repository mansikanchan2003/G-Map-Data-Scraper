import uuid
import time
import os
import re
import json
from datetime import datetime, timezone
from sqlalchemy.orm import Session
import logging

from src.models.whatsapp import (
    WhatsAppCampaign, WhatsAppCampaignRecipient,
    WhatsAppCampaignLog, WhatsAppTemplate
)
from src.models.whatsapp import WhatsAppDispatchAttempt
from src.services.whatsapp_dispatch_ownership import claim_attempt, transition_to_sending
from src.services.whatsapp_usage import record_dispatch_event
from sqlalchemy import func
from src.services.whatsapp_normalizer import WhatsAppNormalizer
from src.services.meta_whatsapp_service import MetaWhatsAppService
from src.services.creative_brief import meta_language
from src.services import number_health
from src.services import campaign_buttons

logger = logging.getLogger("gmap_scraper.whatsapp_campaign")

# Named placeholders a template body may use, in the order Meta will see them
# as {{1}}, {{2}}. Order matters: Meta matches parameters positionally, so the
# sequence here must be the sequence used when sending.
TEMPLATE_PLACEHOLDERS = ("{{name}}", "{{link}}")
# Origins whose templates list their own blanks in generation["variables"].
DECLARES_VARIABLES = ("sheet", "agent", "website_nudge")
# What a business record can fill, for audiences picked from scraped data.
BUSINESS_FIELDS = ("name", "category", "district", "state", "tehsil")


def ordered_placeholders(body: str, names=TEMPLATE_PLACEHOLDERS) -> list:
    """Placeholders present in a body, ordered by where they first appear."""
    found = [(body.index(ph), ph) for ph in names if ph in (body or "")]
    return [ph for _pos, ph in sorted(found)]


def template_placeholders(template) -> list:
    """
    The placeholders a template is registered and sent with, in Meta's order.

    {{name}} and {{link}} for every template. One made from a sheet, or by
    the business agent, also declares its own blanks ({{amount}},
    {{category}}); nothing else in a body is treated as a placeholder, so an
    older template carrying a stray "{{...}}" keeps the parameters Meta
    approved it with.
    """
    names = TEMPLATE_PLACEHOLDERS
    if getattr(template, "origin", None) in DECLARES_VARIABLES:
        declared = ((getattr(template, "generation", None) or {}).get("variables") or [])
        names = names + tuple("{{%s}}" % k for k in declared if "{{%s}}" % k not in names)
    return ordered_placeholders(template.body or "", names)


def _example_for(template, placeholder: str) -> str:
    """What Meta's reviewer is shown in place of a placeholder."""
    key = placeholder[2:-2]
    examples = ((getattr(template, "generation", None) or {}).get("examples") or {})
    if examples.get(key):
        return str(examples[key])
    if placeholder == "{{name}}":
        return "Sample Business"
    if placeholder == "{{link}}":
        # Meta's reviewer opens the example, so it is the real redirect's
        # address, which forwards an unknown token to the campaign page.
        base = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
        if base:
            return f"{base}/r/0123456789abcdef"
        return ((getattr(template, "generation", None) or {}).get("link_target")
                or "https://example.com/r/abc123")
    return "sample"


# --- Header media: Meta's id kept and reused ---------------------------------
#
# The server uploads to Meta very slowly (a 2.1 MB video took 278 s on 30 Oct
# 2026), so a header uploaded in 30 seconds timed out and the campaign failed
# before sending. The upload now gets HEADER_UPLOAD_TIMEOUT (the campaign runs
# in the background), and Meta's id for the file is kept for HEADER_MEDIA_DAYS
# (Meta keeps media 30 days), so the same template's next campaigns reuse it.

HEADER_UPLOAD_TIMEOUT = 1800
HEADER_MEDIA_DAYS = 25
HEADER_MEDIA_KEY = "header_media:"


def _kept_header(db, path: str):
    """(setting row or None, kept id or None) for this file, unchanged and within HEADER_MEDIA_DAYS."""
    from datetime import timedelta
    from src.models.app_setting import AppSetting
    try:
        row = db.query(AppSetting).filter(AppSetting.key == HEADER_MEDIA_KEY + os.path.basename(path)).first()
        kept = json.loads(row.value) if row is not None and isinstance(row.value, str) else {}
        stamp = f"{os.path.getsize(path)}:{int(os.path.getmtime(path))}"
        fresh = kept.get("media_id") and kept.get("file") == stamp and kept.get("uploaded_at") and \
            datetime.now(timezone.utc) - datetime.fromisoformat(kept["uploaded_at"]) < timedelta(days=HEADER_MEDIA_DAYS)
        return row, (kept["media_id"] if fresh else None)
    except Exception:
        return None, None


def _keep_header(db, path: str, media_id: str) -> None:
    from src.models.app_setting import AppSetting
    try:
        value = json.dumps({"media_id": media_id, "file": f"{os.path.getsize(path)}:{int(os.path.getmtime(path))}",
                            "uploaded_at": datetime.now(timezone.utc).isoformat()})
        row = db.query(AppSetting).filter(AppSetting.key == HEADER_MEDIA_KEY + os.path.basename(path)).first()
        if row is not None and hasattr(row, "value") and isinstance(getattr(row, "value", None), str):
            row.value = value
        else:
            db.add(AppSetting(key=HEADER_MEDIA_KEY + os.path.basename(path), value=value))
        db.commit()
    except Exception as e:
        logger.warning(f"whatsapp_campaign event=HEADER_ID_NOT_KEPT error={type(e).__name__}")
        try:
            db.rollback()
        except Exception:
            pass


def _number_guard(db) -> dict:
    """The number guard's verdict; if it cannot be worked out, send as before."""
    try:
        from src.services import number_health
        return number_health.check(db)
    except Exception as e:
        logger.warning(f"whatsapp_campaign event=NUMBER_GUARD_ERROR error={type(e).__name__}")
        try:
            db.rollback()
        except Exception:
            pass
        return {"go": True, "delay": 0.05, "level": "unknown"}


def _sending_on(db) -> bool:
    """The admin's campaign kill switch; on unless turned off (and on if it cannot be read)."""
    try:
        from src.services import agent_controls
        return bool(agent_controls.is_on(db, "campaign_sending"))
    except Exception:
        return True


def unfilled_blanks(template) -> list:
    """
    Blanks in the body that would reach Meta as literal text, such as
    {{category}} in a template made on the Templates page, which only fills
    {{name}} and {{link}}. Meta rejects those as INVALID_FORMAT (the user's
    Gujarati video templates, 2026-10-27).
    """
    known = set(template_placeholders(template))
    return [b for b in dict.fromkeys(re.findall(r"\{\{\s*[^{}]*\}\}", template.body or "")) if b not in known]


def tracking_link_for(token: str, target: str = None) -> str:
    """
    The per-recipient link that records a click and forwards to the campaign
    destination. Returns the plain destination when no public base URL is
    configured, so messages still carry a working link before the redirect is
    reachable from the internet.

    `target` is a template's own destination, where it names one.
    """
    base = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
    target = target or os.environ.get(
        "CAMPAIGN_LINK_TARGET_URL", "https://kiosk.eko.in/signup?utm_source=DISHA"
    )
    if not base or not token:
        return target
    return f"{base}/r/{token}"


def meta_template_name_for(local_name: str) -> str:
    """
    Meta template names must match ^[a-z0-9_]+$, so a display name like
    "Diwali Offer 2026" cannot be used as-is.
    """
    cleaned = re.sub(r"[^a-z0-9]+", "_", (local_name or "").lower()).strip("_")
    return (cleaned or "template")[:512]


def build_meta_components(template, header_handle: str = None) -> list:
    """
    Translates a local template row into the component list Meta expects when
    a template is submitted for review.

    Two differences from how the template is stored locally:
      * Meta uses positional placeholders ({{1}}), not named ones ({{name}}).
      * A media header must carry an example handle from the resumable upload.
    """
    components = []

    header_type = (template.header_type or "NONE").upper()
    if header_type in ("IMAGE", "VIDEO", "DOCUMENT"):
        header = {"type": "HEADER", "format": header_type}
        if header_handle:
            header["example"] = {"header_handle": [header_handle]}
        components.append(header)
    elif header_type == "TEXT" and template.header_content:
        components.append({"type": "HEADER", "format": "TEXT",
                           "text": template.header_content})

    body_text = template.body or ""
    placeholders = template_placeholders(template)
    if placeholders:
        examples = []
        for index, placeholder in enumerate(placeholders, start=1):
            body_text = body_text.replace(placeholder, "{{%d}}" % index)
            examples.append(_example_for(template, placeholder))
        components.append({"type": "BODY", "text": body_text,
                           "example": {"body_text": [examples]}})
    else:
        components.append({"type": "BODY", "text": body_text})

    if template.footer:
        components.append({"type": "FOOTER", "text": template.footer})

    buttons = []
    for btn in (template.buttons or []):
        btn_type = btn.get("type")
        if btn_type == "QUICK_REPLY":
            text = btn.get("text")
            # A draft written before "Webinar Chahiye" became "Personal
            # Guidance Chahiye" goes to Meta with the current label.
            if campaign_buttons.is_webinar(text):
                text = campaign_buttons.webinar_label(template.language_code)
            buttons.append({"type": "QUICK_REPLY", "text": text})
        elif btn_type == "URL":
            url = (btn.get("url") or "").strip()
            if not url:
                # Sending it anyway means Meta rejects the whole template with
                # a message that does not name the button.
                raise ValueError(
                    f"The “{btn.get('text') or 'Visit Website'}” button has no URL."
                )
            entry = {"type": "URL", "text": btn.get("text"), "url": url}
            if "{{" in url:
                # Meta refuses a dynamic URL without a worked example of what
                # the placeholder will be filled with — it reviews the address
                # people will actually land on, not the template.
                entry["example"] = [url.replace("{{1}}", "0123456789abcdef")]
            buttons.append(entry)
        elif btn_type == "PHONE_NUMBER":
            # Previously dropped here without a word, so a Call button composed
            # in the UI simply never reached the template Meta approved.
            phone = (btn.get("phone_number") or "").strip()
            if not phone:
                raise ValueError(
                    f"The “{btn.get('text') or 'Call Phone'}” button has no number."
                )
            buttons.append({"type": "PHONE_NUMBER", "text": btn.get("text"),
                            "phone_number": phone})
    if buttons:
        components.append({"type": "BUTTONS", "buttons": buttons})

    return components


def required_variables(template) -> list:
    """Sheet columns a recipient must carry a value for, {{name}} and {{link}} aside."""
    return [ph[2:-2] for ph in template_placeholders(template) if ph not in TEMPLATE_PLACEHOLDERS]


def parameter_value(rec, placeholder: str, template=None) -> str:
    """
    What fills one placeholder for one recipient.

    The link is always the recipient's own tracking link. Anything else comes
    from the sheet the recipient was uploaded with, and {{name}} falls back
    to the contact's name. Newlines are flattened, since Meta refuses a
    parameter that contains one.
    """
    from src.services.sheet_templates import clean_parameter

    if placeholder == "{{link}}":
        own = ((getattr(template, "generation", None) or {}).get("link_target")
               if getattr(template, "origin", None) in DECLARES_VARIABLES else None)
        return tracking_link_for(rec.tracking_token, own)
    key = placeholder[2:-2]
    value = clean_parameter((rec.variables or {}).get(key) or "")
    if not value and key == "name":
        value = clean_parameter(rec.name or "") or "there"
    return value


class WhatsAppTemplateSubmissionService:
    """Submits a locally-composed template to Meta for approval."""

    def __init__(self, db: Session):
        self.db = db
        self.meta_service = MetaWhatsAppService()

    def submit(self, template, category: str = "MARKETING") -> dict:
        meta_name = template.meta_template_name or meta_template_name_for(template.name)
        blanks = unfilled_blanks(template)
        if blanks:
            return {"status": "failed", "error": (
                f"The message has {', '.join(blanks)}, which a template made here cannot fill; Meta would "
                "reject it as INVALID_FORMAT. Use only {{name}} and {{link}}, or make the template from a "
                "messages sheet or Business Data to use other blanks.")}

        # Odia has no code at Meta; see creative_brief.META_LANGUAGE_FALLBACK.
        language = meta_language(template.language_code) or "en_US"

        # A media header needs an example handle, produced by uploading the
        # local file through Meta's resumable upload endpoint.
        header_handle = None
        header_type = (template.header_type or "NONE").upper()
        if header_type in ("IMAGE", "VIDEO", "DOCUMENT"):
            if not template.header_content:
                return {"status": "failed",
                        "error": f"Template has header type {header_type} but no media attached."}

            try:
                header_data = json.loads(template.header_content)
            except (ValueError, TypeError):
                header_data = {"source_type": "url", "url": template.header_content}

            if header_data.get("source_type") == "upload":
                media_id = header_data.get("media_id")
                local_path = os.path.join("data", "whatsapp_media", os.path.basename(media_id or ""))
                upload = self.meta_service.upload_resumable(local_path)
                if upload["status"] != "success":
                    return {"status": "failed", "error": upload["error"]}
                header_handle = upload["handle"]
            else:
                return {"status": "failed",
                        "error": "Template submission needs an uploaded media file; a URL header cannot be used as the approval example."}

        components = build_meta_components(template, header_handle)

        logger.info(
            f"whatsapp_template event=TEMPLATE_SUBMIT_STARTED template_id={template.template_id} "
            f"meta_name={meta_name} language={language} category={category}"
        )

        result = self.meta_service.create_message_template(
            name=meta_name, language=language, category=category, components=components
        )

        if result["status"] != "success":
            # 2388024 means a template with this name+language already exists in
            # the WABA -- typically a re-submit, or one created directly in the
            # Meta console. The local row just needs to be pointed at it;
            # failing here would leave a template that can never be sent.
            if result.get("error_subcode") == 2388024:
                existing = self.meta_service.find_approved_template(meta_name, language)
                template.meta_template_name = meta_name
                template.language_code = language
                template.status = "APPROVED" if existing.get("ok") else "PENDING"
                self.db.commit()
                logger.info(
                    f"whatsapp_template event=TEMPLATE_ALREADY_ON_META "
                    f"template_id={template.template_id} meta_name={meta_name} "
                    f"status={template.status}"
                )
                return {"status": "success", "meta_template_name": meta_name,
                        "language_code": language, "meta_status": template.status,
                        "id": None, "note": "Template already existed in Meta; linked to it."}

            logger.error(
                f"whatsapp_template event=TEMPLATE_SUBMIT_FAILED template_id={template.template_id} "
                f"error={result['error']}"
            )
            return {"status": "failed", "error": result["error"],
                    "error_code": result.get("error_code")}

        # Record what Meta now knows this template as, so sending resolves it.
        template.meta_template_name = meta_name
        template.language_code = language
        template.category = (category or "MARKETING").upper()
        # Meta returns the review state on submit; store its wording so the
        # dashboard and the Meta console never disagree.
        template.status = (result.get("template_status") or "PENDING").upper()
        self.db.commit()

        logger.info(
            f"whatsapp_template event=TEMPLATE_SUBMITTED template_id={template.template_id} "
            f"meta_name={meta_name} meta_status={result.get('template_status')}"
        )
        return {"status": "success", "meta_template_name": meta_name,
                "language_code": language,
                "meta_status": result.get("template_status"), "id": result.get("id")}


class WhatsAppTemplateEditService:
    """Sends an edited local template back to Meta so sends actually change."""

    def __init__(self, db: Session):
        self.db = db
        self.meta_service = MetaWhatsAppService()

    def push(self, template) -> dict:
        if not template.meta_template_name:
            return {"status": "skipped",
                    "error": "Template has not been submitted to Meta yet, so there is nothing to update."}

        blanks = unfilled_blanks(template)
        if blanks:
            return {"status": "failed", "error": (
                f"The message has {', '.join(blanks)}, which a template made here cannot fill; Meta would "
                "reject it as INVALID_FORMAT. Use only {{name}} and {{link}}, or make the template from a "
                "messages sheet or Business Data to use other blanks.")}

        # Odia has no code at Meta; see creative_brief.META_LANGUAGE_FALLBACK.
        language = meta_language(template.language_code) or "en_US"
        meta_id = self.meta_service.find_template_id(template.meta_template_name, language)
        if not meta_id:
            return {"status": "failed",
                    "error": f"Could not find '{template.meta_template_name}' ({language}) in the WhatsApp Business Account."}

        # Media headers need a fresh example handle on every edit.
        header_handle = None
        header_type = (template.header_type or "NONE").upper()
        if header_type in ("IMAGE", "VIDEO", "DOCUMENT") and template.header_content:
            try:
                header_data = json.loads(template.header_content)
            except (ValueError, TypeError):
                header_data = {"source_type": "url", "url": template.header_content}
            if header_data.get("source_type") == "upload":
                media_id = header_data.get("media_id")
                local_path = os.path.join("data", "whatsapp_media", os.path.basename(media_id or ""))
                upload = self.meta_service.upload_resumable(local_path)
                if upload["status"] != "success":
                    return {"status": "failed", "error": upload["error"]}
                header_handle = upload["handle"]

        components = build_meta_components(template, header_handle)
        result = self.meta_service.update_message_template(
            meta_id, components, category=template.category
        )

        if result["status"] != "success":
            logger.error(
                f"whatsapp_template event=TEMPLATE_EDIT_FAILED "
                f"template_id={template.template_id} error={result['error']}"
            )
            return {"status": "failed", "error": result["error"]}

        # An edit sends the template back through review.
        template.status = "PENDING"
        self.db.commit()
        logger.info(
            f"whatsapp_template event=TEMPLATE_EDIT_PUSHED template_id={template.template_id} "
            f"meta_name={template.meta_template_name}"
        )
        return {"status": "success", "meta_status": "PENDING"}


class WhatsAppCampaignService:
    def __init__(self, db: Session):
        self.db = db
        self.meta_service = MetaWhatsAppService()

    def create_campaign_and_recipients(self, name: str, template_id: str, account_id: str, data_source_type: str, contacts: list) -> WhatsAppCampaign:
        """
        Creates a new campaign in PENDING state and processes all contacts.
        Normalizes and deduplicates contacts before saving them as recipients.
        """
        campaign_id = uuid.uuid4().hex

        campaign = WhatsAppCampaign(
            campaign_id=campaign_id,
            name=name,
            template_id=template_id,
            account_id=account_id,
            data_source_type=data_source_type,
            status="PENDING",
            total_contacts=len(contacts),
            successful_count=0,
            failed_count=0,
            skipped_count=0,
            pending_count=0
        )
        self.db.add(campaign)
        self.db.flush() # get the ID ready

        seen_phones = set()
        recipients = []
        pending = 0
        skipped = 0
        # Numbers that asked not to be messaged (services/opt_out): never sent a campaign.
        from src.services import opt_out
        try:
            opted_out = opt_out.phones(self.db)
        except Exception:
            opted_out = set()

        # A template made from a sheet fills its columns from each recipient's
        # own row, so someone without a value for one cannot be sent it.
        from src.services.sheet_templates import cell_text, column_key
        template = self.db.query(WhatsAppTemplate).filter(
            WhatsAppTemplate.template_id == template_id).first()
        needed = required_variables(template) if template else []

        # An audience picked from scraped data carries business ids, not
        # sheet columns: its blanks are filled from each business's record.
        businesses = {}
        if needed and any(c.get("business_id") and not c.get("variables") for c in contacts):
            from src.models import Business
            ids = [c["business_id"] for c in contacts if c.get("business_id")]
            for i in range(0, len(ids), 500):
                for b in self.db.query(Business).filter(Business.business_id.in_(ids[i:i + 500])):
                    businesses[b.business_id] = {f: getattr(b, f) for f in BUSINESS_FIELDS}

        for c in contacts:
            raw_phone = c.get("phone")
            name = c.get("name")
            business_id = c.get("business_id")
            # Keyed by the sheet's own headers; stored by the placeholder
            # names the template uses for them.
            raw = c.get("variables") or businesses.get(c.get("business_id")) or {}
            variables = {
                column_key(k): cell_text(v)
                for k, v in raw.items()
                if cell_text(v)
            } or None
            missing = [k for k in needed if not (variables or {}).get(k)]

            canonical, error = WhatsAppNormalizer.normalize_phone(raw_phone)

            if not error and missing:
                error = "No value for " + ", ".join("{{%s}}" % k for k in missing)

            if error:
                status = "SKIPPED"
                reason = error
                skipped += 1
            else:
                if canonical in opted_out:
                    status = "SKIPPED"
                    reason = "Asked not to be messaged"
                    skipped += 1
                elif canonical in seen_phones:
                    status = "SKIPPED"
                    reason = "Duplicate number"
                    skipped += 1
                else:
                    seen_phones.add(canonical)
                    status = "PENDING"
                    reason = None
                    pending += 1

            recipient = WhatsAppCampaignRecipient(
                recipient_id=uuid.uuid4().hex,
                # Own token per recipient: without it a click cannot be
                # attributed, and unique vs repeat visits are unknowable.
                tracking_token=uuid.uuid4().hex,
                campaign_id=campaign_id,
                business_id=business_id,
                name=name,
                variables=variables,
                phone=canonical or str(raw_phone)[:20], # Save whatever we have if it's invalid
                status=status,
                reason=reason
            )
            recipients.append(recipient)

        self.db.bulk_save_objects(recipients)

        campaign.pending_count = pending
        campaign.skipped_count = skipped

        self.db.commit()
        return campaign

    def execute_campaign(self, campaign_id: str):
        """Run the existing dispatch owner through one typed, single-attempt worker."""
        from src.services import template_workers

        task = template_workers.WorkerTask(
            parent_id=campaign_id,
            task_id=f"campaign:{campaign_id}",
            parent_agent="campaign_sender",
            worker_type=template_workers.WorkerType.CAMPAIGN_EXECUTION,
            input=template_workers.CampaignExecutionInput(campaign_id=campaign_id),
        )

        def dispatch_existing_campaign(worker_input):
            self._execute_campaign_owned(worker_input.campaign_id)
            # The campaign's persisted state and recipient rows remain the
            # source of truth; this only confirms the owned handler returned.
            return {"campaign_id": worker_input.campaign_id, "handler_returned": True}

        template_workers.execute(task, dispatch_existing_campaign)

    def _execute_campaign_owned(self, campaign_id: str):
        """
        Background task to execute a campaign.
        Iterates over PENDING recipients, calls Meta API, logs results.
        """
        # We need a new session if this is running in a background task
        # But wait, FastAPI BackgroundTasks doesn't automatically give a new session.
        # The caller should ideally pass the campaign_id, and we should create a session.
        # Since we are given `self.db`, if the original request closed it, this will fail.
        # Let's import SessionLocal to be safe.
        from src.database import SessionLocal

        db = SessionLocal()
        try:
            # Atomic Campaign Claim
            updated = db.query(WhatsAppCampaign)\
                .filter(WhatsAppCampaign.campaign_id == campaign_id, WhatsAppCampaign.status == "PENDING")\
                .update({"status": "RUNNING", "started_at": datetime.now(timezone.utc)}, synchronize_session=False)
            db.commit()

            if updated == 0:
                logger.info(f"Campaign {campaign_id} already claimed or not pending.")
                return

            campaign = db.query(WhatsAppCampaign).filter(WhatsAppCampaign.campaign_id == campaign_id).first()
            if not campaign:
                return

            def fail_campaign(reason: str, provider_code: str = None):
                """
                Abort the campaign without sending, and persist WHY.

                Campaign-level aborts used to reach only the Python logger, which
                left the UI showing FAILED with no recoverable reason. They are
                now written to whatsapp_campaign_logs like any send failure.
                """
                campaign.status = "FAILED"
                campaign.completed_at = datetime.now(timezone.utc)
                db.add(WhatsAppCampaignLog(
                    log_id=uuid.uuid4().hex,
                    campaign_id=campaign_id,
                    recipient_id=None,
                    status="ERROR",
                    provider_status=None,
                    provider_code=provider_code,
                    error_reason=reason,
                    duration_ms=None,
                ))
                db.commit()
                logger.error(f"whatsapp_campaign campaign_id={campaign_id} event=CAMPAIGN_FAILED error={reason}")

            template = db.query(WhatsAppTemplate).filter(WhatsAppTemplate.template_id == campaign.template_id).first()
            if not template:
                fail_campaign("Template not found: the campaign references a template that no longer exists.")
                return

            # Template validation
            if template.header_type in ["IMAGE", "VIDEO"] and not template.header_content:
                fail_campaign(f"Missing required header media for header type {template.header_type}.")
                return

            if template.buttons:
                for btn in template.buttons:
                    if btn.get("type") not in ["QUICK_REPLY", "URL", "PHONE_NUMBER"]:
                        fail_campaign(f"Unsupported button type: {btn.get('type')}.")
                        return

            # --- Meta pre-flight ------------------------------------------------
            # Meta resolves a send by (template name, language) against APPROVED
            # templates in the WABA. Checking once here turns what used to be N
            # separate rejected sends into a single actionable failure.
            meta_template_name = template.meta_template_name or template.name
            language_code = template.language_code or "en_US"

            preflight = self.meta_service.find_approved_template(meta_template_name, language_code)
            if not preflight["ok"]:
                available = ", ".join(preflight.get("available") or []) or "none"
                fail_campaign(
                    f"{preflight['error']} Approved templates available: {available}.",
                    provider_code="132001",
                )
                return

            logger.info(
                f"whatsapp_campaign campaign_id={campaign_id} event=TEMPLATE_VALIDATED "
                f"template={meta_template_name} language={language_code}"
            )

            # --- Header media pre-flight ----------------------------------------
            # The media is uploaded to Meta once per recipient. If it is missing
            # or over Meta's size limit every one of those uploads fails, so it
            # is checked once here and the campaign stops with a usable reason
            # instead of a generic "unexpected error".
            if template.header_type in ("IMAGE", "VIDEO") and template.header_content:
                try:
                    header_check = json.loads(template.header_content)
                except (ValueError, TypeError):
                    header_check = {"source_type": "url", "url": template.header_content}

                if header_check.get("source_type") == "upload":
                    media_id = header_check.get("media_id")
                    media_path = os.path.join("data", "whatsapp_media", os.path.basename(media_id or ""))
                    if not media_id or not os.path.exists(media_path):
                        fail_campaign(
                            f"Header media file is missing on the server ({media_id or 'no file'}). "
                            f"Re-upload the {template.header_type.lower()} in the template and try again."
                        )
                        return

                    limit_mb = 5.0 if template.header_type == "IMAGE" else 16.0
                    size_mb = os.path.getsize(media_path) / 1024 / 1024
                    if size_mb > limit_mb:
                        fail_campaign(
                            f"Header {template.header_type.lower()} is {size_mb:.1f}MB, but WhatsApp "
                            f"allows at most {limit_mb:g}MB. Compress it and re-upload the template media."
                        )
                        return

            # --- Header media: uploaded once, reused for every recipient -------
            # It used to be re-uploaded per recipient, so a 365-contact campaign
            # pushed the same PNG to Meta 365 times. That was slow and gave a
            # transient network error 365 chances to land; one read timeout on
            # upload #201 aborted a whole campaign mid-run.
            shared_header_payload = None
            if template.header_type in ("IMAGE", "VIDEO") and template.header_content:
                media_type = template.header_type.lower()
                try:
                    header_data = json.loads(template.header_content)
                except (ValueError, TypeError):
                    header_data = {"source_type": "url", "url": template.header_content}

                if header_data.get("source_type") == "url":
                    shared_header_payload = {"link": header_data.get("url")}
                else:
                    media_id = header_data.get("media_id")
                    local_path = os.path.join("data", "whatsapp_media", os.path.basename(media_id or ""))
                    _row, meta_media_id = _kept_header(db, local_path)
                    if meta_media_id:
                        logger.info(f"whatsapp_campaign campaign_id={campaign_id} event=MEDIA_REUSED")
                    # A media upload is worth retrying: it is one call for the
                    # whole campaign, so a transient failure here is expensive.
                    # The link to Meta is slow, so each try may take minutes.
                    for attempt in range(0 if meta_media_id else 2):
                        started = time.monotonic()
                        meta_media_id = self.meta_service.upload_media(local_path, media_type,
                                                                       timeout=HEADER_UPLOAD_TIMEOUT)
                        if meta_media_id:
                            logger.info(f"whatsapp_campaign campaign_id={campaign_id} event=MEDIA_UPLOADED "
                                        f"seconds={round(time.monotonic() - started)}")
                            _keep_header(db, local_path, meta_media_id)
                            break
                        if attempt < 1:
                            logger.warning(
                                f"whatsapp_campaign campaign_id={campaign_id} "
                                f"event=MEDIA_UPLOAD_RETRY attempt={attempt + 1}"
                            )
                            time.sleep(2 * (attempt + 1))

                    if not meta_media_id:
                        media_error = getattr(self.meta_service, "last_media_error", None)
                        fail_campaign(
                            "Could not upload the template's header media to Meta"
                            + (f": {media_error}" if media_error else "")
                        )
                        return

                    shared_header_payload = {"id": meta_media_id}

                logger.info(
                    f"whatsapp_campaign campaign_id={campaign_id} event=MEDIA_READY "
                    f"type={template.header_type}"
                )

            # Batch processing
            batch_size = 50
            offset = 0

            while True:
                # Re-fetch campaign to check for cancellation
                db.refresh(campaign)
                if campaign.status == "CANCELLED":
                    logger.info(f"Campaign {campaign_id} was cancelled.")
                    break
                if not _sending_on(db):
                    # The admin's kill switch: stop before the next batch; Resume picks up the rest.
                    campaign.status = "CANCELLED"
                    db.add(WhatsAppCampaignLog(
                        log_id=uuid.uuid4().hex, campaign_id=campaign_id, status="ERROR",
                        error_reason="Stopped: campaign sending was turned off by the admin (Agent quality → Controls). "
                                "Resume it once it is back on."))
                    db.commit()
                    logger.warning(f"whatsapp_campaign campaign_id={campaign_id} event=STOPPED_BY_KILL_SWITCH")
                    break

                # The number guard (services/number_health): Meta's quality
                # rating, the daily limit and any spam block, before every
                # batch. Paused like the kill switch; Resume continues.
                guard = _number_guard(db)
                if not guard["go"]:
                    campaign.status = "CANCELLED"
                    db.add(WhatsAppCampaignLog(
                        log_id=uuid.uuid4().hex, campaign_id=campaign_id, status="ERROR",
                        error_reason="Paused to protect the WhatsApp number: " + guard["reason"]
                                     + " Resume it once the number is clear (Campaigns → Number health)."))
                    db.commit()
                    logger.warning(f"whatsapp_campaign campaign_id={campaign_id} event=PAUSED_BY_NUMBER_GUARD "
                                   f"level={guard['level']}")
                    break
                send_delay = guard.get("delay", 0.05)
                claim = batch_size
                if guard.get("stop_at"):
                    claim = max(1, min(batch_size, guard["stop_at"] - guard["used_24h"]["total"]))

                # Atomic recipient claiming
                # To prevent multiple workers processing the same recipient, update them to PROCESSING
                pending_recipients = db.query(WhatsAppCampaignRecipient)\
                    .filter(WhatsAppCampaignRecipient.campaign_id == campaign_id, WhatsAppCampaignRecipient.status == "PENDING")\
                    .filter(~db.query(WhatsAppDispatchAttempt.dispatch_id).filter(
                        # Never claim someone with a send in flight, already
                        # accepted, or whose last outcome is unknown.
                        WhatsAppDispatchAttempt.recipient_id == WhatsAppCampaignRecipient.recipient_id,
                        WhatsAppDispatchAttempt.state.in_(("PREPARED", "SENDING", "DELIVERY_UNCERTAIN", "ACCEPTED"))).exists())\
                    .with_for_update(skip_locked=True)\
                    .limit(claim)\
                    .all()

                if not pending_recipients:
                    break

                recipient_ids = [r.recipient_id for r in pending_recipients]
                db.query(WhatsAppCampaignRecipient)\
                    .filter(WhatsAppCampaignRecipient.recipient_id.in_(recipient_ids))\
                    .update({"status": "PROCESSING"}, synchronize_session=False)
                db.commit()

                # Refetch to get updated objects in current session state
                recipients = db.query(WhatsAppCampaignRecipient)\
                    .filter(WhatsAppCampaignRecipient.recipient_id.in_(recipient_ids))\
                    .all()

                blocked_by_meta = False
                for rec in recipients:
                  dispatch = None
                  # One recipient must never take the campaign down with it:
                  # anything unexpected here fails that recipient and moves on.
                  try:
                    # A demo campaign reaches its one number and nobody else
                    # (services/demo_account), checked here again, right
                    # before Meta is called, whatever the recipient list holds.
                    if campaign.locked_to_phone and rec.phone != campaign.locked_to_phone:
                        rec.status = "SKIPPED"
                        rec.reason = "Demo campaign: only the demo number may be messaged"
                        campaign.skipped_count += 1
                        campaign.pending_count -= 1
                        db.commit()
                        logger.warning(f"whatsapp_campaign campaign_id={campaign_id} event=DEMO_LOCK_REFUSED "
                                       f"recipient_id={rec.recipient_id}")
                        continue

                    components = []

                    # Header - already uploaded once for this campaign
                    if shared_header_payload:
                        media_type = template.header_type.lower()
                        components.append({
                            "type": "header",
                            "parameters": [
                                {
                                    "type": media_type,
                                    media_type: shared_header_payload
                                }
                            ]
                        })

                    # Body. Parameters are positional, so they are supplied in
                    # the same order the placeholders were registered with Meta.
                    body_placeholders = template_placeholders(template)
                    if body_placeholders:
                        parameters = []
                        for placeholder in body_placeholders:
                            parameters.append({"type": "text",
                                               "text": parameter_value(rec, placeholder, template)})
                        components.append({"type": "body", "parameters": parameters})

                    # Buttons
                    if template.buttons:
                        for idx, btn in enumerate(template.buttons):
                            btn_type = btn.get("type")
                            # Meta wants parameters only where the approved
                            # template left a blank to fill. A static URL and a
                            # phone number are already baked into it, and
                            # supplying values for them is a parameter-count
                            # mismatch, not extra detail.
                            if btn_type == "URL" and "{{" in (btn.get("url") or ""):
                                # Meta appends this to the base URL the
                                # template was approved with, so it is the
                                # suffix alone — sending the whole link would
                                # produce ".../r/https://.../r/<token>".
                                #
                                # A template pointed at PUBLIC_BASE_URL/r/{{1}}
                                # therefore gets each recipient's own token,
                                # which is what makes a tap on a call-to-action
                                # button countable at all: Meta reports nothing
                                # when one is pressed.
                                components.append({
                                    "type": "button",
                                    "sub_type": "url",
                                    "index": str(idx),
                                    "parameters": [
                                        {
                                            "type": "text",
                                            "text": rec.tracking_token or "",
                                        }
                                    ]
                                })
                            elif btn_type == "QUICK_REPLY":
                                components.append({
                                    "type": "button",
                                    "sub_type": "quick_reply",
                                    "index": str(idx),
                                    "parameters": [
                                        {
                                            "type": "payload",
                                            "payload": btn.get("text")
                                        }
                                    ]
                                })

                    # Call Meta API with bounded retries
                    max_retries = int(os.environ.get("WHATSAPP_META_MAX_RETRIES", "3"))
                    initial_backoff = float(os.environ.get("WHATSAPP_META_INITIAL_BACKOFF_SECONDS", "1.0"))

                    attempt = 0
                    success, msg_id, status_code, error_reason, provider_code = False, None, None, None, None
                    duration_ms = 0

                    while attempt <= max_retries:
                        attempt += 1
                        # Reserve the send before Meta is called (PREPARED), take
                        # ownership of it, and only then send (SENDING).
                        prior_number = db.query(func.max(WhatsAppDispatchAttempt.attempt_number)).filter(
                            WhatsAppDispatchAttempt.recipient_id == rec.recipient_id).scalar() or 0
                        dispatch = WhatsAppDispatchAttempt(
                            dispatch_id=uuid.uuid4().hex,
                            idempotency_key=f"{rec.recipient_id}:{prior_number + 1}",
                            campaign_id=campaign_id, recipient_id=rec.recipient_id,
                            account_id=campaign.account_id, attempt_number=prior_number + 1,
                            state="PREPARED")
                        db.add(dispatch)
                        try:
                            db.commit()
                        except Exception:
                            db.rollback()
                            dispatch = None
                            # Another worker reserved this send first: not sent from here.
                            status_code, provider_code = None, "DELIVERY_UNCERTAIN"
                            error_reason = "Dispatch reservation conflict; reconciliation required"
                            break
                        owner_id = uuid.uuid4().hex
                        fencing_token = claim_attempt(db, dispatch.dispatch_id, owner_id)
                        if fencing_token is None or not transition_to_sending(
                                db, dispatch.dispatch_id, owner_id, fencing_token):
                            # Ownership lost before the send: Meta is never called for it.
                            status_code, provider_code = None, "DISPATCH_OWNERSHIP_LOST"
                            error_reason = "Dispatch ownership expired before send; reconciliation required"
                            break
                        record_dispatch_event(db, dispatch.dispatch_id, "ATTEMPTED",
                                              occurred_at=dispatch.sending_at)
                        db.commit()
                        start_time = time.time()

                        success, msg_id, status_code, error_reason, provider_code = self.meta_service.send_template_message(
                            to_phone=rec.phone,
                            template_name=meta_template_name,
                            language_code=language_code,
                            components=components
                        )

                        duration_ms += int((time.time() - start_time) * 1000)

                        if success:
                            dispatch.state = "ACCEPTED"
                            dispatch.provider_message_id = msg_id
                            dispatch.provider_status = str(status_code) if status_code else None
                            dispatch.completed_at = datetime.now(timezone.utc)
                            record_dispatch_event(db, dispatch.dispatch_id, "ACCEPTED",
                                                  occurred_at=dispatch.completed_at,
                                                  provider_message_id=msg_id,
                                                  provider_metadata={"provider_status": str(status_code)})
                            db.commit()
                            break

                        if status_code is None and str(error_reason or "").startswith("Configuration missing"):
                            # Refused before any network call: certainly not sent.
                            dispatch.state = "FAILED"
                            dispatch.provider_code = provider_code = "NOT_CONFIGURED"
                            dispatch.completed_at = datetime.now(timezone.utc)
                            record_dispatch_event(db, dispatch.dispatch_id, "REJECTED",
                                                  occurred_at=dispatch.completed_at,
                                                  provider_metadata={"provider_code": provider_code})
                            db.commit()
                            break

                        # No answer from Meta (timeout, dropped connection) is not
                        # proof it was not sent. Marked uncertain and never resent
                        # automatically: a later Meta status webhook settles it.
                        if status_code is None:
                            provider_code = "DELIVERY_UNCERTAIN"
                            error_reason = "Delivery outcome unknown; reconciliation required before retry"
                            dispatch.state = "DELIVERY_UNCERTAIN"
                            dispatch.provider_code = provider_code
                            dispatch.completed_at = datetime.now(timezone.utc)
                            record_dispatch_event(db, dispatch.dispatch_id, "UNCERTAIN",
                                                  occurred_at=dispatch.completed_at,
                                                  provider_metadata={"provider_code": provider_code})
                            db.commit()
                            break

                        dispatch.state = "FAILED"
                        dispatch.provider_status = str(status_code)
                        dispatch.provider_code = str(provider_code) if provider_code else None
                        dispatch.completed_at = datetime.now(timezone.utc)
                        record_dispatch_event(db, dispatch.dispatch_id, "REJECTED",
                                              occurred_at=dispatch.completed_at,
                                              provider_metadata={"provider_status": str(status_code),
                                                                 "provider_code": provider_code})
                        db.commit()

                        # Retried only when Meta answered with a rate limit or a server error.
                        is_transient = status_code in ["429", "500", "502", "503", "504"]
                        if not is_transient or attempt > max_retries:
                            break

                        backoff = initial_backoff * (2 ** (attempt - 1))
                        logger.warning(
                            f"Campaign {campaign_id} Recipient {rec.recipient_id} "
                            f"Attempt {attempt} failed (Status: {status_code}, Reason: {error_reason}). "
                            f"Retrying in {backoff}s"
                        )
                        time.sleep(backoff)

                    # Update Recipient
                    if success:
                        rec.status = "SENT"
                        rec.provider_message_id = msg_id
                        # Meta's own "sent" webhook will confirm this, but the
                        # send itself is the first evidence and should not wait
                        # on a webhook that may never be configured.
                        rec.sent_at = datetime.now(timezone.utc)
                        campaign.successful_count += 1
                        campaign.pending_count -= 1
                    else:
                        rec.status = "FAILED"
                        rec.reason = error_reason
                        rec.failed_at = datetime.now(timezone.utc)
                        rec.failure_code = str(provider_code) if provider_code is not None else None
                        campaign.failed_count += 1
                        campaign.pending_count -= 1

                    # Create Log
                    log = WhatsAppCampaignLog(
                        log_id=uuid.uuid4().hex,
                        campaign_id=campaign_id,
                        recipient_id=rec.recipient_id,
                        status="SUCCESS" if success else "ERROR",
                        provider_status=status_code,
                        provider_code=provider_code,
                        error_reason=error_reason,
                        duration_ms=duration_ms
                    )
                    db.add(log)
                    # Saved at once, not with the batch: a shop's auto-reply can
                    # arrive within seconds, and the bot must already know the
                    # chat is a campaign's (the user, 2026-10-26).
                    db.commit()

                    # Meta said stop (spam limit, policy block): not one more
                    # message from this batch. The guard pauses the campaign
                    # at the top of the loop.
                    if not success and str(provider_code) in number_health.STOP_CODES:
                        blocked_by_meta = True
                        break

                    # Slower while Meta rates the number Medium (the number guard).
                    time.sleep(send_delay)

                  except Exception as rec_err:
                    # Contain the blast radius to this one recipient. Before
                    # this, a single transient error (e.g. a read timeout)
                    # propagated out and marked the entire campaign FAILED,
                    # leaving the remaining recipients untouched.
                    logger.exception(
                        f"whatsapp_campaign campaign_id={campaign_id} "
                        f"event=RECIPIENT_SEND_FAILED recipient_id={rec.recipient_id}"
                    )
                    rec.status = "FAILED"
                    rec.reason = f"Unexpected error while sending: {rec_err}"
                    rec.failed_at = datetime.now(timezone.utc)
                    if dispatch is not None and dispatch.state == "SENDING":
                        # Meta may already have it: unknown, never resent automatically.
                        dispatch.state = "DELIVERY_UNCERTAIN"
                        dispatch.provider_code = rec.failure_code = "DELIVERY_UNCERTAIN"
                        dispatch.completed_at = rec.failed_at
                    campaign.failed_count += 1
                    campaign.pending_count -= 1
                    db.add(WhatsAppCampaignLog(
                        log_id=uuid.uuid4().hex,
                        campaign_id=campaign_id,
                        recipient_id=rec.recipient_id,
                        status="ERROR",
                        error_reason=str(rec_err),
                    ))

                if blocked_by_meta:
                    # The rest of the batch was never sent: back in the queue for Resume.
                    db.query(WhatsAppCampaignRecipient).filter(
                        WhatsAppCampaignRecipient.campaign_id == campaign_id,
                        WhatsAppCampaignRecipient.status == "PROCESSING",
                    ).update({"status": "PENDING"}, synchronize_session=False)
                db.commit()

            if campaign.status != "CANCELLED":
                if campaign.failed_count > 0 and campaign.successful_count == 0:
                    campaign.status = "FAILED"
                elif campaign.failed_count > 0:
                    campaign.status = "PARTIAL"
                else:
                    campaign.status = "COMPLETED"

            campaign.completed_at = datetime.now(timezone.utc)
            db.commit()

            # The campaign's own report, and a new entry in the record of what
            # has been learned. It cannot fail the campaign: it catches its own
            # errors, and the sends are already committed.
            from src.services.campaign_insights import on_campaign_finished
            on_campaign_finished(campaign_id)

        except Exception as e:
            # `campaign` may never have been bound if the failure happened during
            # the claim/lookup, so it is not touched blindly here -- doing so
            # raised NameError and destroyed the original traceback.
            logger.exception(f"whatsapp_campaign campaign_id={campaign_id} event=CAMPAIGN_FAILED")
            try:
                db.rollback()
                db.query(WhatsAppCampaign).filter(
                    WhatsAppCampaign.campaign_id == campaign_id
                ).update(
                    {"status": "FAILED", "completed_at": datetime.now(timezone.utc)},
                    synchronize_session=False,
                )
                db.add(WhatsAppCampaignLog(
                    log_id=uuid.uuid4().hex,
                    campaign_id=campaign_id,
                    recipient_id=None,
                    status="ERROR",
                    error_reason=f"Campaign aborted with an unexpected error: {e}",
                ))
                db.commit()
            except Exception:
                logger.exception(f"Could not persist failure state for campaign {campaign_id}")
        finally:
            db.close()
