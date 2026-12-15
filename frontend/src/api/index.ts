/**
 * Centralized API Client for G-Map_Data_Scraper_2.0
 * Connects directly to authoritative FastAPI backend.
 * Zero mocks, zero synthetic data.
 */

import type {
  SystemStatsRaw,
  NormalizedSystemStats,
  DiscoveryStatus,
  BusinessItem,
  JobItem,
  LocationItem,
  CategoryItem,
  PaginatedResponse,
  ConfigSyncResult,
  JobGenerateResult,
  ApiError,
  GoogleSheetsExportResult,
} from '../types/api';

// In production the backend serves this bundle, so the API is same-origin
// under whatever public path the app was built for. In development the Vite
// server is separate and the backend is addressed directly.
const SAME_ORIGIN_BASE = import.meta.env.BASE_URL.replace(/\/+$/, '');
const DEFAULT_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ||
  (import.meta.env.PROD ? SAME_ORIGIN_BASE : 'http://127.0.0.1:8000');
const STORAGE_KEY_API_URL = 'autogmap_api_base_url';

export function getApiBaseUrl(): string {
  if (typeof window !== 'undefined') {
    const saved = localStorage.getItem(STORAGE_KEY_API_URL);
    if (saved) return saved;
  }
  return DEFAULT_BASE_URL;
}

export function setApiBaseUrl(url: string): void {
  if (typeof window !== 'undefined') {
    const trimmed = url.trim().replace(/\/+$/, '');
    localStorage.setItem(STORAGE_KEY_API_URL, trimmed);
  }
}

export function resetApiBaseUrl(): void {
  if (typeof window !== 'undefined') {
    localStorage.removeItem(STORAGE_KEY_API_URL);
  }
}

/** One of FastAPI's request-check errors, in plain words ("places: at most 50, not 73"). */
const plainValidationError = (e: any): string => {
  const field = (e?.loc || []).filter((p: any) => p !== 'body').join(' → ') || 'request';
  if (e?.type === 'too_long') {
    const m = /at most (\d+) items.*?not (\d+)/.exec(e.msg || '');
    if (m) return `Too many ${field}: up to ${m[1]} at a time, this had ${m[2]}.`;
  }
  return `${field}: ${e?.msg || 'not accepted'}`;
};

async function request<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
  const baseUrl = getApiBaseUrl();
  const normalizedEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;
  const url = `${baseUrl}${normalizedEndpoint}`;

  const headers = new Headers(options.headers || {});
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }
  if (options.body && typeof options.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  try {
    const response = await fetch(url, {
      ...options,
      headers,
      // The session is an httpOnly cookie, so it only travels when asked for.
      // In development the API is a different origin to the page, which is
      // why this is "include" rather than "same-origin".
      credentials: 'include',
    });

    if (!response.ok) {
      let errorDetail = `HTTP ${response.status}: ${response.statusText}`;
      let errorCode: string | undefined;
      // The body can be read only once (17 Nov 2026: reading it again after a
      // failed json() hid every refusal's reason behind "body stream already read").
      const errorText = await response.text().catch(() => '');
      try {
        const errorJson = JSON.parse(errorText);
        if (Array.isArray(errorJson.detail)) {
          errorDetail = errorJson.detail.map(plainValidationError).join(' · ');
        } else if (errorJson.detail) {
          errorDetail = typeof errorJson.detail === 'string'
            ? errorJson.detail
            : (errorJson.detail.message || JSON.stringify(errorJson.detail));
          if (typeof errorJson.detail === 'object' && typeof errorJson.detail.code === 'string') {
            errorCode = errorJson.detail.code;
          }
        } else if (errorJson.error?.message) {
          errorDetail = errorJson.error.message;
        } else if (errorJson.message) {
          errorDetail = errorJson.message;
        }
      } catch {
        if (errorText && errorText.length < 300) errorDetail = errorText;
      }

      const apiErr: ApiError = {
        message: errorDetail,
        status: response.status,
        endpoint: normalizedEndpoint,
        isNetworkError: false,
        code: errorCode,
      };
      throw apiErr;
    }

    if (response.status === 204) {
      return null as unknown as T;
    }

    return (await response.json()) as T;
  } catch (err: unknown) {
    if ((err as ApiError)?.status !== undefined) {
      throw err;
    }

    const networkErr: ApiError = {
      message: (err instanceof Error) ? err.message : 'Unable to connect to FastAPI backend server.',
      endpoint: normalizedEndpoint,
      isNetworkError: true,
    };
    throw networkErr;
  }
}

