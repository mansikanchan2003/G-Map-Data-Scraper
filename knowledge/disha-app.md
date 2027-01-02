---
pack: disha-app
system: disha
title: DISHA, how to do each thing (for Chat with DISHA)
owner: DISHA team (Mansi)
as_of: 2026-12-30
status: ready
---

# DISHA, how to do each thing

Chat with DISHA answers the team's everyday "can I", "how do I" and "where do I" questions from this file, before and
beside the project index. It is written from the screens (frontend/src/views, frontend/src/components). When a screen
changes, this file changes in the same commit, then `python -m src.services.disha_chat_index --write-static`.

## Change DISHA's name, logo or colours
<!-- keys: rename, name, app name, change name, naam, naam badal, badal, badalna, change, नाम, बदल, चेंज, logo, colour, color, theme, brand, branding, white label, look -->
DISHA's name and look are the same for the whole team and are not changed from the app: there is no setting for them.
If you would like a change, the DISHA team (the admin) can take it up. What each person can change is the light or dark
theme, from the switch in the app's header.
Screen: header.

## Upload a sheet
<!-- keys: upload, sheet, excel, csv, xlsx, import, branches, sbi branches, spreadsheet, file, upload karna, अपलोड, शीट -->
Each sheet has its own screen. **People to message**: WhatsApp Campaign → choose the upload option and drop a CSV or
Excel file of numbers. **Your own message wording**: Template Studio → "From a messages sheet" turns a sheet of
written-out messages into one template. **SBI branches**: Configuration → "Add branches from a sheet" takes the bank's Excel or CSV
sheet.
Screen: WhatsApp Campaign.

## See campaign results
<!-- keys: campaign results, results, result, report, performance, delivered, read, replied, clicked, how did, natije, nateeja, रिजल्ट, नतीजे, परिणाम, insights, history -->
**Campaign History** lists every campaign sent with how many were delivered, read, replied and clicked; open one for
each person's status and Meta's reason when a message failed. **Campaign Insights** shows how each campaign did through
the funnel, which templates and places bring the most leads, and the growth plan. The Dashboard has today's numbers.
Screen: Campaign History.

## Send a WhatsApp campaign
<!-- keys: send campaign, campaign, bhejo, bhejna, launch, broadcast, bulk, message many, भेजना, कैंपेन -->
Open **WhatsApp Campaign**: pick the template and the audience (businesses DISHA found, or a sheet you upload), preview,
then Launch. Large campaigns wait for a second person's approval. Replies come back to the Inbox.
Screen: WhatsApp Campaign.

## Make a new WhatsApp template
<!-- keys: template, new template, create template, poster, draft, meta approval, submit template, टेम्पलेट, banao -->
In **Template Studio**, the agents draft the text and the poster; you review and approve before anything goes to Meta.
**Templates** then shows each template's Meta approval status.
Screen: Template Studio.

## Add a person to the team
<!-- keys: add user, add member, team, invite, colleague, access, join, new user, role, permission, टीम, जोड़, jodo, jodna -->
A new person clicks **Request access** on the sign-in page. The admin approves or revokes it on **Access Requests** and
chooses the role: member (view only), operator or manager (do the work).
Screen: Access Requests.

## Change what the bot says
<!-- keys: bot, bot message, faq, teach the bot, questions, reply, answer, बॉट, sikhao -->
Open a chat in the **Inbox** and use **Teach the bot** to add an FAQ answer from a real question. The bot's flow and
rules themselves are changed by the DISHA team. Agent Quality shows each agent's switch and what it learned.
Screen: Inbox.

## Forgot password or cannot sign in
<!-- keys: password, forgot password, reset password, change password, password change, new password, badlu, badle, badalna, password kaise badle, sign in, login, log in, cannot login, पासवर्ड, bhool gaya -->
To change it while signed in, open your account menu in the header and click **Change password**: your current
password, then the new one twice. It signs you out everywhere, so sign in again with the new password.
Forgot it? On the sign-in page, click **Forgot password** and type your email; a reset link arrives in your inbox. A
new account waits until the admin approves it on Access Requests.
Screen: sign-in page.
