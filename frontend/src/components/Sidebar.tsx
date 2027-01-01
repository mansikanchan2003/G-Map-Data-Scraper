import React, { useEffect, useState } from 'react';
import { PARENT_TAB } from './SubPage';
import { fetchSystemHealth, triggerBatchDiscovery } from '../api';
import type { HealthStatus } from '../api';
import type { NavTab } from './Header';
import { canOpen } from '../utils/permissions';
import { fetchInboxSummary } from '../api/inbox';
import { hoverTab } from '../lib/prefetch';

interface SidebarProps {
  activeTab: NavTab;
  /** Admins get the approvals queue; members never see it. */
  isAdmin?: boolean;
  /** Decides which tabs are listed; a member has only the data ones. */
  role?: string | null;
  /** Tabs this account is limited to, if any. */
  allowedTabs?: string[] | null;
  /** Below lg the sidebar is a drawer, so it needs to be told when to show. */
  isOpen?: boolean;
  onClose?: () => void;
  onTabChange: (tab: NavTab) => void;
  isBackendConnected: boolean;
  latencyMs?: number;
  onRefreshAll?: () => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  activeTab,
  isAdmin = false,
  role,
  allowedTabs,
  isOpen = false,
  onClose,
  onTabChange,
  isBackendConnected,
  latencyMs,
  onRefreshAll,
}) => {
  const [executing, setExecuting] = useState(false);
  const [execFeedback, setExecFeedback] = useState<string | null>(null);
  // Conversations with something unread, shown beside Inbox so a new message
  // is noticed from any tab.
  const [unread, setUnread] = useState(0);
  const showsInbox = !role || canOpen(role, 'whatsapp-inbox', allowedTabs);

  // The System health panel's verdict (website, worker, scraper), for those who can open
  // Agent Quality, where the panel is; a click takes them there (22 Nov 2026).
  const showsHealth = !role || canOpen(role, 'agent-quality', allowedTabs);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  useEffect(() => {
    if (!showsHealth) return;
    const load = () => fetchSystemHealth().then(h => setHealth(h.overall)).catch(() => setHealth(null));
    load();
    const i = setInterval(load, 30000);
    return () => clearInterval(i);
  }, [showsHealth]);
  const openHealth = () => {
    onTabChange('agent-quality');
    onClose?.();
    // The page draws first; then the panel is brought into view.
    let tries = 0;
    const find = () => {
      const el = document.getElementById('system-health');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      else if (tries++ < 20) setTimeout(find, 150);
    };
    setTimeout(find, 150);
  };

  useEffect(() => {
    if (!showsInbox) return;
    const load = () => fetchInboxSummary().then(s => setUnread(s.unread_conversations)).catch(() => {});
    load();
    const i = setInterval(load, 15000);
    return () => clearInterval(i);
  }, [showsInbox]);

  const handleExecutePipeline = async () => {
    if (executing) return;
    setExecuting(true);
    setExecFeedback(null);
    try {
      const res = await triggerBatchDiscovery(25);
      setExecFeedback(`Batch run #${res.run_id.slice(0, 8)}: ${res.status} (${res.jobs_completed} jobs, ${res.businesses_saved} businesses)`);
      if (onRefreshAll) onRefreshAll();
      setTimeout(() => setExecFeedback(null), 5000);
    } catch (err: any) {
      setExecFeedback(err.message || 'Pipeline execution error');
      setTimeout(() => setExecFeedback(null), 6000);
    } finally {
      setExecuting(false);
    }
  };

  const allItems: { id: NavTab; label: string; icon: string }[] = [
    { id: 'dashboard', label: 'Dashboard', icon: 'dashboard' },
    { id: 'businesses', label: 'Business Data', icon: 'dataset' },
    { id: 'dc-data', label: 'DC & CSPs near DC', icon: 'hub' },
    { id: 'partners', label: 'Partner Organisations', icon: 'handshake' },
    { id: 'jobs', label: 'Jobs Monitor', icon: 'sync' },
    { id: 'config', label: 'Configuration', icon: 'tune' },
    { id: 'whatsapp-inbox', label: 'Inbox', icon: 'forum' },
    // Bot rules, the harness (1 Jan 2027): what the bot, reminders and template agents keep to.
    { id: 'harness', label: 'Bot Rules', icon: 'verified_user' },
    { id: 'applications', label: 'Applications', icon: 'assignment_ind' },
    { id: 'dispositions', label: 'Dispositions', icon: 'fact_check' },
    { id: 'whatsapp-campaign', label: 'WhatsApp Campaign', icon: 'campaign' },
    { id: 'whatsapp-templates', label: 'Templates', icon: 'chat' },
    { id: 'whatsapp-studio', label: 'Template Studio', icon: 'auto_awesome' },
    { id: 'whatsapp-history', label: 'Campaign History', icon: 'history' },
    { id: 'whatsapp-insights', label: 'Campaign Insights', icon: 'insights' },
    // Hidden for members: the API refuses them anyway, and an item that
    // only ever errors is worse than no item.
    ...(isAdmin
      ? [{ id: 'approvals' as NavTab, label: 'Access Requests', icon: 'group_add' }]
      : []),
  ];
  // With no role given every tab is listed, as before roles existed.
  const allowedItems = role ? allItems.filter(item => canOpen(role, item.id, allowedTabs)) : allItems;
  // A page that lives inside another (Dispositions in Applications...) is
  // listed only for an account that cannot open the page it lives in.
  const navItems = allowedItems.filter(item => {
    const parent = PARENT_TAB[item.id];
    return !parent || !allowedItems.some(i => i.id === parent);
  });

  return (
    <>
      {/* Backdrop, drawer only. Tapping away is how a drawer is dismissed on a
          phone, and without it the sidebar can trap the reader. */}
      {isOpen && (
        <div
          onClick={onClose}
          className="lg:hidden fixed inset-0 z-40 bg-slate-950/70 backdrop-blur-sm"
          aria-hidden="true"
        />
      )}

      <aside
        className={`fixed left-0 top-0 bottom-0 z-50 flex flex-col justify-between p-3
                    bg-slate-900 border-r border-slate-800 w-60 h-screen shadow-sm select-none
                    transition-transform duration-200
                    ${isOpen ? 'translate-x-0' : '-translate-x-full'} lg:translate-x-0`}
      >
      {/* Top Branding & Navigation */}
      <div className="flex flex-col gap-4">
        {/* Brand Cluster */}
        <div className="flex items-center gap-3 px-2 py-1.5">
          {/* The wordmark is gold throughout, so it reads on both the dark
              sidebar and the teal one the light theme uses -- no plate needed. */}
          <img
            src={`${import.meta.env.BASE_URL}eko-wordmark.svg`}
            alt="Eko"
            title="DISHA: Data Intelligence System for Hyperlocal Acquisition"
            className="h-7 w-auto shrink-0"
          />
          <div className="flex flex-col min-w-0">
            <span className="text-[17px] font-bold tracking-tight text-slate-100 uppercase leading-none truncate">
              DISHA
            </span>
            <span className="text-[9.5px] leading-tight text-slate-400 mt-0.5">
              Data Intelligence System for Hyperlocal Acquisition
            </span>
            <div className="flex items-center gap-1.5 mt-1">
              <span className={`w-1.5 h-1.5 rounded-full ${isBackendConnected ? 'bg-emerald-400 pulse-glow' : 'bg-amber-400'}`} />
              <span className="text-[10px] font-mono-code text-emerald-400 tracking-widest leading-none font-bold uppercase">
                {isBackendConnected ? 'ENGINE ONLINE' : 'DISCONNECTED'}
              </span>
            </div>
          </div>
        </div>

        {/* Real Action: Execute Pipeline (POST /api/v1/discovery/batch) */}
        <div className="space-y-1" data-edit>
          <button
            onClick={handleExecutePipeline}
            disabled={executing || !isBackendConnected}
            className="w-full flex items-center justify-center gap-2 px-3 py-2 bg-sky-600 text-white rounded font-mono-code text-xs font-semibold hover:bg-sky-500 active:scale-[0.98] transition-transform duration-100 uppercase tracking-wider shadow-sm disabled:opacity-50 cursor-pointer"
            title="Trigger real discovery batch via POST /api/v1/discovery/batch"
          >
            {executing ? (
              <span className="w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full animate-spin" />
            ) : (
              <span className="material-symbols-outlined text-[16px]">play_arrow</span>
            )}
            <span>{executing ? 'DISPATCHING...' : 'EXECUTE PIPELINE'}</span>
          </button>
          {execFeedback && (
            <div className="text-[10px] font-mono-code text-sky-300 bg-sky-950/80 border border-sky-800 rounded px-2 py-1 truncate text-center">
              {execFeedback}
            </div>
          )}
        </div>

        {/* Navigation Items */}
        <nav className="flex flex-col gap-1 mt-1">
          {navItems.map((item) => {
            const isActive = activeTab === item.id || PARENT_TAB[activeTab] === item.id;
            return (
              <button
                key={item.id}
                onClick={() => onTabChange(item.id)}
                onMouseEnter={() => hoverTab(item.id)}
                onMouseLeave={() => hoverTab(null)}
                onFocus={() => hoverTab(item.id)}
                className={`flex items-center gap-3 px-3 py-2.5 text-xs font-mono-code rounded transition-colors duration-150 text-left w-full cursor-pointer ${
                  isActive
                    ? 'bg-sky-950/60 text-sky-400 border-l-2 border-sky-500 font-bold shadow-sm'
                    : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/60 font-medium'
                }`}
              >
                <span
                  className={`material-symbols-outlined text-[19px] ${
                    isActive ? 'text-sky-400' : 'text-slate-500'
                  }`}
                >
                  {item.icon}
                </span>
                <span>{item.label}</span>
                {item.id === 'whatsapp-inbox' && unread > 0 && (
                  <span className="ml-auto text-[10px] font-bold min-w-[18px] h-[18px] px-1 rounded-full bg-emerald-500 text-slate-950 flex items-center justify-center">
                    {unread}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Bottom Footer & System Diagnostics */}
      <div className="flex flex-col gap-2 pt-3 border-t border-slate-800">
        <div className="flex items-center justify-between px-2.5 py-1.5 bg-slate-950 rounded text-[10px] font-mono-code text-slate-400 border border-slate-800">
          <div className="flex items-center gap-1.5 truncate">
            <span className="material-symbols-outlined text-[14px] text-slate-500">terminal</span>
            <span className="text-slate-300 font-semibold truncate">Data Engine</span>
          </div>
          <span className="text-sky-400 font-semibold shrink-0">v2.0</span>
        </div>

        {(() => {
          // Offline beats everything; then the panel's verdict; then the old latency reading.
          const look = !isBackendConnected ? { text: 'Offline', cls: 'text-amber-400', dot: 'bg-amber-400' }
            : health === 'stopped' ? { text: 'Part stopped', cls: 'text-rose-400', dot: 'bg-rose-500' }
            : health === 'warning' ? { text: 'Needs a look', cls: 'text-amber-400', dot: 'bg-amber-400' }
            : { text: latencyMs !== undefined ? `Nominal (${latencyMs}ms)` : 'Nominal', cls: 'text-emerald-400', dot: 'bg-emerald-400' };
          const body = (
            <>
              <div className="flex items-center gap-1.5 text-slate-400">
                <span className="relative flex h-2 w-2">
                  {health === 'stopped' && <span className={`absolute inline-flex h-full w-full rounded-full ${look.dot} opacity-70 animate-ping`} />}
                  <span className={`relative inline-flex h-2 w-2 rounded-full ${look.dot}`} />
                </span>
                <span>System Health</span>
              </div>
              <span className={`font-semibold ${look.cls}`}>{look.text}</span>
            </>
          );
          return showsHealth ? (
            <button onClick={openHealth} title="Open System health in Agent Quality"
              className="flex items-center justify-between px-2.5 py-1 text-[11px] font-mono-code rounded hover:bg-slate-800/60 cursor-pointer text-left">
              {body}
            </button>
          ) : (
            <div className="flex items-center justify-between px-2.5 py-1 text-[11px] font-mono-code">{body}</div>
          );
        })()}
      </div>
      </aside>
    </>
  );
};
