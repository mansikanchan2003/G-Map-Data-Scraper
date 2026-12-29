import { getApiBaseUrl } from './index';

// Resolved per call so the backend-URL override in Settings applies at once.
const base = () => `${getApiBaseUrl()}/api/v1/applications`;

export interface ApplicationDocument {
  document_id: string;
  type: string;
  label: string;
  name: string | null;
  content_type: string;
  size_bytes: number;
  /** False when its only copy was in Google Drive (before 11 Dec 2026) and was removed there. */
  available: boolean;
  drive_url: string | null;
  uploaded_at: string | null;
  /** An Aadhaar whose number is not blacked out yet (12 Dec 2026), and when it was. */
  needs_mask?: boolean;
  masked_at?: string | null;
  /** Masked by DISHA itself (aadhaar_mask), not yet checked by a person. */
  masked_by_auto?: boolean;
}

/** A box over the number, as fractions of the picture (0 to 1). */
export interface MaskBox { x: number; y: number; w: number; h: number }

/** The disposition a comment points to (3 Dec 2026): shown for a person to apply, never set by itself. */
export interface CommentSuggestion {
  key: string; label: string; at: string | null; phrase: string | null;
  /** Other dispositions the note also reads as (the last one it mentions wins), for a click. */
  also?: CommentSuggestion[];
}

export interface ApplicationComment {
  comment_id: string;
  body: string;
  author: string;
  created_at: string | null;
  suggestion?: CommentSuggestion | null;
  /** Set when saving: the disposition the comment's words pointed to, now recorded. */
  applied?: CommentSuggestion | null;
  /** Undone: the disposition the note set was put back (12 Dec 2026). */
  undone?: boolean;
  /** The note's disposition is still the lead's, so Undo can put back the one before. */
  can_undo?: boolean;
}

export interface NoteChip { label: string; text: string; key: string }
export interface NoteCorrection {
  comment_id: string; body: string; author: string; at: string | null;
  read_as: string; read_as_key: string; phrase: string | null;
  corrected_to: string | null; corrected_label: string | null; undone: boolean;
}
export interface NoteRules {
  days: number; notes: number; applied: number; corrected: number;
  corrections: NoteCorrection[];
  unread: { comment_id: string; body: string; author: string; at: string | null }[];
  learned: { phrase: string; key: string; label: string; by: string; at: string }[];
  chips: NoteChip[];
  dispositions: { key: string; label: string }[];
}
export interface CallToday {
  as_of: string;
  counts: { high: number; medium: number; low: number };
  calls: {
    phone: string; name: string; call_at: string; overdue: boolean; disposition: string; goal: string;
    language: string; points: number; chance: 'high' | 'medium' | 'low'; reasons: string[];
  }[];
}

/** One lead from the Kiosk Application Form, labelled as the form's admin dashboard labels it (11 Dec 2026). */
export interface KioskLead {
  id: number | null;
  name: string | null;
  mobile: string | null;
  /** Qualifying, Not pursuing, Ready to submit, Needs documents or Submitted. */
  stage: string | null;
  verdict: string;
  /** Strongly qualified, Qualified, Not qualified, Not relevant or Not yet. */
  verdict_label: string;
  knocked_out_on: string | null;
  flagged: string[];
  pincode_matched: boolean;
  /** Facebook, the utm_source (e.g. AutoGMap) or Direct. */
  source: string;
  source_detail: string | null;
  /** SBI unless the form says otherwise. */
  bank: string;
  pan_verified: boolean;
  aadhaar_verified: boolean;
  document_count: number;
  visit_count: number;
  submitted_at: string | null;
  started_at: string | null;
  changed_at: string | null;
  pincode: string | null;
  district: string | null;
  state: string | null;
  /** Every column the form sends, with the dashboard's name for it. Only on fetchKioskLead (22 Dec 2026). */
  fields?: { key: string; label: string; value: string }[];
  answers: { id: string; question: string; answer: string }[];
  documents: { key: string; label: string; filename: string; mime_type: string; size: number; uploaded_at: string }[];
  notes: { author: string; note: string; created_at: string }[];
  /** Only on fetchKioskLead; the list carries activity_count. */
  activity?: { event: string; label: string; detail: string | null; actor: string | null; created_at: string }[];
  activity_count?: number;
}

