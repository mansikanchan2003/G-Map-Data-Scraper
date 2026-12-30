# DISHA partner API: Inbox and Google Ads applications

For Pranjal's Google Ads dashboard (30 Dec 2026). It reads DISHA's WhatsApp Inbox, replies to a chat while
the person's 24-hour window is open, and lists the Kiosk website's applications labelled **Google Ads**
in the same format as DISHA's Applications tab. It can also read and add comments on those applications,
and open the files people sent in a chat (view only, confidential; see "Files in a chat").

All examples use made-up data.

## Base URL and key

```
https://indev.eko.in/autogmap/api/partner/v1
```

Send your key in every call (the signed file links are the only exception):

```
Authorization: Bearer <your key>
```

- DISHA's admin gives you the key. It is stored on the server as `PARTNER_GOOGLEADS_API_KEY`. Keep it secret
  and never put it in a browser page or a public repository.
- The key opens only the routes on this page. The keys for other partner routes do not open these routes.
- DISHA's audit log records every call, refused ones too, under `partner:googleads`.
- Rate limits: 120 reads, 20 replies and 30 comments per minute. Over a limit you get `429` and a
  `Retry-After` header that gives the seconds to wait.

## Errors

| Status | Meaning |
|---|---|
| 400 | The message or comment is empty, or the `Idempotency-Key` holds characters it may not |
| 401 | The key is missing or wrong |
| 404 | No key is set on the server (the API is off), or there is no such conversation or Google Ads application |
| 409 | Reply refused: the 24-hour window is closed, or the number is blocked (see below) |
| 422 | A field is invalid, for example a reply over 4,096 characters or a comment over 2,000 |
| 429 | Too many requests. Wait for the seconds in `Retry-After` |
| 502 | WhatsApp refused the message. DISHA records it as failed |

Errors come back as `{"detail": "..."}`. A refused reply is the only exception: its `detail` is an object
(see the reply section).

---

## 1. Inbox

### List conversations

```
GET /inbox/conversations?source=GoogleAds&window_open=true&page=1&per_page=50
```

| Param | Meaning |
|---|---|
| `source` | Optional. An Inbox source label: `GoogleAds` (also `google_ads` or `Google Ads`), `Facebook`, `Instagram`, `ChatGPT`, `Google`, `Direct`, `DISHA` |
| `window_open` | Optional. `true` lists only chats you can reply to now; `false` lists only the closed ones |
| `page`, `per_page` | Paging. `per_page` is 1 to 200 and defaults to 50 |

Without filters you get the whole Inbox that DISHA's admin sees, newest activity first.

```json
{
  "count": 1, "page": 1, "per_page": 50,
  "data": [{
    "phone": "+919800000001",
    "name": "Test Person",
    "source": {"key": "google_ads", "label": "Google Ads",
               "detail": "Kiosk website form (GoogleAds / cpc / kiosk-search)", "via": "form"},
    "last_message": "Is this franchise still open?",
    "last_direction": "IN",
    "last_message_at": "2026-12-30T09:15:00+00:00",
    "unread": 1,
    "window_open": true,
    "window_closes_at": "2026-12-31T09:15:00+00:00",
    "bot_step_label": "Waiting for PIN code",
    "bot_paused": false,
    "handled_by": null, "handled_since": null,
    "needs_attention": false, "attention_reason": null,
    "disposition": null,
    "documents": 0,
    "from_campaign": false
  }]
}
```

`handled_by` names the person or system answering by hand while the bot waits (`bot_paused: true`).

### One conversation's messages

```
GET /inbox/conversations/919800000001/messages?page=1&per_page=50
```

Write the phone number as digits only. Messages come newest first. Every message in the chat is listed,
as DISHA's Inbox shows it: what the person typed, the bot's and the team's replies, the campaign messages
that reached the number (`kind: "campaign"`), files, reactions and system notices. Nothing is left out.

