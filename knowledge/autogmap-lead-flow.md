---
pack: autogmap-lead-flow
system: autogmap
title: Where AUTOGMAP's (DISHA's) leads go - qualified and documented in DISHA, then handed to Eko Acquisition; the Kiosk Application Form is a separate path
owner: Acquisition team (Mansi)
as_of: 2026-12-18
status: ready
---

# Where AUTOGMAP's (DISHA's) leads go

Written for Kiosk KAI by AUTOGMAP's owner. AUTOGMAP is called DISHA in the app. When the code changes,
this file changes in the same commit. `tests/test_kai_knowledge.py` fails if a file or symbol it cites
is gone. Each deploy tells Kiosk KAI what changed (`scripts/notify_kai.py`, the last step of
`scripts/deploy.sh`).

## The rule

**A qualified lead stays in DISHA.** It does not move to the Kiosk Application Form.

1. DISHA messages a shop on WhatsApp.
2. Its bot qualifies the person (PIN, education, investment).
3. The bot collects their documents into DISHA's own database.
4. Only after the documents are uploaded is the lead handed over to **Eko Acquisition**. Acquisition sees
   it as view-only data. The documents stay in DISHA, and the Acquisition team opens them in DISHA.
   Documents are never sent to Acquisition, and no link to them is sent either
   (src/services/acquisition_handover.py:1).

## The stages, in order (`lead_journeys.<stage>_at`)

campaign, interested, language, pin, education, investment, docs_ready, uploaded, handed_over
(src/services/lead_journey.py:80, LEAD_JOURNEY.md).

- **pin, education, investment**: the bot's questions (src/services/onboarding_bot.py:1196 `_on_pin`).
- **Qualified / Strongly qualified**: kept in `qualified_leads` (src/models/application.py:46
  `QualifiedLead`). Qualified means the PIN is in our area and nothing rules the person out. Strongly
  qualified also needs 12th pass or more and the ability to invest. A branch is matched only if one is
  within 50 km.
- **docs_ready**: the bot sends DISHA's own upload link (src/services/onboarding_bot.py:1167
  `_send_upload_link`).
- **uploaded**: `whatsapp_conversations.documents_submitted_at` is set (src/services/onboarding_bot.py:1942
  `documents_submitted`). Since 11 Dec 2026 the files are kept encrypted in DISHA's `document_files`
  table (src/models/inbox.py:285 `DocumentFile`), never in Google Drive.
- **handed_over**: a `follow_ups` row with `wants = 'eko_acquisition_api'` (src/services/followups.py:274
  `hand_over`). It is sent by `acquisition_handover.send` (src/services/acquisition_handover.py:64), one
  JSON per lead: place, qualification, nearest SBI branch, the document types (not the files) and the
  journey.

## The Kiosk Application Form is a different path

- The campaign templates carry a tracked link, and a link whose token is unknown or has expired falls
  back to `https://kiosk.eko.in/signup?utm_source=DISHA` (src/routers/tracking.py:29 `FALLBACK_URL`).
- A person who taps it and applies there **directly** becomes a form applicant (system `ekokiosk`,
  source AutoGMap/DISHA).
- That applicant is **not** one of DISHA's qualified leads, and DISHA does not push leads into the form.

## How to read it in Kiosk KAI

- In `autogmap.acquisition_funnel`, the `across` section puts DISHA's qualified leads and the form's
  applicants side by side by state and district. That is a comparison of two separate groups. It is not a
  flow from one to the other.
- DISHA's hand-over count is `journeys.reached_handed_over`, not the form's AutoGMap row.
- Count DISHA's applications from DISHA's own figures together with the form rows whose source is
  AutoGMap or DISHA. Never use the form alone.
