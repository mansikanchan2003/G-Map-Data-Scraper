// What each role may see. The server is what enforces it — a member's
// changes are refused there whatever the page shows — so this only keeps the
// page from offering things that would be refused.

import type { NavTab } from '../components/Header';

export type Role = 'admin' | 'manager' | 'member' | 'operator' | 'demo';

/** Roles that may look and not change. */
export const isReadOnly = (role?: string | null) => role === 'member';

/** The account for client demos (services/demo_account on the server): the app as everyone sees it. */
export const isDemo = (role?: string | null) => role === 'demo';

/** The tabs a member has: the data, and nothing that exists to act. */
const VIEW_ONLY_TABS: NavTab[] = [
  'dashboard', 'businesses', 'dc-data', 'partners', 'whatsapp-templates', 'whatsapp-history', 'whatsapp-insights', 'dispositions',
  'agent-quality', 'harness',
];

/**
 * Whether an account may open a tab. Access Requests is the administrator's
 * alone. An account limited to some tabs (allowed) sees only those, within
 * what its role allows.
 */
export const canOpen = (role: string | null | undefined, tab: NavTab, allowed?: string[] | null): boolean => {
  if (tab === 'approvals') return role === 'admin';
  // Bot rules (1 Jan 2027): also for an account given the Inbox, the same as the server's harness.HARNESS_TABS.
  if (tab === 'harness' && allowed && allowed.length && role !== 'admin') return allowed.includes('harness') || allowed.includes('whatsapp-inbox');
  // Tabs the admin chose for an account are exactly what it sees, a view-only
  // one included (it still cannot change anything: the server refuses that).
  if (allowed && allowed.length && role !== 'admin') return allowed.includes(tab);
  if (isReadOnly(role)) return VIEW_ONLY_TABS.includes(tab);
  return true;
};

/** The tab an account lands on: the dashboard, or the first it is allowed. */
export const homeTab = (role: string | null | undefined, allowed?: string[] | null, preferred?: string | null): NavTab =>
  preferred && canOpen(role, preferred as NavTab, allowed) ? (preferred as NavTab)
    : canOpen(role, 'dashboard', allowed) ? 'dashboard' : ((allowed?.[0] as NavTab) || 'dashboard');

export const ROLE_LABELS: Record<string, string> = {
  admin: 'Admin', manager: 'Manager', operator: 'Operator', member: 'Member · view only', demo: 'Demo',
};