export interface KioskStats {
  configured: boolean;
  error: string | null;
  read_at: string | null;
  total: number;
  /** Form leads that are also one of DISHA's applications (same mobile). */
  matched: number;
  /** Form leads with no DISHA application: rows of their own. */
  only: number;
  by_stage: Record<string, number>;
  by_source: Record<string, number>;
}

export interface Application {
  /** "disha": a WhatsApp application; "kiosk": only on the Kiosk form. */
  origin?: 'disha' | 'kiosk';
  /** The same person's Kiosk form application, when they filled it. */
  kiosk?: KioskLead | null;
  phone: string;
  name: string | null;
  /** The PIN the person gave in the chat. */
  pincode: string | null;
  /** Taken from their messages because the bot could not place it on the map. */
  pincode_unchecked: boolean;
  /** The applicant's own area, from their PIN (our location list or India Post). */
  state: string | null;
  district: string | null;
  tehsil: string | null;
  /** The nearest of our target PINs, from the bot's check. */
  place: string | null;
  distance_km: number | null;
  /** The SBI branch nearest their PIN: its code, name, AO and how far away. */
  sbi_branch: { branch_code: string; branch_name: string; ao: string | null;
                pincode: string; distance_km: number } | null;
  /** "CSPs near DCs" (17 Nov 2026): reached as one, or their PIN is near an SBI-allocated CSP centre in a DC's district. */
  near_dc?: boolean;
  /** "sbi" (For SBI) unless they chose ESAF ("esaf": Interested in ESAF), 19 Nov 2026. */
  programme?: 'sbi' | 'hdfc' | 'esaf';
  /** Claude CLI's read of their interest after our nudges went unanswered (19 Nov 2026). */
  interest?: { level: 'high' | 'medium' | 'low' | 'not_interested'; reason?: string | null; at?: string | null } | null;
  disposition?: string | null;
  csp_centre?: { name: string; code: string | null; distance_km: number } | null;
  /** The persona: the business's Google Maps category, from the campaign that reached them. */
  category: string | null;
  qualification: string | null;
  franchise_background: boolean | null;
  can_invest: boolean | null;
  language: string | null;
  stage: string;
  bot_step: string | null;
  pin_qualified: boolean;
  strongly_qualified: boolean;
  not_qualified: boolean;
  not_qualified_reasons: string[];
  verdict: 'Strongly qualified' | 'Not qualified' | 'PIN qualified' | 'In progress'
    | 'Strongly qualified · ESAF' | 'PIN qualified · ESAF' | string;
  /** Cannot invest for SBI but said yes to ESAF's banking agent (12 Nov 2026). */
  esaf?: boolean;
  documents: ApplicationDocument[];
  documents_count: number;
  documents_total: number;
  required_documents_done: boolean;
  drive_folder_url: string | null;
  submitted: boolean;
  submitted_at: string | null;
  started_at: string | null;
  /** When the lead came in: their first message or button tap to us. */
  lead_at: string | null;
  last_message_at: string | null;
  source: { campaign: string; business_name: string | null; category: string | null;
            district: string | null; state: string | null } | null;
  comments: ApplicationComment[];
  removed: boolean;
  removed_by: string | null;
}

export interface ApplicationStats {
  total: number;
  pin_qualified: number;
  strongly_qualified: number;
  not_qualified: number;
  submitted: number;
  /** Leads interested in ESAF (19 Nov 2026). */
  esaf?: number;
  removed: number;
  /** The Kiosk form's own counts; the totals above are DISHA's WhatsApp applications only. */
  kiosk?: KioskStats | null;
}

/** One lead on one page, for the person calling them (the Summary button). */
export interface LeadBrief {
  phone: string; name: string | null; programme: 'sbi' | 'hdfc' | 'esaf';
  headline: string | null; in_short: string | null; story: string[];
  facts: { label: string; value: string }[];
  their_questions: string[]; missing_documents: string[];
  script: { title: string; icon: string; lines: string[] }[];
  avoid: string[];
  comments: { comment_id: string; body: string; author: string; created_at: string }[];
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${base()}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try { detail = (await res.json()).detail || detail; } catch { /* not JSON */ }
    throw new Error(detail);
  }
  return res.json();
}

