/**
 * Pages open at once (24 Dec 2026, the latency review).
 *
 * Three things, none of which changes what a page shows:
 *
 * 1. A page's code is fetched before it is asked for: every page's chunk once the app is idle
 *    after signing in, and a page's chunk the moment the pointer rests on it in the sidebar.
 * 2. A page's data is asked for while the pointer rests on it, so the answer is on its way
 *    (or already here) when the click comes. Which addresses a page reads is learned from the
 *    page itself: the GETs it made in the first seconds after it last opened, kept in memory
 *    only (never stored, as some carry a phone number).
 * 3. Such an early answer is used once, within PREFETCH_FRESH_MS of arriving; after that, and
 *    for every other request, the page asks the server as before. Any change sent to the
 *    server (POST, PUT, PATCH, DELETE) throws away every early answer not used yet, so a page
 *    never shows data from before a change made in this browser.
 */
import type { NavTab } from '../components/Header';

/** How long an answer fetched early may be used for the page it was fetched for. */
export const PREFETCH_FRESH_MS = 15_000;
/** How long after a page opens its GETs are taken as that page's own. */
const LEARN_MS = 4_000;
/** The pointer has to rest this long on a sidebar item: passing over it is not a visit. */
const HOVER_INTENT_MS = 90;
/** At most this many addresses per page are fetched early. */
const MAX_PER_TAB = 12;
/** Answers bigger than this are not kept. */
const MAX_BYTES = 4 * 1024 * 1024;

// Each page's code, as App.tsx imports it (the same module, so the same chunk).
const CHUNKS: Partial<Record<NavTab, () => Promise<unknown>>> = {
  dashboard: () => import('../views/DashboardView'),
  businesses: () => import('../views/BusinessesView'),
  jobs: () => import('../views/JobsView'),
  config: () => import('../views/ConfigView'),
  approvals: () => import('../views/ApprovalsView'),
  'whatsapp-campaign': () => import('../views/WhatsAppCampaignView'),
  'whatsapp-templates': () => import('../views/WhatsAppTemplatesView'),
  'whatsapp-studio': () => import('../views/TemplateStudioView'),
  'whatsapp-insights': () => import('../views/CampaignInsightsView'),
  'whatsapp-history': () => import('../views/WhatsAppHistoryView'),
  'whatsapp-inbox': () => import('../views/InboxView'),
  harness: () => import('../views/HarnessView'),
  applications: () => import('../views/ApplicationsView'),
  dispositions: () => import('../views/DispositionsView'),
  'agent-quality': () => import('../views/AgentQualityView'),
  partners: () => import('../views/PartnersView'),
  'dc-data': () => import('../views/DcDataView'),
};