```json
{
  "phone": "+919800000001",
  "window_open": true,
  "window_closes_at": "2026-12-31T09:15:00+00:00",
  "bot_paused": false, "handled_by": null,
  "count": 3, "page": 1, "per_page": 50,
  "media_note": "Files open for viewing only, through media.view_url, for 30 minutes; ...",
  "data": [
    {"id": "4f1c...", "direction": "IN", "kind": "image", "body": "[Photo] my shop", "status": null,
     "error_reason": null, "sent_by": null, "campaign": null, "created_at": "2026-12-30T09:15:00+00:00",
     "media": {"type": "image", "mime_type": "image/jpeg", "file_name": null, "blocked": null,
               "view_url": "https://<disha>/api/partner/v1/inbox/media/4f1c...?caller=googleads&expires=1767087300&sig=...",
               "view_url_expires_at": "2026-12-30T09:45:00Z"}},
    {"id": "9a2b...", "direction": "IN", "kind": "text", "body": "Is this franchise still open?", "...": "..."},
    {"id": "R0-1", "direction": "OUT", "kind": "campaign", "body": "Namaste! ...", "sent_by": "campaign",
     "campaign": "Kiosk December", "payload": ["Yes, tell me more"], "...": "..."}
  ]
}
```

### Files in a chat

Each photo, document, voice note, video or sticker carries `media.view_url`. Open it in a browser (no
Bearer key needed: the link itself is signed) and the file shows there, the same file DISHA's Inbox opens.

- The link works for **30 minutes** (`view_url_expires_at`). After that it answers 403; fetch the
  messages again for a new link. A new API key also ends every link given before.
- It opens for viewing only (`Content-Disposition: inline`, `Cache-Control: no-store`). Do not save,
  download, forward, copy or store these files, or their links, anywhere: not in your app, its database,
  logs or analytics.
- A file DISHA blocked as unsafe (for example a `.zip` or `.apk`) has `"blocked": "<reason>"` and
  `"view_url": null`; it is never served.
- Every open is recorded in DISHA's audit log with time and file.

> **Confidential.** A file in a chat can be a personal document, such as an Aadhaar card that is not
> masked, a PAN card or a bank passbook. Eko gives you these files on the owner's decision (30 December
> 2026) only so you can see them while you handle the chat. Treat every one as confidential: look, do
> not keep. Show them only to people at Eko who handle these leads.

### Reply

```
POST /inbox/conversations/919800000001/reply
Content-Type: application/json
Idempotency-Key: crm-7781-reply-1        (optional)

{"message": "Yes, it is open. When can we call you?"}
```

**The 24-hour rule.** WhatsApp allows a typed reply only within 24 hours of the person's last message.
DISHA checks the window again when it sends, so a chat listed as open can close before your reply goes.
After the window closes, only an approved WhatsApp template can reach the person, and this API does not send
templates.

The reply goes out exactly as a team member's reply from DISHA's Inbox does:

- it is recorded in the thread, and the owner's Inbox shows it with the sender **"Pranjal (API)"**;
- the chat is taken over from the bot (`bot_paused: true`, `handled_by: "Pranjal (API)"`), so the bot stays
  quiet in that chat until someone in DISHA hands it back;
- a blocked number is never sent to.

The reply is text only, up to 4,096 characters, with no media and no templates.

`201 Created`:

```json
{"id": "b71e...", "direction": "OUT", "kind": "text", "body": "Yes, it is open. When can we call you?",
 "status": "SENT", "sent_by": "Pranjal (API)", "created_at": "2026-12-30T09:20:00+00:00", "replayed": false}
```

**Idempotency-Key** (optional, up to 100 letters, digits and `. _ : -`). If you send the same key again,
you get the first reply back (`200`, `"replayed": true`) and nothing is sent twice. If the reply was refused
or failed, the key is released, so you can retry with it.

`409` when the window is closed:

```json
{"detail": {
  "message": "The 24-hour reply window closed at 29 Dec, 18:02 UTC. Only an approved template can reach this number now.",
  "window_open": false,
  "window_closed_at": "2026-12-29T18:02:00+00:00",
  "template_needed": true
}}
```

A blocked number also gets a `409`, with `"window_open": true` and `"template_needed": false`.

---

## 2. Google Ads applications

These are applications from the Kiosk website (kiosk.eko.in) whose form source is **Google Ads**, the label
DISHA's Applications tab shows (the utm_source `GoogleAds`, `google_ads`, `adwords` or `gads`).