// ---------------------------------------------------------
// 1. SYSTEM & HEALTH
// ---------------------------------------------------------

export async function checkBackendHealth(): Promise<{ status: string; latencyMs: number }> {
  const start = performance.now();
  try {
    await request('/health');
    const latencyMs = Math.round(performance.now() - start);
    return { status: 'healthy', latencyMs };
  } catch (err) {
    const latencyMs = Math.round(performance.now() - start);
    throw { ...(err as ApiError), latencyMs };
  }
}

export function normalizeStats(raw: SystemStatsRaw): NormalizedSystemStats {
  return {
    locations_count: raw.locations_count || 0,
    categories_count: raw.categories_count || 0,
    total_jobs: raw.jobs?.total || 0,
    pending_jobs: raw.jobs?.pending || 0,
    running_jobs: raw.jobs?.running || 0,
    completed_jobs: raw.jobs?.completed || 0,
    partial_jobs: raw.jobs?.partial || 0,
    failed_jobs: raw.jobs?.failed || 0,
    blocked_jobs: raw.jobs?.blocked || 0,
    total_businesses: raw.businesses?.total || 0,
    valid_businesses: raw.businesses?.valid || 0,
    invalid_businesses: raw.businesses?.invalid || 0,
    last_run: raw.last_run || null,
  };
}

export async function fetchStats(): Promise<NormalizedSystemStats> {
  const raw = await request<SystemStatsRaw>('/api/v1/stats');
  return normalizeStats(raw);
}

// ---------------------------------------------------------
// 2. DISCOVERY & ORCHESTRATION
// ---------------------------------------------------------

export async function fetchDiscoveryStatus(): Promise<DiscoveryStatus> {
  return request<DiscoveryStatus>('/api/v1/discovery/status');
}

export async function triggerBatchDiscovery(batchSize = 25): Promise<{
  run_id: string;
  status: string;
  jobs_attempted: number;
  jobs_completed: number;
  jobs_failed: number;
  jobs_blocked: number;
  businesses_discovered: number;
  businesses_saved: number;
  duration_seconds: number;
  errors: any[];
}> {
  return request('/api/v1/discovery/batch', {
    method: 'POST',
    body: JSON.stringify({
      batch_size: batchSize,
      delay_between_jobs_seconds: 2.0,
      trigger_source: 'dashboard_ui',
    }),
  });
}

export async function stopDiscovery(): Promise<{ message: string; run_id?: string }> {
  return request('/api/v1/discovery/stop', { method: 'POST' });
}

// ---------------------------------------------------------
// 3. BUSINESSES
// ---------------------------------------------------------

export interface BusinessFilterParams {
  page?: number;
  page_size?: number;
  search?: string;
  category?: string;
  state?: string;
  district?: string;
  pincode?: string;
  is_valid?: boolean;
  hiring_for?: HiringFor;
  label?: string;
}

export async function fetchBusinesses(params: BusinessFilterParams = {}): Promise<PaginatedResponse<BusinessItem>> {
  const query = new URLSearchParams();
  const page = params.page || 1;
  const pageSize = params.page_size || 100;

  query.set('page', String(page));
  query.set('page_size', String(pageSize));

  if (params.search?.trim()) query.set('search', params.search.trim());
  if (params.category && params.category !== 'All') query.set('category', params.category);
  if (params.state && params.state !== 'All') query.set('state', params.state);
  if (params.district && params.district !== 'All') query.set('district', params.district);
  if (params.pincode?.trim()) query.set('pincode', params.pincode.trim());
  if (params.is_valid !== undefined) query.set('is_valid', String(params.is_valid));
  if (params.hiring_for) query.set('hiring_for', params.hiring_for);
  if (params.label) query.set('label', params.label);

  return request<PaginatedResponse<BusinessItem>>(`/api/v1/businesses?${query.toString()}`);
}

/** The states the businesses are in, with how many, most first. */
export const fetchBusinessStates = () =>
  request<{ state: string; count: number }[]>('/api/v1/businesses/states');

/**
 * Triggers native streaming download of all businesses directly from FastAPI.
 * Zero browser memory allocation or client-side CSV parsing.
 */