const digits = (phone: string) => phone.replace(/\D/g, '');

export const fetchLeadBrief = (phone: string) => call<LeadBrief>(`/${digits(phone)}/brief`);

export const fetchApplications = (removed = false) =>
  call<{ stats: ApplicationStats; items: Application[] }>(removed ? '?removed=true' : '');

export const addApplicationComment = (phone: string, body: string) =>
  call<ApplicationComment>(`/${digits(phone)}/comments`, { method: 'POST', body: JSON.stringify({ body }) });

export const applyCommentSuggestion = (phone: string, commentId: string, s: CommentSuggestion) =>
  call<unknown>(`/${digits(phone)}/comments/apply`, {
    method: 'POST', body: JSON.stringify({ comment_id: commentId, disposition: s.key, at: s.at }),
  });

export const undoCommentDisposition = (commentId: string) =>
  call<unknown>(`/comments/${commentId}/undo`, { method: 'POST' });
export const fetchNoteChips = () => call<NoteChip[]>('/note-chips');
export const fetchNoteRules = () => call<NoteRules>('/note-rules');
export const teachNoteRule = (phrase: string, disposition: string) =>
  call<NoteRules>('/note-rules', { method: 'POST', body: JSON.stringify({ phrase, disposition }) });
export const forgetNoteRule = (phrase: string) =>
  call<NoteRules>('/note-rules/forget', { method: 'POST', body: JSON.stringify({ phrase }) });
export const fetchCallToday = () => call<CallToday>('/call-today');

/** One Kiosk form lead in full (its fields and activity), when it is opened (22 Dec 2026). */
export const fetchKioskLead = (id: string | number) => call<KioskLead>(`/kiosk/${encodeURIComponent(String(id))}`);

export const deleteApplicationComment = (commentId: string) =>
  call<{ status: string }>(`/comments/${commentId}`, { method: 'DELETE' });

export const removeApplication = (phone: string) =>
  call<{ status: string }>(`/${digits(phone)}`, { method: 'DELETE' });

export const restoreApplication = (phone: string) =>
  call<{ status: string }>(`/${digits(phone)}/restore`, { method: 'POST' });

/** Opens an uploaded document, kept on DISHA's own server. */
export const documentUrl = (documentId: string) => `${getApiBaseUrl()}/api/v1/inbox/documents/${documentId}`;

/** Black out the boxes on the document's picture; only the masked one is kept (admin and managers). */
export const maskDocument = async (documentId: string, boxes: MaskBox[]) => {
  const res = await fetch(`${documentUrl(documentId)}/mask`, {
    method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ boxes }),
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try { detail = (await res.json()).detail || detail; } catch { /* not JSON */ }
    throw new Error(detail);
  }
  return res.json() as Promise<{ document_id: string; masked_at: string; size_bytes: number }>;
};

/** Someone who reached Qualified or Strongly qualified, kept for good. */
export interface QualifiedLead {
  phone: string;
  name: string | null;
  /** The highest level reached. */
  level: 'Qualified' | 'Strongly qualified' | 'Not qualified for SBI branch code';
  /** Why, in plain lines (and for Qualified, what is not answered yet). */
  why: string[];
  /** Where they stand today: their level, or what ruled them out since. */
  now: string;
  still_qualified: boolean;
  stage: string;
  submitted: boolean;
  submitted_at: string | null;
  lead_at: string | null;
  qualified_at: string | null;
  strongly_qualified_at: string | null;
  last_message_at: string | null;
  pincode: string | null;
  state: string | null;
  district: string | null;
  tehsil: string | null;
  /** The nearest SBI branch from our branch list. */
  branch: { code: string; name: string | null; ao: string | null; region: string | null; circle: string | null; distance_km: number | null } | null;
  category: string | null;
  campaign: string | null;
  removed: boolean;
  comments: ApplicationComment[];
}

export interface QualifiedStats { total: number; strongly_qualified: number; qualified: number; other_proposal: number; submitted: number; dropped: number }

export const fetchQualifiedLeads = () => call<{ stats: QualifiedStats; items: QualifiedLead[] }>('/qualified');
