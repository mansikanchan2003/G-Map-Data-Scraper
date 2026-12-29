import type { LeadSource } from '../components/SourceChip';
import { getApiBaseUrl } from './index';

// Resolved per call so the backend-URL override in Settings applies at once.
const base = () => `${getApiBaseUrl()}/api/v1/inbox`;

export interface ConversationSummary {
  phone: string;
  name: string | null;
  last_message: string | null;
  last_direction: 'IN' | 'OUT' | null;
  last_message_at: string | null;
  unread: number;
  /** When a typed reply stops being possible; null if they never wrote. */
  window_expires_at: string | null;
  bot_step: string | null;
  bot_step_label: string | null;
  bot_paused: boolean;
  documents: number;
  /** Reached by an DISHA campaign; the bot answers no one else. */
  from_campaign: boolean;
  /** A question waiting for a person; cleared only by "Question resolved". */
  needs_attention: boolean;
  attention_reason: string | null;
  attention_at: string | null;
  /** Agent to Human: who is answering by hand while the bot waits, and since when. */
  handled_by: string | null;
  handled_since: string | null;
  /** The chat's outcome now: the team's last one, or the bot's when it has moved on since. */
  disposition: Disposition | null;
  /** Where the lead came from: the Kiosk website form's source, or DISHA's campaign; null when not a lead. */
  source?: LeadSource | null;
}

export interface Disposition {
  key: string;
  label: string;
  note: string | null;
  by: string | null;
  at: string;
  source: 'team' | 'bot';
  /** The sheet's category it belongs to (interested, busy, rnr...). */
  category?: string | null;
}

/** A sub-category of the "Call Dispositions" sheet, with what it sets in motion. */
export interface DispositionOption {
  key: string;
  label: string;
  group: 'positive' | 'follow_up' | 'negative' | 'other';
  category: string;
  category_label: string;
  category_icon: string;
  /** The sheet's action item and owner, as written there. */
  action: string;
  owner: string;
  /** "time": asks when to call back; "date": asks when to follow up. */
  asks: 'time' | 'date' | null;
  /** What happens after it, in words. */
  plan: string[];
}

export interface DispositionCategory {
  key: string;
  label: string;
  group: DispositionOption['group'];
  icon: string;
  count: number;
  subs: { key: string; label: string; count: number; action: string; owner: string }[];
}

export interface DispositionDashboard {
  total: number;
  by_team: number;
  groups: (DispositionOption & { count: number })[];
  recent_days: number;
  recent_count: number;
  recent_by_disposition: { key: string; label: string; count: number }[];
  recent: { phone: string; name: string | null; key: string; label: string; note: string | null; by: string; at: string }[];
  with_people: { phone: string; name: string | null; by: string; since: string | null }[];
  group_totals?: Record<'positive' | 'follow_up' | 'negative' | 'other', number>;
  /** Outcomes the team recorded each day of the range (IST), oldest first. */
  by_day?: { date: string; count: number }[];
  by_person?: { by: string; count: number }[];
  /** The sheet's eleven categories (and Other), with their sub-categories. */
  categories?: DispositionCategory[];
  /** Leads whose documents are in: handed to Eko Acquisition (Physical visit required). */
  handed_over?: number;
}

/** One contact or task a disposition set in motion. */
export interface FollowUpItem {
  id: string;
  phone: string;
  name: string | null;
  disposition: string;
  disposition_label: string | null;
  purpose: string;
  owner: 'bot' | 'human' | 'dc';
  /** What the sheet asks for (whatsapp_call, whatsapp_nudge, task) and what was used. */
  wants: string;
  channel: string | null;
  due_at: string;
  status: 'scheduled' | 'waiting' | 'sent' | 'replied' | 'no_answer' | 'failed' | 'done' | 'cancelled';
  attempt: number;
  expects_reply: boolean;
  task: string | null;
  language: string | null;
  note: string | null;
  created_by: string;
  sent_at: string | null;
  done_at: string | null;
  done_by: string | null;
}