// Polled by the frame on every page, so they say nothing about the page itself.
// Never fetched early either: files, media, exports and documents (a view of someone's documents is
// recorded, so only a real visit should make one), answers being waited for, and the business
// drafts (reading them asks Meta for their review).
const NOT_A_PAGE = [/\/api\/v1\/stats$/, /\/health$/, /\/discovery\/status$/, /\/inbox\/summary$/,
  /\/system\/health$/, /\/auth\//, /\/chat\//, /export/, /download/, /media/, /photo/, /document/, /\/docs/,
  /\/ask\//, /business-drafts/, /\.(xlsx|csv|pdf|png|jpe?g)$/];

interface Kept { at: number; gen: number; status: number; statusText: string; headers: [string, string][]; body: ArrayBuffer }

const realFetch: typeof fetch = window.fetch.bind(window);
const ready = new Map<string, Kept>();
const inflight = new Map<string, Promise<Kept | null>>();
const learned = new Map<NavTab, Set<string>>();
const chunkAsked = new Set<NavTab>();
let generation = 0;
let openedTab: NavTab | null = null;
let openedAt = 0;

const absolute = (url: string) => new URL(url, window.location.href).href;
const isApi = (url: string) => {
  try { return new URL(url, window.location.href).pathname.includes('/api/'); } catch { return false; }
};
const asResponse = (k: Kept) => new Response(k.body.slice(0), { status: k.status, statusText: k.statusText, headers: k.headers });

/** The page an address hash stands for, as App.tsx reads it. */
export function tabFromHash(hash: string = window.location.hash): NavTab | null {
  let h = hash.replace('#', '').split('/')[0];
  if (h === 'inbox') h = 'whatsapp-inbox';
  if (h === 'admin-approvals') h = 'approvals';
  return (h && h in CHUNKS) ? h as NavTab : null;
}

function noteOpened(tab: NavTab | null) {
  openedTab = tab;
  openedAt = Date.now();
}

function learn(url: string) {
  if (!openedTab || Date.now() - openedAt > LEARN_MS || NOT_A_PAGE.some(r => r.test(new URL(url).pathname))) return;
  const seen = learned.get(openedTab) ?? new Set<string>();
  if (seen.size < MAX_PER_TAB) seen.add(url);
  learned.set(openedTab, seen);
}

function fetchEarly(url: string): Promise<Kept | null> {
  const gen = generation;
  const p = realFetch(url, { credentials: 'include', headers: { Accept: 'application/json' } })
    .then(async res => {
      const type = res.headers.get('content-type') || '';
      if (!res.ok || !type.includes('json')) return null;
      const body = await res.arrayBuffer();
      if (body.byteLength > MAX_BYTES) return null;
      const headers: [string, string][] = [];
      res.headers.forEach((v, k) => headers.push([k, v]));
      return { at: Date.now(), gen, status: res.status, statusText: res.statusText, headers, body };
    })
    .catch(() => null)
    .then(kept => {
      inflight.delete(url);
      if (kept && kept.gen === generation) ready.set(url, kept);
      return kept;
    });
  inflight.set(url, p);
  return p;
}

const fresh = (k: Kept | null | undefined): k is Kept =>
  !!k && k.gen === generation && Date.now() - k.at < PREFETCH_FRESH_MS;

async function patchedFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
  const method = (init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
  if (!isApi(url)) return realFetch(input, init);
  if (method !== 'GET' && method !== 'HEAD') {
    // A change: whatever was fetched early may be out of date now.
    generation += 1;
    ready.clear();
    return realFetch(input, init);
  }
  const key = absolute(url);
  learn(key);
  // Requests a page can cancel, or a plain Request object, go straight to the server.
  if (method !== 'GET' || init?.signal || input instanceof Request) return realFetch(input, init);
  const kept = ready.get(key);
  if (kept) {
    ready.delete(key);                     // used once
    if (fresh(kept)) return asResponse(kept);
  }
  const pending = inflight.get(key);
  if (pending) {
    const got = await pending;
    if (fresh(got)) {
      ready.delete(key);
      return asResponse(got);
    }
  }
  return realFetch(input, init);
}

/** Fetches a page's code, and its data while the pointer rests on it. */
export function prefetchTab(tab: NavTab, withData = true): void {
  if (!chunkAsked.has(tab)) {
    chunkAsked.add(tab);
    CHUNKS[tab]?.().catch(() => chunkAsked.delete(tab));
  }
  if (!withData) return;
  for (const url of learned.get(tab) ?? []) {
    if (inflight.has(url) || fresh(ready.get(url))) continue;
    fetchEarly(url);
  }
}

let hoverTimer: number | undefined;
/** For the sidebar: onMouseEnter / onFocus start the timer, onMouseLeave stops it. */
export function hoverTab(tab: NavTab | null): void {
  window.clearTimeout(hoverTimer);
  if (tab) hoverTimer = window.setTimeout(() => prefetchTab(tab), HOVER_INTENT_MS);
}

/** Every page's code, once the browser has nothing else to do. */
function prefetchAllChunks() {
  const tabs = Object.keys(CHUNKS) as NavTab[];
  const idle = (cb: () => void) =>
    (typeof window.requestIdleCallback === 'function' ? window.requestIdleCallback(cb, { timeout: 4000 }) : setTimeout(cb, 1500));
  const next = () => {
    const tab = tabs.shift();
    if (!tab) return;
    prefetchTab(tab, false);
    idle(next);
  };
  idle(next);
}

let installed = false;
export function installPrefetch(): void {
  if (installed || typeof window === 'undefined') return;
  installed = true;
  window.fetch = patchedFetch as typeof fetch;
  noteOpened(tabFromHash());
  window.addEventListener('hashchange', () => noteOpened(tabFromHash()));
  if (document.readyState === 'complete') prefetchAllChunks();
  else window.addEventListener('load', prefetchAllChunks, { once: true });
}

/** Goes up on every change sent to the server (and so on signing out): a page's kept copy of
 *  its data is shown again only while this is the same as when it was kept. */
export const apiGeneration = () => generation;

/** For the tests. */
export const _internals = { ready, inflight, learned, reset() { ready.clear(); inflight.clear(); learned.clear(); generation = 0; } };