/** The Business Data tab's filters, so a download holds exactly what they show. */
export interface ExportFilters { hiring_for?: HiringFor; state?: string; search?: string; label?: string }
const exportQuery = (f: ExportFilters = {}) => {
  const p = new URLSearchParams();
  if (f.hiring_for) p.set('hiring_for', f.hiring_for);
  if (f.label) p.set('label', f.label);
  if (f.state) p.set('state', f.state);
  if (f.search?.trim()) p.set('search', f.search.trim());
  const s = p.toString();
  return s ? `&${s}` : '';
};
const exportName = (f: ExportFilters, ext: string) =>
  `businesses_${f.hiring_for ? f.hiring_for.toLowerCase() + '_' : ''}${new Date().toISOString().slice(0, 10)}.${ext}`;

/** The DC Data tab's figures: District Coordinator leads by state, district, category and day. */
export interface DcSummary {
  total: number;
  last_7_days: number;
  today: number;
  last_found_at: string | null;
  with_phone: number;
  with_email: number;
  with_website: number;
  hiring_for: 'DC' | 'CSP_NEAR_DC';
  totals: Record<'DC' | 'CSP_NEAR_DC', number>;
  states: { state: string; count: number; districts: { district: string; count: number }[] }[];
  categories: { category: string; count: number }[];
  daily: { date: string; count: number }[];
}
export const fetchDcSummary = (days = 30, hiringFor: 'DC' | 'CSP_NEAR_DC' = 'DC') =>
  request<DcSummary>(`/api/v1/businesses/dc-summary?days=${days}&hiring_for=${hiringFor}`);

/** How many businesses were found for each hiring type. */
export const fetchBusinessTypes = () =>
  request<{ type: HiringFor; label: string; count: number }[]>('/api/v1/businesses/types');

export function triggerCsvStream(filters: ExportFilters = {}): void {
  const baseUrl = getApiBaseUrl();
  const url = `${baseUrl}/api/v1/export/businesses?format=csv${exportQuery(filters)}`;
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.setAttribute('download', exportName(filters, 'csv'));
  anchor.target = '_blank';
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
}

/**
 * Triggers native streaming download of all businesses in Excel (XLSX) format.
 */
export function triggerExcelStream(filters: ExportFilters = {}): void {
  const baseUrl = getApiBaseUrl();
  const url = `${baseUrl}/api/v1/export/businesses?format=excel${exportQuery(filters)}`;
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.setAttribute('download', exportName(filters, 'xlsx'));
  anchor.target = '_blank';
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
}

/**
 * Creates a new Google Sheet on the server side using FastAPI and returns the URL.
 */
export interface LiveSheetInfo {
  configured: boolean;
  url: string | null;
  title: string;
  shared_with: string | null;
  /** Why there is no sheet yet, when configured is false. */
  reason: string | null;
}

export interface LiveSheetSyncResult extends LiveSheetInfo {
  created: boolean;
  rows: number;
}

/** Where the live sheet is. Never creates one. */
export async function fetchLiveSheet(): Promise<LiveSheetInfo> {
  return request<LiveSheetInfo>('/api/v1/export/google-sheets/link');
}

/** Creates the sheet if needed, then rewrites it from the database. */
export async function syncLiveSheet(): Promise<LiveSheetSyncResult> {
  return request<LiveSheetSyncResult>('/api/v1/export/google-sheets/sync', { method: 'POST' });
}

export async function exportToGoogleSheets(
  filters: Record<string, any> = {},
  selectedIds: string[] = [],
  exportAll: boolean = false
): Promise<GoogleSheetsExportResult> {
  return request<GoogleSheetsExportResult>('/api/v1/export/google-sheets', {
    method: 'POST',
    body: JSON.stringify({
      filters,
      selected_ids: selectedIds,
      export_all: exportAll
    }),
  });
}

// ---------------------------------------------------------
// 4. JOBS
// ---------------------------------------------------------

export interface JobFilterParams {
  page?: number;
  page_size?: number;
  status?: string;
}

export async function fetchJobs(params: JobFilterParams = {}): Promise<PaginatedResponse<JobItem>> {
  const query = new URLSearchParams();
  const page = params.page || 1;
  const pageSize = params.page_size || 100;

  query.set('page', String(page));
  query.set('page_size', String(pageSize));

  if (params.status && params.status !== 'All') {
    query.set('status', params.status.toUpperCase());
  }

  return request<PaginatedResponse<JobItem>>(`/api/v1/jobs?${query.toString()}`);
}