/** One open action item in the queue: a nudge, a task, the hand-over, or a question for the team. */
export interface QueueItem {
  id: string;
  source: 'followup' | 'ticket' | 'call';
  phone: string;
  name: string | null;
  owner: 'bot' | 'human' | 'dc' | 'eko_acquisition_api';
  owner_type: string;
  owner_label: string;
  text: string;
  result: string | null;
  disposition_label: string | null;
  due_at: string;
  bucket: 'overdue' | 'today' | 'upcoming';
  can_mark_done: boolean;
  /** A call the call plan proposes: when, why, and what to talk about. */
  call_plan?: CallPlan;
}

/** When to call a lead and what to talk about; `call` false says why no call is planned. */
export interface CallPlan {
  phone: string;
  name: string;
  call: boolean;
  /** Why no call is planned (a string), or why this time (a list). */
  why: string | string[];
  call_at?: string;
  /** How long after the bot's last message, e.g. "2 hours"; null for a time they asked for. */
  after_message?: string | null;
  overdue?: boolean;
  language?: string;
  disposition?: string | null;
  goal?: string;
  opening?: string;
  points?: string[];
  known?: string[];
  their_questions?: string[];
  avoid?: string[];
  record?: { if_yes: string; if_no: string; no_answer: string; later: string };
}

export type QueueBucket = 'overdue' | 'today' | 'upcoming';

export interface ActionQueue {
  owners: { key: QueueItem['owner']; label: string; count: number }[];
  /** How a task can end: marking one done needs one of these. */
  outcomes: string[];
  counts: Record<QueueBucket, number>;
  overdue: QueueItem[];
  today: QueueItem[];
  upcoming: QueueItem[];
}

export interface FollowUpBoard {
  channels: { name: string; label: string; on: boolean; note: string }[];
  outcomes: string[];
  counts: Record<'scheduled' | 'waiting' | 'tasks' | 'sent' | 'replied' | 'no_answer' | 'failed' | 'cancelled', number>;
  coming: FollowUpItem[];
  tasks: FollowUpItem[];
  recent: FollowUpItem[];
}

export interface NudgeTemplate {
  purpose: string;
  about: string;
  variants: { variant: string; text: string; meta_name: string; meta_language: string; status: string; category?: string | null }[];
  /** The utility wording of a nudge (v2), meant to be filed by Meta as Utility. */
  utility_v2?: boolean;
}

export interface ThreadMessage {
  id: string;
  direction: 'IN' | 'OUT';
  /** text, button, interactive, image, ... for IN; text, buttons, link or
   *  campaign (a template a campaign sent) for OUT. */
  kind: string;
  body: string | null;
  /** buttons: [{id, title}]; link: {text, url}; campaign: button labels;
   *  button/interactive: what was tapped. */
  payload: any;
  status: string | null;
  error_reason: string | null;
  /** "bot", "campaign", or the email of whoever typed it. */
  sent_by: string | null;
  campaign: string | null;
  created_at: string;
}

export interface OnboardingDocument {
  document_id: string;
  doc_type: string;
  label: string;
  original_name: string | null;
  content_type: string;
  size_bytes: number;
  uploaded_at: string;
  /** Set only for files copied to Google Drive before 11 Dec 2026; those copies were removed there. */
  drive_url: string | null;
  /** Why it is not in Drive yet, if a copy was tried and failed. */
  drive_error: string | null;
}

export interface ConversationDetail extends ConversationSummary {
  category: string | null;
  district: string | null;
  state: string | null;
  bot_data: Record<string, any> | null;
  documents_submitted_at: string | null;
  upload_url: string | null;
  drive_folder_url: string | null;
  messages: ThreadMessage[];
  document_files: OnboardingDocument[];
  /** The open ticket while the conversation needs attention. */
  ticket_id: string | null;
  /** On the do-not-message list: no campaign, reminder or follow-up reaches them. */
  opted_out?: OptOut | null;
  /** Reached by DISHA's campaigns: only their chat files can be filed as documents. */
  campaign_contact?: boolean;
  /** This person's own document rows (SBI or ESAF), for "File as…". */
  document_rows?: DocumentRow[];
}

export interface DocumentRow {
  key: string;
  label: string;
  required: boolean;
  /** Already on file (an upload, DigiLocker, or a filed chat photo). */
  done: boolean;
}

/** What the chat document reader (or a team member) made of a photo or PDF: payload.document. */
export interface ChatDocumentMark {
  key: string | null;
  label?: string | null;
  kept?: boolean;
  by_hand?: boolean;
  by?: string | null;
  error?: string;
}

