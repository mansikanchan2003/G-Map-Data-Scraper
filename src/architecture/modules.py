"""
AutoGMap's modules (Phase 2 of moving off one monolith, 22 Nov 2026).

The code stays one deployable app (src.roles splits it into containers), but each file
belongs to one module, and a module should reach another only through what that module
offers, never into its insides. This file is the map; src.architecture.boundaries checks
the code against it, and the test suite fails on any new reach across that the baseline
does not already list. Phase 2 is done when the baseline is empty.

Two modules everything may use:
- platform: the app's own plumbing (database, settings, sign-in, audit, switches,
  the work queue, health).
- integrations: adapters to outside services (WhatsApp, AI models, Google, email,
  Eko's APIs, speech-to-text). An adapter knows nothing of the business: it must not
  import a business module.
"""
from typing import Dict, List

# Module -> its files, as paths under src/ without ".py". A directory entry ("utils/")
# takes every file in it.
MODULES: Dict[str, List[str]] = {
    "platform": [
        "config", "database", "roles", "background", "worker", "main", "architecture/",
        "utils/", "schemas/common", "evals/",
        "services/auth_service", "services/audit", "services/agent_controls", "services/agent_telemetry",
        # Outside systems' keys for the partner API, shared by every partner route (30 Dec 2026).
        "services/partner_keys",
        "services/system_health", "services/scheduled_jobs", "services/work_queue", "services/retention",
        # Typed in-process worker contracts the parent agents run their workers through.
        "services/template_workers",
        # The banks a template, campaign and lead can be for (SBI, HDFC, ESAF; 29 Dec 2026):
        # read by the Studio, the bot and the CRM alike.
        "services/bank_partners",
        # The desk DISHA's four daily agents share: their runs, snapshots and verdicts (24 Dec 2026).
        "services/agent_desk",
        # Chat with DISHA: the project index, the chat's answers and its Claude queue (23 Dec 2026),
        # and DISHA's share of the Claude CLI plan, which every Claude user in the app keeps to.
        "services/disha_chat_index", "services/disha_chat", "services/disha_chat_kb", "services/disha_chat_live", "services/claude_budget", "routers/chat", "models/chat",
        # What the team taught her through feedback: lessons learned (2 Jan 2027).
        "services/disha_chat_feedback",
        # Bot rules, the harness (1 Jan 2027): DISHA's platform rules, Eko's standing rules and Eko's own,
        # kept to by the bot, reminders and template agents; and changes made by asking Chat with DISHA
        # (a preview card, Apply, undo), with the files it reads.
        "services/harness", "services/harness_text", "routers/harness", "models/harness",
        "services/chat_changes", "services/chat_harness", "services/setup_files", "services/setup_classify",
        "models/chat_changes",
        "routers/auth", "routers/system", "routers/agents",
        "models/__init__", "models/user", "models/audit", "models/app_setting", "models/agent_runs",
        "models/work_queue",
    ],
    "integrations": [
        "services/meta_whatsapp_service", "services/gemini_client",
        "services/google_sheets", "services/notifier", "services/email_html", "services/email_i18n",
        "services/eko_digilocker", "services/kiosk_kai", "services/kai_notify", "services/transcribe",
        "services/google_drive", "services/eko_acquisition_client", "services/kiosk_form_api",
    ],
    # Finding businesses on Google Maps: places, categories, jobs, the scraper and its autopilot.
    "discovery": [
        "services/discovery_autopilot", "services/discovery_engine", "services/email_enricher",
        "services/job_manager", "services/config_loader", "services/custom_target", "services/deduplicator",
        "services/normalizer", "services/geo_bounds", "services/geo_validator", "services/sbi_branches",
        "services/partners", "services/business_pin", "services/dc_network", "services/district_cleanup",
        "routers/discovery", "routers/jobs", "routers/config", "routers/businesses", "routers/partners",
        "routers/runs", "routers/export",
        "models/location", "models/category", "models/job", "models/business", "models/run_log",
        "models/autopilot", "models/sbi_branch",
        "schemas/business", "schemas/category", "schemas/job", "schemas/location", "schemas/run_log",
    ],
    # Messaging businesses: templates on Meta, campaigns, tracking links, opt-outs.
    "campaigns": [
        "services/whatsapp_service", "services/campaign_buttons", "services/campaign_approval",
        "services/whatsapp_normalizer", "services/click_filter", "services/opt_out", "services/pricing",
        "services/number_usage", "services/number_health", "services/sheet_templates",
        "services/whatsapp_dispatch_ownership", "services/whatsapp_usage",
        "routers/whatsapp", "routers/tracking", "routers/audience",
        # The demo account: one-number campaigns and its dashboard figure (12 Dec 2026).
        "services/demo_account", "routers/demo",
        "models/whatsapp", "models/opt_out", "schemas/whatsapp",
    ],
    # The conversation: the Inbox, the onboarding bot, its knowledge, tickets and reminders.
    "conversation": [
        "services/inbox", "services/lead_source", "services/onboarding_bot", "services/bot_messages", "services/eko_knowledge",
        "services/inbound_tasks", "services/outbound_outbox",
        "services/faq_learning", "services/chat_actions_inbox", "services/chat_documents", "services/chat_summary", "services/tickets",
        "services/nudges", "services/nudge_messages", "services/nudge_templates", "services/auto_replies",
        "services/website_nudge_catalog", "services/website_nudges", "services/website_replies", "routers/website_nudges",
        "models/website_nudge",
        "services/reply_dispositions", "services/reply_language", "services/claude_answers",
        "services/bot_coach", "services/learning_loop", "services/learning_timeline", "services/interest_rules",
        "services/documents_report", "services/dc_meet", "services/dc_visit", "services/pincode_coverage",
        "services/drive_uploads", "services/document_store", "services/aadhaar_mask",
        "routers/inbox", "routers/onboarding",
        # The Inbox for Pranjal's Google Ads dashboard, with its own key (30 Dec 2026).
        "routers/partner_inbox",
        "models/inbox",
    ],
    # After someone applies: applications, dispositions, follow-ups, calls, the lead journey.
    "crm": [
        "services/applications", "services/comment_dispositions", "services/qualified_leads", "services/dispositions", "services/handover",
        "services/followups", "services/contact_channels", "services/lead_journey",
        "services/lead_journey_store", "services/journey_checks", "services/report_store",
        "services/call_plan", "services/call_script", "services/call_programme", "services/ai_calls",
        "services/call_recordings", "services/acquisition_handover", "services/kiosk_form_leads", "services/kiosk_form_labels", "services/partner_leads",
        # DISHA's daily agents on leads (24 Dec 2026): who to call first, and rescues of stuck leads.
        "services/lead_priority", "services/dropoff_rescuer", "routers/agent_desk",
        "routers/applications", "routers/ai_calls", "routers/call_recorder", "routers/partner_leads",
        "models/application", "models/reports",
    ],
    # Writing templates and posters with AI.
    "studio": [
        "services/template_studio", "services/business_agent", "services/creative_brief", "services/partner_copy",
        "services/image_prompts", "services/poster_layouts", "services/poster_renderer",
        "services/real_photos", "services/reference_posters", "services/photo_queue", "services/variety",
        "routers/template_studio",
        "models/studio",
    ],
    # What works and what to do next: campaign insights, the growth plan, business figures.
    "insights": [
        "services/campaign_insights", "services/growth_plan", "services/business_context", "services/chat_actions_goal",
        "services/insights_cache",
        # DISHA's daily agents on what to do next: the Campaign Planner and the Daily Brief (24 Dec 2026).
        "services/campaign_planner", "services/daily_brief",
        # Chat with DISHA's "which template / campaign brought the most leads" (25 Dec 2026).
        "services/disha_chat_rank",
        "routers/insights",
        "models/insights",
    ],
}

# Everyone may use these.
SHARED = ("platform", "integrations")