export async function runJob(jobId: string): Promise<{ success?: boolean; message?: string; [key: string]: any }> {
  return request(`/api/v1/jobs/${jobId}/run`, { method: 'POST' });
}

export async function retryJob(jobId: string): Promise<{ job_id: string; previous_status: string; new_status: string; message: string }> {
  return request(`/api/v1/jobs/${jobId}/retry`, { method: 'POST' });
}

export async function retryAllFailedJobs(status = 'FAILED'): Promise<{ jobs_retried: number; jobs_skipped?: number; message: string }> {
  return request(`/api/v1/jobs/retry-all?status=${status}`, { method: 'POST' });
}

// ---------------------------------------------------------
// 5. CONFIGURATION
// ---------------------------------------------------------

export async function fetchConfigLocations(page = 1, pageSize = 100): Promise<PaginatedResponse<LocationItem>> {
  return request<PaginatedResponse<LocationItem>>(`/api/v1/config/locations?page=${page}&page_size=${pageSize}`);
}

export async function fetchConfigCategories(page = 1, pageSize = 100): Promise<PaginatedResponse<CategoryItem>> {
  return request<PaginatedResponse<CategoryItem>>(`/api/v1/config/categories?page=${page}&page_size=${pageSize}`);
}

export interface ResolvedPlace {
  place: string;
  latitude: number;
  longitude: number;
  resolved_name?: string | null;
  /** Maps names the state for a PIN code; it never names the district. */
  state?: string | null;
  pincode?: string | null;
  radius_km: number;
}

export interface LocationCreatePayload {
  pincode: string;
  state: string;
  district: string;
  tehsil?: string | null;
  anchor_name?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  radius_km?: number | null;
}

/** Look a place up without saving it, so the add form can be filled in. */
export async function resolveLocation(place: string): Promise<ResolvedPlace> {
  return request<ResolvedPlace>('/api/v1/config/locations/resolve', {
    method: 'POST',
    body: JSON.stringify({ place }),
  });
}

export async function createLocation(payload: LocationCreatePayload): Promise<LocationItem> {
  return request<LocationItem>('/api/v1/config/locations', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function deleteLocation(locationId: string): Promise<{ status: string }> {
  return request(`/api/v1/config/locations/${locationId}`, { method: 'DELETE' });
}

export interface SbiBranch {
  branch_code: string;
  branch_name: string;
  ifsc?: string | null;
  pincode: string;
  town?: string | null;
  district?: string | null;
  state?: string | null;
  tehsil?: string | null;
  address?: string | null;
  circle?: string | null;
  network?: string | null;
  module?: string | null;
  region?: string | null;
  note?: string | null;
}

/** A PIN targeted because SBI branches there want CSP operators. */
export interface BranchPin {
  pincode: string;
  location: {
    location_id: string;
    anchor_name?: string | null;
    district?: string | null;
    state?: string | null;
    tehsil?: string | null;
    latitude: number;
    longitude: number;
    radius_km: number;
  } | null;
  branches: SbiBranch[];
  jobs: { total: number; completed: number; pending: number; failed: number };
  businesses_saved: number;
}

export interface BranchesAdded {
  branches_saved: number;
  pins_created: string[];
  jobs: { created: number; existing: number };
  problems: { branch_code: string; pincode: string; error: string }[];
}
/** Branches from the bank's list: each PIN becomes a scraping target, and leads within 50 km get the branch. */
export async function addSbiBranches(branches: SbiBranch[]): Promise<BranchesAdded> {
  return request<BranchesAdded>('/api/v1/config/branch-pins', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ branches }),
  });
}

export async function fetchBranchPins(): Promise<BranchPin[]> {
  return request<BranchPin[]>('/api/v1/config/branch-pins');
}

export async function syncConfiguration(): Promise<ConfigSyncResult> {
  return request<ConfigSyncResult>('/api/v1/config/sync', { method: 'POST' });
}

export async function generateJobQueue(): Promise<JobGenerateResult> {
  return request<JobGenerateResult>('/api/v1/jobs/generate', { method: 'POST' });
}

// --- On-demand discovery ----------------------------------------------------

export interface DiscoveryTarget {
  value: string;
  label: string;
  pending: number;
  done: number;
}