export interface BotSettings {
  enabled: boolean;
  triggers: string[];
  radius_km: number;
  documents: { key: string; label: string; hint: string | null; required: boolean }[];
  public_base_url_set: boolean;
}

const call = async <T>(path: string, init?: RequestInit): Promise<T> => {
  const res = await fetch(`${base()}${path}`, {
    credentials: 'include',
    headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
    ...init,
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.detail || `Request failed (${res.status})`);
  return json as T;
};

const digits = (phone: string) => phone.replace(/\D/g, '');

export const fetchConversations = (q = '') =>
  call<ConversationSummary[]>(`/conversations${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ''}`);

export const fetchInboxSummary = () => call<{ unread_conversations: number }>('/summary');

export const fetchConversation = (phone: string) =>
  call<ConversationDetail>(`/conversations/${digits(phone)}`);

export interface UncertainInboundTask {
  task_id: number;
  message_id: string;
  phone: string;
  status: 'UNCERTAIN';
  enqueued_at: string;
  started_at: string | null;
  uncertain_at: string | null;
  attempt_count: number;
  lease_expires_at: string | null;
  fencing_token: number;
  error_code: string | null;
  reconciliation_version: number;
  side_effect_context: { correlated: false; warning: string; outbound_messages: number; chat_activities: number; followups: number };
  correlated_effects: {
    effect_id: string; effect_type: string; affected_record_id: string | null; state: string;
    created_at: string; attempt_count: number; fencing_token: number; provider_ack_id: string | null;
    provider_status: string | null; confidence: string; limit: string;
  }[];
  correlated_outbox_intents: {
    intent_id: string; state: string; provider_account_id: string | null;
    created_at: string; sending_at: string | null; completed_at: string | null;
    provider_ack_id: string | null; provider_status: string | null; error_code: string | null;
    attempt_count: number; fencing_token: number; terminal: boolean; uncertain: boolean;
  }[];
  reviews: { version: number; operator_email: string; operator_role: string; action: InboundReviewAction; reason: string; evidence_refs: string[]; reviewed_at: string }[];
}

export const fetchUncertainInboundTasks = (phone: string) =>
  call<UncertainInboundTask[]>(`/conversations/${digits(phone)}/inbound-tasks/uncertain`);

export interface UncertainOutboundIntent {
  intent_id: string; task_id: number; inbound_message_id: string; phone: string; state: 'UNCERTAIN';
  provider_account_id: string | null; created_at: string; sending_at: string | null; completed_at: string | null;
  provider_ack_id: string | null; provider_status: string | null; error_code: string | null;
  attempt_count: number; fencing_token: number; resolution: string;
}

export const fetchUncertainOutboundIntents = (phone: string) =>
  call<UncertainOutboundIntent[]>(`/conversations/${digits(phone)}/outbound-intents/uncertain`);

/** KEEP_UNCERTAIN only records the review; RELEASE skips that message for good and lets the bot answer the next ones. */
export type InboundReviewAction = 'KEEP_UNCERTAIN' | 'RELEASE';

export const reviewUncertainInboundTask = (
  phone: string, taskId: number, expectedVersion: number, reason: string, evidenceRefs: string[],
  action: InboundReviewAction = 'KEEP_UNCERTAIN',
) =>
  call<{ task_id: number; status: 'UNCERTAIN' | 'RELEASED'; reconciliation_version: number; action: InboundReviewAction; phone_unblocked: boolean }>(
    `/conversations/${digits(phone)}/inbound-tasks/${taskId}/review`, {
      method: 'POST', body: JSON.stringify({ expected_version: expectedVersion, action, reason, evidence_refs: evidenceRefs }),
    });

/** Claude's drafted answer (SBI audit AGM-F07): a person sends it, as it is or edited, or discards it. */
export const sendClaudeDraft = (phone: string, text: string) =>
  call<{ sent: boolean; edited: boolean }>(`/conversations/${digits(phone)}/claude-draft/send`, {
    method: 'POST', body: JSON.stringify({ text }),
  });
export const discardClaudeDraft = (phone: string) =>
  call<{ discarded: boolean }>(`/conversations/${digits(phone)}/claude-draft/discard`, { method: 'POST' });

export const sendInboxMessage = (phone: string, message: string, suggested?: string) =>
  call<ThreadMessage>(`/conversations/${digits(phone)}/messages`, {
    method: 'POST', body: JSON.stringify({ message, suggested }),
  });

/** "File as…": file a photo or PDF from the chat under one of the person's document rows. */
export const fileChatDocument = (phone: string, messageId: string, docType: string) =>
  call<{ document: ChatDocumentMark; message: ThreadMessage }>(
    `/conversations/${digits(phone)}/messages/${encodeURIComponent(messageId)}/document`, {
      method: 'POST', body: JSON.stringify({ doc_type: docType }),
    });

export const markConversationRead = (phone: string) =>
  call<{ status: string }>(`/conversations/${digits(phone)}/read`, { method: 'POST' });

/** Mark a campaign conversation as needing attention, or resolve it. */
export const setAttention = (phone: string, needed: boolean, disposition?: string, note?: string, at?: string | null) =>
  call<{ needs_attention: boolean }>(`/conversations/${digits(phone)}/attention`, {
    method: 'POST', body: JSON.stringify({ needed, disposition, note, at: at || undefined }),
  });

/** An answer the bot can give, and the questions the team has taught it for it. */
export interface FaqAnswer { id: string; question: string; source: string; answer: string; taught: string[] }
export const fetchFaqAnswers = () => call<FaqAnswer[]>('/faq');
/** Tie a question the bot did not recognise to the answer that covers it; returns that answer in the person's language. */
export const teachTheBot = (faqId: string, question: string, phone?: string) =>
  call<{ faq_id: string; answer: string }>('/faq/teach', {
    method: 'POST', body: JSON.stringify({ faq_id: faqId, question, phone }),
  });

export const fetchDispositionOptions = () => call<DispositionOption[]>('/dispositions');

/** `at`: the time to call back or the date to follow up on, for dispositions that ask (ISO). */
export const recordDisposition = (phone: string, disposition: string, note?: string, at?: string | null) =>
  call<Disposition>(`/conversations/${digits(phone)}/disposition`, {
    method: 'POST', body: JSON.stringify({ disposition, note, at: at || undefined }),
  });

/** Agent to Human ("person") or Human to Agent ("bot"), with the outcome so far. */
export const handOver = (phone: string, to: 'person' | 'bot', disposition?: string, note?: string, resume = true,
                         at?: string | null) =>
  call<{ bot_paused: boolean; handled_by: string | null; bot_said: string | null; disposition: Disposition }>(
    `/conversations/${digits(phone)}/handover`, {
      method: 'POST', body: JSON.stringify({ to, disposition, note, resume, at: at || undefined }),
    });

/** One step of a lead's journey: what they did (or what happened) and what we did next. */
export interface JourneyStep {
  kind: 'stage' | 'event';
  key: string;
  at: string | null;
  what: string | null;
  action: string | null;
  action_at: string | null;
  by: string;
  tone: 'positive' | 'negative' | 'warning' | 'handover' | 'planned' | 'neutral';
  detail: string | null;
}

/** Something still to be done for a lead. */
export interface OpenItem {
  kind: 'nudge' | 'task' | 'ticket' | 'handover';
  text: string;
  status: string;
  owner: string;
  due: string | null;
  since: string | null;
  note: string | null;
}

/** One action item a disposition called for: what, whose, and whether it is done, planned or missed. */
export interface ActionItem {
  text: string;
  owner: string;
  owner_label: string;
  status: 'done' | 'planned' | 'missed' | 'cancelled';
  when: string | null;
  result: string | null;
  attempt: number;
}

/** A disposition the lead has had, with the sheet's action and owner and its action items. */
export interface DispositionBlock {
  key: string;
  label: string;
  category: string | null;
  group: 'positive' | 'follow_up' | 'negative' | 'other';
  recorded_at: string | null;
  recorded_by: string;
  note: string | null;
  sheet_action: string | null;
  sheet_owner: string | null;
  current: boolean;
  items: ActionItem[];
  /** Read from the bot's steps rather than recorded. */
  derived?: boolean;
}

/** What comes next for a lead. */
export interface NextItem {
  kind: 'action' | 'waiting' | 'disposition' | 'none';
  text: string;
  owner_label: string;
  when: string | null;
  note: string | null;
}

export interface Journey {
  phone: string;
  name: string | null;
  steps: JourneyStep[];
  open: OpenItem[];
  /** Newest first; the first is the disposition now. */
  dispositions: DispositionBlock[];
  whats_next: NextItem[];
  funnel: { key: string; label: string; at: string | null }[];
  furthest: number;
  outcome: 'handed_over' | 'closed' | 'in_progress';
  now: { label: string; key: string; since: string };
  last: { what: string; at: string | null } | null;
  last_activity: string | null;
  /** The bank they are with now (29 Dec 2026). */
  programme?: 'sbi' | 'hdfc' | 'esaf';
  /** Whose journey the funnel follows: the bank of the campaign that reached them. */
  journey?: 'sbi' | 'hdfc' | 'esaf';
}
/** A lead in the Lead Journey list: where they are now, the last thing on each side, in plain words. */
export type JourneyRow = Omit<Journey, 'steps' | 'dispositions' | 'whats_next'> & {
  actions: { done: number; planned: number; missed: number };
  where: string;
  started_at: string | null;
  place: string | null;
  pincode: string | null;
  our_last: { text: string; at: string | null } | null;
  next: { text: string; at: string | null } | null;
  steps_done: number;
  steps_total: number;
};

/** Leads whose recorded steps do not add up (the Dashboard's flag). */
export interface MissingSteps {
  total: number;
  leads: number;
  /** disposition: missing dispositions; action: missing or overdue action items; record: records that do not add up. */
  groups: { group: 'disposition' | 'action' | 'record'; label: string; count: number }[];
  by_check: { check: string; label: string; severity: 'high' | 'medium' | 'low'; group: string; count: number }[];
  flags: { check: string; label: string; severity: 'high' | 'medium' | 'low'; group: string; phone: string;
           name: string | null; at: string | null; detail: string }[];
}
export const fetchMissingSteps = () => call<MissingSteps>('/journeys/missing-steps');
/** Leads with no disposition where one is due, and dispositions with a missing or overdue action item. */
export const fetchMissingActions = () => call<MissingSteps>('/journeys/missing-actions');

/** A call made by the AI calling agent (Voxomos): its chat turn by turn, and the outcome DISHA marked. */
export interface AICallTurn { speaker: 'agent' | 'candidate'; text: string; at: string | null }
export interface AICall {
  call_id: string; phone: string; provider: string; status: string;
  started_at: string | null; duration_seconds: number | null; language: string | null; recording_url: string | null;
  turns: AICallTurn[]; provider_outcome: string | null;
  outcome: string | null; outcome_label: string | null; outcome_group: string | null;
  outcome_reason: string | null; summary: string | null;
}
export const fetchAICalls = (phone: string) => call<AICall[]>(`/conversations/${digits(phone)}/calls`);

export const fetchCallPlan = (phone: string) => call<CallPlan>(`/conversations/${digits(phone)}/call-plan`);
export const fetchJourney = (phone: string) => call<Journey>(`/conversations/${digits(phone)}/journey`);
export const fetchJourneys = () => call<JourneyRow[]>('/dispositions/journeys');

export const fetchFollowUpBoard = (days = 7) => call<FollowUpBoard>(`/dispositions/followups?days=${days}`);
export const completeFollowUpTask = (id: string, outcome: string, note?: string) =>
  call<FollowUpItem>(`/followups/${id}/done`, { method: 'POST', body: JSON.stringify({ outcome, note }) });
export const fetchActionQueue = (owner?: string) =>
  call<ActionQueue>(`/followups/queue${owner ? `?owner=${encodeURIComponent(owner)}` : ''}`);
export const fetchChatFollowUps = (phone: string) => call<FollowUpItem[]>(`/conversations/${digits(phone)}/followups`);
export const fetchNudgeTemplates = () => call<NudgeTemplate[]>('/dispositions/nudge-templates');
export const submitAllNudgeTemplates = () =>
  call<Record<string, { variant: string; status: string; error?: string }[]>>('/dispositions/nudge-templates/submit-all', { method: 'POST' });
export const submitNudgeTemplates = (purpose: string) =>
  call<{ variant: string; status: string; error?: string }[]>(`/dispositions/nudge-templates/${purpose}/submit`, { method: 'POST' });

/** One candidate behind a count on the Dispositions tab, with what the team needs to act. */
export interface DispositionLead {
  phone: string; name: string | null; disposition: string; disposition_key: string; since: string | null; by: string;
  business_name: string | null; category: string | null; pincode: string | null; district: string | null; state: string | null;
  branch: { branch_code: string; branch_name: string; ao: string | null; pincode: string; distance_km: number } | null;
  campaign: string | null; language: string | null; stage: string | null; documents_submitted: boolean;
  next: { text: string; when: string | null; owner: string } | null;
}
export interface DispositionLeads {
  key: string; label: string; group: string; category: string; action: string | null; count: number; leads: DispositionLead[];
}
export const fetchDispositionLeads = (key: string) => call<DispositionLeads>(`/dispositions/${encodeURIComponent(key)}/leads`);
export const fetchDispositionDashboard = (days = 7) => call<DispositionDashboard>(`/dispositions/dashboard?days=${days}`);

/** Send a photo, video, audio clip or document; anything else goes as a document. */
export const sendInboxMedia = async (phone: string, file: File, caption: string): Promise<ThreadMessage> => {
  const form = new FormData();
  form.append('file', file);
  if (caption.trim()) form.append('caption', caption.trim());
  const res = await fetch(`${base()}/conversations/${digits(phone)}/media`, {
    method: 'POST', credentials: 'include', body: form,
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.detail || `Could not send the file (${res.status})`);
  return json as ThreadMessage;
};

export const setBotPaused = (phone: string, paused: boolean) =>
  call<{ bot_paused: boolean }>(`/conversations/${digits(phone)}/bot`, {
    method: 'POST', body: JSON.stringify({ paused }),
  });

export const fetchBotSettings = () => call<BotSettings>('/bot-settings');

export const saveBotSettings = (enabled: boolean, triggers: string[]) =>
  call<BotSettings>('/bot-settings', { method: 'PUT', body: JSON.stringify({ enabled, triggers }) });


/** A photo, video, voice note or document someone sent. */
export const mediaUrl = (messageId: string, download = false) =>
  `${base()}/media/${messageId}${download ? '?download=true' : ''}`;

export const documentUrl = (id: string, download = false) =>
  `${base()}/documents/${id}${download ? '?download=true' : ''}`;

/** A conversation at a glance: who, how far, what they asked, and what to send next. */
export interface ChatSummary {
  generated_at: string;
  person: {
    name: string | null; phone: string; pincode: string | null; tehsil: string | null; district: string | null;
    state: string | null; category: string | null; business_name: string | null; campaign: string | null; language: string | null;
  };
  headline: string;
  /** One or two plain sentences: where this person stands. */
  in_short: string;
  /** Claude CLI's read of their interest after our nudges went unanswered (19 Nov 2026). */
  interest?: { level: 'high' | 'medium' | 'low' | 'not_interested'; reason?: string | null; at?: string | null } | null;
  /** The conversation from the start, one plain line per thing that happened. */
  timeline: { when: string; kind: 'event' | 'said' | 'answered' | 'waiting' | 'team'; text: string }[];
  /** True when they wrote to us on their own, not from a campaign or the bot's flow. */
  direct?: boolean;
  timeline_earlier: number;
  waiting_questions: { text: string; at: string; voice: boolean }[];
  story: string[];
  questions: { text: string; at: string; voice: boolean; answers: { question: string; answer: string }[]; answered_by_bot: boolean }[];
  unanswered_questions: number;
  other_messages: { text: string; at: string; voice: boolean }[];
  attention: { reason: string | null; at: string } | null;
  next: { action: string; reply: string | null; reply_language: string; window_open: boolean };
}

export const fetchChatSummary = (phone: string) =>
  call<ChatSummary>(`/conversations/${digits(phone)}/summary`);

/** Conversations waiting for a person, newest first; shown on every page until resolved. */
export interface AttentionAlert { phone: string; name: string | null; reason: string | null; at: string | null; ticket_id: string | null }
export const fetchAttentionAlerts = () => call<AttentionAlert[]>('/attention-alerts');
/** Fired when someone marks or resolves a conversation, so the alerts refresh at once. */
export const ATTENTION_CHANGED = 'autogmap:attention-changed';

/** A conversation left for a person, as a ticket: raised on "Attention needed", solved on "Question resolved". */
export interface Ticket {
  ticket_id: string;
  phone: string;
  /** The person who asked. */
  raised_by: string | null;
  question: string | null;
  /** A later question while the ticket was open, if any. */
  latest_question: string | null;
  questions_count: number;
  /** "bot", or the team member who marked it. */
  raised_via: string;
  status: 'Resolved' | 'Not resolved';
  raised_at: string | null;
  resolved_at: string | null;
  resolved_by: string | null;
  /** The bot answered it itself, from Eko's FAQ and kiosk.eko.in; bot_answer is what it sent. */
  resolved_by_bot?: boolean;
  /** Solved by Claude CLI (19 Nov 2026): it answered, or the bot reused its earlier answer. */
  resolved_by_claude?: boolean;
  bot_answer?: string | null;
}
export const fetchTickets = (status?: 'open' | 'resolved') => call<Ticket[]>(`/tickets${status ? `?status=${status}` : ''}`);
export const fetchRecentlyResolved = () => call<Ticket[]>('/tickets/recently-resolved');

// --- The do-not-message list ---------------------------------------------------

export interface OptOut {
  source: 'blocked' | 'said_stop' | 'disposition' | 'meta' | 'team';
  label: string;
  reason: string | null;
  by: string;
  at: string | null;
}

export const putOnOptOut = (phone: string, reason?: string) =>
  call<OptOut>(`/conversations/${digits(phone)}/opt-out`, { method: 'POST', body: JSON.stringify({ reason }) });
/** Block the number: nothing goes to it from us until it is unblocked (takeOffOptOut). */
export const blockNumber = (phone: string, reason?: string) =>
  call<OptOut>(`/conversations/${digits(phone)}/block`, { method: 'POST', body: JSON.stringify({ reason }) });
export const takeOffOptOut = (phone: string) =>
  call<{ opted_out: null }>(`/conversations/${digits(phone)}/opt-out`, { method: 'DELETE' });

/** Erase this person's documents and chat at their request (admin only); they stay on the do-not-message list. */
export const erasePerson = (phone: string, reason: string) =>
  call<{ files: number; messages: number; drive_errors: string[] }>(
    `/conversations/${digits(phone)}/erase`, { method: 'POST', body: JSON.stringify({ reason }) });

/** A phone call's recording from the team's call-recorder app (11 Nov 2026). */
export interface CallRecording {
  recording_id: string; phone: string; direction: 'in' | 'out' | null;
  started_at: string | null; duration_seconds: number | null;
  content_type: string | null; size_bytes: number | null; device: string | null;
  source: string; received_at: string | null;
  /** What was said, written out on our server (18 Nov 2026), and what the call changed. */
  transcript?: string | null; transcript_error?: string | null; outcome_note?: string | null;
}
export interface RecordingsSummary { recordings: number; tests?: number; people: number; seconds: number; pull: boolean; last_received_at: string | null }

const recBase = () => `${getApiBaseUrl()}/api/v1/call-recordings`;
export const fetchRecordings = (phone: string) => call<CallRecording[]>(`/conversations/${digits(phone)}/recordings`);
export const recordingAudioUrl = (id: string) => `${recBase()}/${id}/audio`;
export const recordingsExportUrl = () => `${recBase()}/export`;
/** The call-recorder app's list as Excel (Phone | Name | Description | Active), for its admin panel. */
export const recorderNumbersExcelUrl = () => `${recBase()}/numbers.xlsx`;
/** Calls with the team's own test phones (number shows its last 4 digits only). */
export type TestRecording = CallRecording & { phone_ends: string };
export const fetchTestRecordings = async (): Promise<TestRecording[]> => {
  const res = await fetch(`${recBase()}/tests`, { credentials: 'include' });
  const json = await res.json().catch(() => []);
  if (!res.ok) throw new Error((json as any).detail || `Request failed (${res.status})`);
  return json as TestRecording[];
};

export const fetchRecordingsSummary = async (): Promise<RecordingsSummary> => {
  const res = await fetch(`${recBase()}/summary`, { credentials: 'include' });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(json.detail || `Request failed (${res.status})`);
  return json as RecordingsSummary;
};