### List

```
GET /googleads/applications?page=1&per_page=50
```

Each row is the Applications tab's own row with the same fields and values, plus `lead_id` (the Kiosk form's
id). The only differences are in the documents:

- DISHA's documents get `status` and a `view_url`. The link opens the file in the browser (view only) and
  stays valid for 30 minutes. Fetch the list again for new links.
- `status` is one of `viewable`, `waiting_for_masking` (an Aadhaar is shown only after it is masked),
  `open_in_disha` (a type a browser cannot show) or `file_missing`.
- `drive_url` and `drive_folder_url` are always `null`.
- The Kiosk form's own documents (in `kiosk.documents`) are listed without links, because the form keeps
  them behind its own admin login.

```json
{
  "generated_at": "2026-12-30T09:30:00Z", "count": 1, "page": 1, "per_page": 50,
  "kiosk_form": {"read": true, "read_at": "2026-12-30T09:25:00+00:00", "error": null},
  "documents_note": "DISHA's documents open for viewing only, through view_url, for 30 minutes; ...",
  "data": [{
    "lead_id": "1234",
    "phone": "+919800000001", "name": "Test Person", "origin": "kiosk",
    "stage": "Kiosk form · Qualifying", "verdict": "Kiosk form: Qualified",
    "pincode": "380001", "state": "Gujarat", "district": "Ahmedabad",
    "documents": [], "comments": [],
    "kiosk": {"id": 1234, "source": "GoogleAds", "source_detail": "GoogleAds / cpc / kiosk-search",
              "stage": "Qualifying", "verdict_label": "Qualified", "bank": "SBI",
              "documents": [{"key": "pan", "label": "PAN card", "filename": "pan.jpg", "mime_type": "image/jpeg", "size": 51234}],
              "notes": [{"author": "form admin", "note": "Called once", "created_at": "2026-12-21T10:00:00Z"}],
              "activity_count": 4},
    "...": "every other field of the Applications tab"
  }]
}
```

`origin` is `"kiosk"` for someone who is only on the form. It is `"disha"` when the same person also applied
through DISHA's WhatsApp bot. Then the row also carries DISHA's qualification, documents and comments.

### One application

```
GET /googleads/applications/1234
```

This returns the same row, with `kiosk` in full, as the Applications tab shows it when you open a lead: every
form field (`fields`) and the activity timeline (`activity`). An Aadhaar number in the form's fields shows only
its last four digits. You get a `404` for a lead that is not a Google Ads application.

### Comments

```
GET /googleads/applications/1234/comments
```

```json
{"lead_id": "1234", "kept_with": "kiosk_lead",
 "form_notes": [{"author": "form admin", "note": "Called once", "created_at": "2026-12-21T10:00:00Z"}],
 "comments": [{"comment_id": "c0ff...", "body": "Called, will visit the branch Monday", "author": "Pranjal (API)",
               "created_at": "2026-12-30T09:40:00+00:00", "suggestion": null, "applied": null,
               "undone": false, "can_undo": false}]}
```

`form_notes` are the Kiosk form's own notes, which are read-only. `comments` are DISHA's.

```
POST /googleads/applications/1234/comments
Content-Type: application/json

{"body": "Called, will visit the branch Monday"}
```

The comment can be up to 2,000 characters. It is saved with the author **"Pranjal (API)"** and shows on that
application in DISHA's Applications tab.

- `kept_with: "disha_application"`: the person also applied through DISHA. The comment follows the tab's own
  rules: the disposition its words point to is set at once (`applied`), as when a team member writes it.
- `kept_with: "kiosk_lead"`: the person is only on the form. The comment is kept and shown on the lead's row.
  `reading` shows which disposition the words point to. Nothing is set, because DISHA has no chat with
  this person to set it on.

`201 Created`:

```json
{"comment_id": "c0ff...", "body": "Called, will visit the branch Monday", "author": "Pranjal (API)",
 "created_at": "2026-12-30T09:40:00+00:00", "suggestion": null, "applied": null, "can_undo": false,
 "reading": null, "kept_with": "kiosk_lead"}
```

A lead that is not a Google Ads application gets a `404`, and nothing is saved.