export interface DiscoveryTargets {
  states: string[];
  locations: DiscoveryTarget[];
  categories: DiscoveryTarget[];
}

/** Who a search hires for (13 Nov 2026): CSPs (the autopilot's), District Coordinators or State Heads. */
/** CSP_NEAR_DC (17 Nov 2026): CSP prospects at the SBI-allocated CSP centres in the DCs' districts. */
export type HiringFor = 'CSP' | 'CSP_NEAR_DC' | 'DC' | 'STATE_HEAD' | 'OTHER';
export const HIRING_LABEL: Record<HiringFor, string> = { CSP: 'CSP', CSP_NEAR_DC: 'CSPs near DCs', DC: 'District Coordinator', STATE_HEAD: 'State Head', OTHER: 'Other' };

export const fetchDiscoveryTargets = async (state?: string, hiringFor: HiringFor = 'CSP'): Promise<DiscoveryTargets> => {
  const p = new URLSearchParams({ hiring_for: hiringFor });
  if (state) p.set('state', state);
  const qs = `?${p.toString()}`;
  return request<DiscoveryTargets>(`/api/v1/discovery/targets${qs}`);
};

/** Runs existing queued jobs for the chosen locations and categories. */
export const runTargetedDiscovery = async (body: {
  anchor_names?: string[];
  categories?: string[];
  states?: string[];
  batch_size: number;
  delay_between_jobs_seconds: number;
  hiring_for?: HiringFor;
  label?: string;
}): Promise<any> => {
  return request('/api/v1/discovery/batch', {
    method: 'POST',
    body: JSON.stringify({ ...body, trigger_source: 'dashboard', run_in_background: true }),
  });
};

/** Adds places and categories that are not in the spreadsheets, then runs them. */
export const runCustomDiscovery = async (body: {
  places: { place: string; latitude?: number | null; longitude?: number | null; radius_km?: number | null }[];
  categories: string[];
  batch_size: number;
  delay_between_jobs_seconds: number;
  run_now: boolean;
  hiring_for?: HiringFor;
  label?: string;
}): Promise<any> => {
  return request('/api/v1/discovery/custom-run', {
    method: 'POST',
    body: JSON.stringify(body),
  });
};

// ---------------------------------------------------------
// 9. AUTHENTICATION
// ---------------------------------------------------------

export interface AuthUser {
  user_id: string;
  email: string;
  full_name: string | null;
  role: 'admin' | 'manager' | 'member' | 'operator' | 'demo';
  status: 'PENDING' | 'APPROVED' | 'REJECTED' | 'DISABLED';
  created_at: string;
  decided_by: string | null;
  decided_at: string | null;
  last_login_at: string | null;
  /** Tabs this account is limited to; null means every tab its role allows. */
  allowed_tabs?: string[] | null;
  /** Which chats its Inbox shows: null for all, 'autogmap' or 'not_autogmap'. */
  inbox_scope?: 'autogmap' | 'not_autogmap' | null;
  /** The tab this person lands on after signing in (16 Nov 2026). */
  home_tab?: string | null;
  /** The simple Applications page, for a teammate without a technical background. */
  simple_view?: boolean;
  /** When this person set their pinTwin PIN; null means their next sign-in sets it up. */
  pintwin_set_at?: string | null;
}

/**
 * The password (or Google) was right, and the pinTwin step comes next (15 Dec 2026).
 * setup: first time (mobile, SMS code, PIN twice); verify: the PIN through a one-time
 * key; reset: Forgot PIN. The number is only ever shown masked.
 */
export interface SecondStep {
  two_step: 'setup' | 'verify' | 'reset';
  step: 'mobile' | 'otp' | 'pin1' | 'pin2' | 'enter';
  mobile_hint: string | null;
}

/** A key strip: the ten digits under positions 0 to 9, good for expires_in seconds. Never stored. */
export interface PinTwinStrip extends SecondStep {
  strip: string;
  expires_in: number;
}

export function isSecondStep(x: unknown): x is SecondStep {
  return !!x && typeof x === 'object' && 'two_step' in (x as object);
}

const PT = '/api/v1/auth/pintwin';
export const pinTwin = {
  sendOtp: (mobile?: string) =>
    request<SecondStep>(`${PT}/send-otp`, { method: 'POST', body: JSON.stringify({ mobile: mobile ?? null }) }),
  verifyOtp: (otp: string) =>
    request<SecondStep>(`${PT}/verify-otp`, { method: 'POST', body: JSON.stringify({ otp }) }),
  key: () => request<PinTwinStrip>(`${PT}/key`, { method: 'POST' }),
  /** The four digits typed through the strip: the PIN encoded by that key, never the PIN. */
  pin: (digits: string) =>
    request<SecondStep | AuthUser>(`${PT}/pin`, { method: 'POST', body: JSON.stringify({ digits }) }),
  forgot: () => request<SecondStep>(`${PT}/forgot`, { method: 'POST' }),
  startOver: () => request<SecondStep>(`${PT}/start-over`, { method: 'POST' }),
};

/** Admin: clears someone's pinTwin set-up (a lost or changed phone); their next sign-in sets it up again. */
export async function resetUserPinTwin(userId: string): Promise<AuthUser> {
  return request<AuthUser>(`/api/v1/auth/users/${encodeURIComponent(userId)}/pintwin-reset`, { method: 'POST' });
}

export interface SignupResult {
  status: string;
  email: string;
  message: string;
}

/** Records a request for access. Never signs anyone in. */
export async function signup(email: string, password: string, fullName?: string,
                             role: 'member' | 'manager' | 'operator' = 'member'): Promise<SignupResult> {
  return request<SignupResult>('/api/v1/auth/signup', {
    method: 'POST',
    body: JSON.stringify({ email, password, full_name: fullName || null, role }),
  });
}

/** Emails a reset code to the address, if it has an account. */
export async function forgotPassword(email: string): Promise<{ message: string }> {
  return request<{ message: string }>('/api/v1/auth/forgot-password', {
    method: 'POST', body: JSON.stringify({ email }),
  });
}

/** Sets a new password using the emailed code. */
export async function resetPassword(email: string, code: string, newPassword: string): Promise<{ message: string }> {
  return request<{ message: string }>('/api/v1/auth/reset-password', {
    method: 'POST', body: JSON.stringify({ email, code, new_password: newPassword }),
  });
}

/** Changes a password given the current one. Signs the account out everywhere. */
export async function changePassword(email: string, currentPassword: string,
                                     newPassword: string): Promise<{ message: string }> {
  return request<{ message: string }>('/api/v1/auth/change-password', {
    method: 'POST',
    body: JSON.stringify({ email, current_password: currentPassword, new_password: newPassword }),
  });
}

export async function login(email: string, password: string): Promise<AuthUser | SecondStep> {
  return request<AuthUser | SecondStep>('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email, password }),
  });
}

export interface GoogleConfig { enabled: boolean; client_id: string | null; domain: string }

/** Whether this server offers Google sign-in, and its (public) client id. */
export async function fetchGoogleConfig(): Promise<GoogleConfig> {
  return request<GoogleConfig>('/api/v1/auth/google/config');
}

/**
 * Signs in with the ID token from Google's button. An address with no account
 * becomes an access request instead (status PENDING), like Request access.
 */
export async function googleSignIn(credential: string,
                                   role?: 'member' | 'manager' | 'operator'): Promise<AuthUser | SignupResult | SecondStep> {
  return request<AuthUser | SignupResult | SecondStep>('/api/v1/auth/google', {
    method: 'POST', body: JSON.stringify({ credential, role: role || null }),
  });
}

export async function logout(): Promise<void> {
  await request('/api/v1/auth/logout', { method: 'POST' });
}

/** The signed-in user, or null when there is no valid session. */
export async function fetchMe(): Promise<AuthUser | null> {
  try {
    return await request<AuthUser>('/api/v1/auth/me');
  } catch {
    return null;
  }
}

export async function fetchUsers(status?: string): Promise<AuthUser[]> {
  const q = status ? `?status=${encodeURIComponent(status)}` : '';
  return request<AuthUser[]>(`/api/v1/auth/users${q}`);
}

/** Approves a request as a member or a manager; on an approved account it changes the role. */
/** Roles an admin can give. Operator is view-only. */
// 'demo' is given by the admin only (never asked for at sign-up): the account for client demos.
export type GrantRole = 'member' | 'manager' | 'operator' | 'demo';

export async function approveUser(userId: string, role: GrantRole = 'member'): Promise<AuthUser> {
  return request<AuthUser>(`/api/v1/auth/users/${userId}/approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ role }),
  });
}

/** Limits an account to some tabs; null gives it every tab its role allows. */
export async function setUserTabs(userId: string, tabs: string[] | null): Promise<AuthUser> {
  return request<AuthUser>(`/api/v1/auth/users/${userId}/tabs`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tabs }),
  });
}

/** Which chats an account's Inbox shows; enforced on the server. */
export async function setInboxScope(userId: string, scope: 'autogmap' | 'not_autogmap' | null): Promise<AuthUser> {
  return request<AuthUser>(`/api/v1/auth/users/${userId}/inbox-scope`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scope }),
  });
}

/** Takes access away from an approved account. Approving again restores it. */
export async function revokeUser(userId: string): Promise<AuthUser> {
  return request<AuthUser>(`/api/v1/auth/users/${userId}/revoke`, { method: 'POST' });
}

export async function rejectUser(userId: string, reason?: string): Promise<AuthUser> {
  return request<AuthUser>(`/api/v1/auth/users/${userId}/reject`, {
    method: 'POST',
    body: JSON.stringify({ reason: reason || null }),
  });
}

// ---------------------------------------------------------
// 10. LEADS (quick-reply taps)
// ---------------------------------------------------------

export interface Reply {
  reply_id: string;
  body: string;
  status: string;
  error_reason: string | null;
  sent_by: string | null;
  sent_at: string;
}

export interface Lead {
  click_id: string;
  name: string | null;
  phone: string | null;
  category: string | null;
  district: string | null;
  state: string | null;
  campaign: string | null;
  button_text: string | null;
  clicked_at: string;
  /** After this, only an approved template can reach the number. */
  window_expires_at: string;
  replies: Reply[];
}

/** People who asked to be called back, newest first. */
export async function fetchLeads(limit = 20): Promise<Lead[]> {
  return request<Lead[]>(`/api/v1/whatsapp/leads?limit=${limit}`);
}

/**
 * Answer a callback request from the business number.
 *
 * Only works inside Meta's 24-hour window; outside it the server refuses with
 * a message explaining why, which is worth showing verbatim.
 */
export async function replyToLead(clickId: string, message: string): Promise<Reply> {
  return request<Reply>(`/api/v1/whatsapp/leads/${clickId}/reply`, {
    method: 'POST',
    body: JSON.stringify({ message }),
  });
}

// ---------------------------------------------------------
// Scraping autopilot — rounds of batches, one state at a time.
// ---------------------------------------------------------

export interface AutopilotSettings {
  enabled: boolean;
  batch_size: number;
  batches_per_round: number;
  gap_between_rounds_minutes: number;
  gap_between_batches_seconds: [number, number];
  job_delay_seconds: number;
  job_delay_jitter_seconds: number;
  daily_batch_target: number;
  continue_after_target: boolean;
  retry_failed_jobs: boolean;
  states: string[];
}

export interface AutopilotBatch {
  batch: number;
  location_id: string;
  anchor: string | null;
  pincode: string | null;
  district: string | null;
  tehsil: string | null;
  categories: string[];
  /** PLANNED, RUNNING, DONE, or SKIPPED after repeated CAPTCHAs. */
  status: string;
  blocks: number;
  run_id: string | null;
  started_at: string | null;
  completed_at: string | null;
  jobs_completed: number;
  businesses_saved: number;
  jobs: number;
  jobs_finished: number;
}

export interface AutopilotRound {
  round_id: string;
  state: string;
  status: string;
  batches_done: number;
  batches: number;
  plan: AutopilotBatch[];
  created_at: string | null;
  completed_at: string | null;
}

export interface AutopilotStatus {
  settings: AutopilotSettings;
  state: {
    /** What it is doing right now: off, running_batch, gap_between_batches,
     *  gap_between_rounds, captcha_cooldown, daily_target_reached, ... */
    phase: string;
    captcha_level: number;
    clean_streak: number;
    cooldown_until: string | null;
    offline_until?: string | null;
    offline_level?: number;
    next_batch_at: string | null;
    next_round_at?: string | null;
    current_batch?: number;
    last_event: string | null;
    last_event_at: string | null;
  };
  now: string;
  today: {
    batches_done: number;
    target: number;
    jobs: number;
    businesses_saved: number;
    captchas: number;
    avg_batch_seconds: number | null;
    target_eta: string | null;
  };
  pending_by_state: Record<string, number>;
  rounds: AutopilotRound[];
}

export const fetchAutopilot = () => request<AutopilotStatus>('/api/v1/discovery/autopilot');

export const updateAutopilot = (changes: Partial<AutopilotSettings>) =>
  request<AutopilotStatus>('/api/v1/discovery/autopilot', { method: 'PUT', body: JSON.stringify(changes) });

export const clearAutopilotCooldown = () =>
  request<AutopilotStatus>('/api/v1/discovery/autopilot/clear-cooldown', { method: 'POST' });

/** What the shared WhatsApp number was used for: DISHA's sends and the other apps' (admin only). */
export interface NumberUsage {
  days: { day: string; autogmap: number; others: number; others_by_category: Record<string, number>;
          others_delivered: number; others_read: number; others_cost_inr: number }[];
  since: string;
  others_total: number;
  others_cost_inr: number;
  autogmap_total: number;
  last_other_message_at: string | null;
  note: string;
}
export const fetchNumberUsage = (days = 7) => request<NumberUsage>(`/api/v1/whatsapp/number-usage?days=${days}`);

// --- Number guard: Meta's rating of the number and what campaigns will do about it (12 Dec 2026) ---
export interface NumberHealth {
  enabled: boolean;
  go: boolean;
  level: 'ok' | 'slow' | 'stop' | 'unknown' | 'off';
  reason: string;
  delay: number;
  quality: 'GREEN' | 'YELLOW' | 'RED' | null;
  quality_label: string;
  tier: string | null;
  daily_limit: number | null;
  stop_at: number | null;
  used_24h: { ours: number; others: number; total: number };
  number_status: string | null;
  checked_at: string | null;
  read_ok: boolean;
  read_error: string | null;
  last_event: { event: string; current_limit: string | null; at: string } | null;
}
export const fetchNumberHealth = () => request<NumberHealth>('/api/v1/whatsapp/number-health');
export const refreshNumberHealth = () => request<NumberHealth>('/api/v1/whatsapp/number-health/refresh', { method: 'POST' });

// --- System health: are the website, the worker and the scraper alive (22 Nov 2026) ---------
export type HealthStatus = 'ok' | 'warning' | 'stopped';
export interface HealthPart {
  role: 'api' | 'worker' | 'scraper' | 'all';
  label: string;
  job: string;
  status: HealthStatus;
  why: string;
  seen_seconds_ago: number | null;
  up_since: string | null;
  memory: { used_mb: number; limit_mb: number } | null;
  threads: { name: string; label: string; alive: boolean }[];
  errors: { at: string; where: string; text: string }[];
  error_count?: number;
}
/** A job on a timetable (host crons, the autopilot) and whether it ran on time (12 Dec 2026). */
export interface ScheduledJob {
  name: string; label: string; what: string; when: string;
  last_at: string | null; note: string;
  status: 'ok' | 'late' | 'never' | 'off'; why: string;
}
/** The SBI audit's document checks: encryption, and Aadhaars still showing their number. */
export interface DocumentsCheck {
  status: 'ok' | 'warning'; why: string; key_set: boolean;
  unsealed?: number; aadhaar_unmasked?: number; aadhaar_auto_unchecked?: number;
}
export interface SystemHealth {
  jobs?: ScheduledJob[];
  documents?: DocumentsCheck;
  checked_at: string;
  overall: HealthStatus;
  split: boolean;
  parts: HealthPart[];
  queue: { queued: number; running: number; failed_today: number; oldest_waiting_seconds: number | null };
  last_run: {
    status: string; trigger: string; started_at: string | null; finished_at: string | null;
    jobs_completed: number; jobs_failed: number; businesses_new: number;
  } | null;
}
export const fetchSystemHealth = () => request<SystemHealth>('/api/v1/system/health');


/** An account the admin creates and lets in at once (Access Requests, 23 Nov 2026). */
export interface CreateUserInput {
  email: string;
  full_name?: string;
  role: GrantRole;
  password?: string;
  tabs?: string[] | null;
  inbox_scope?: 'autogmap' | 'not_autogmap' | null;
}
export async function createUser(input: CreateUserInput): Promise<AuthUser> {
  return request<AuthUser>('/api/v1/auth/users', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input),
  });
}

/** The labels searches put on businesses (1 Dec 2026), with how many carry each. */
export const fetchBusinessLabels = () => request<{ label: string; count: number }[]>('/api/v1/businesses/labels');
