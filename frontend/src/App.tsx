import { useState, useEffect, useCallback, Suspense, lazy } from 'react';
import { Sidebar } from './components/Sidebar';
import { Header } from './components/Header';
import { useTheme } from './hooks/useTheme';
import type { NavTab } from './components/Header';
import { useAuth } from './hooks/useAuth';
import { canOpen, homeTab, isDemo, isReadOnly } from './utils/permissions';
import { LoginView } from './views/LoginView';
import { BackendSettingsModal } from './components/BackendSettingsModal';
import { ChangePasswordForm } from './components/ChangePasswordForm';
import { DishaChat } from './components/DishaChat';
import { fetchStats, fetchDiscoveryStatus, checkBackendHealth } from './api';
import type { NormalizedSystemStats, DiscoveryStatus, ApiError } from './types/api';

// ---------------------------------------------------------------------------
// Lazy-loaded views — each becomes its own chunk so the initial bundle only
// carries the dashboard. The remaining views are fetched on first navigation.
// ---------------------------------------------------------------------------
const DashboardView = lazy(() => import('./views/DashboardView').then(m => ({ default: m.DashboardView })));
const BusinessesView = lazy(() => import('./views/BusinessesView').then(m => ({ default: m.BusinessesView })));
const JobsView = lazy(() => import('./views/JobsView').then(m => ({ default: m.JobsView })));
const ConfigView = lazy(() => import('./views/ConfigView').then(m => ({ default: m.ConfigView })));
const ApprovalsView = lazy(() => import('./views/ApprovalsView').then(m => ({ default: m.ApprovalsView })));
const WhatsAppCampaignView = lazy(() => import('./views/WhatsAppCampaignView').then(m => ({ default: m.WhatsAppCampaignView })));
const WhatsAppTemplatesView = lazy(() => import('./views/WhatsAppTemplatesView').then(m => ({ default: m.WhatsAppTemplatesView })));
const TemplateStudioView = lazy(() => import('./views/TemplateStudioView').then(m => ({ default: m.TemplateStudioView })));
const CampaignInsightsView = lazy(() => import('./views/CampaignInsightsView').then(m => ({ default: m.CampaignInsightsView })));
const PartnersView = lazy(() => import('./views/PartnersView').then(m => ({ default: m.PartnersView })));
const DcDataView = lazy(() => import('./views/DcDataView').then(m => ({ default: m.DcDataView })));
const ApplicationsView = lazy(() => import('./views/ApplicationsView').then(m => ({ default: m.ApplicationsView })));
const DispositionsView = lazy(() => import('./views/DispositionsView').then(m => ({ default: m.DispositionsView })));
const AgentQualityView = lazy(() => import('./views/AgentQualityView').then(m => ({ default: m.AgentQualityView })));
const HarnessView = lazy(() => import('./views/HarnessView').then(m => ({ default: m.HarnessView })));
const InboxView = lazy(() => import('./views/InboxView').then(m => ({ default: m.InboxView })));
const WhatsAppHistoryView = lazy(() => import('./views/WhatsAppHistoryView').then(m => ({ default: m.WhatsAppHistoryView })));

export default function App() {
  const [activeTab, setActiveTab] = useState<NavTab>('dashboard');
  const [jobsFilter, setJobsFilter] = useState<string>('All');
  const [searchQuery, setSearchQuery] = useState<string>('');

  // Top-level backend telemetry state
  const [stats, setStats] = useState<NormalizedSystemStats | null>(null);
  const [discoveryStatus, setDiscoveryStatus] = useState<DiscoveryStatus | null>(null);
  const [loadingStats, setLoadingStats] = useState<boolean>(true);
  const [statsError, setStatsError] = useState<ApiError | null>(null);

  // Connection & Diagnostics
  const [isBackendConnected, setIsBackendConnected] = useState<boolean>(false);
  const [latencyMs, setLatencyMs] = useState<number | undefined>(undefined);
  const [isSyncing, setIsSyncing] = useState<boolean>(false);
  const { user, loading: authLoading, login, google, logout, signup } = useAuth();
  const [settingsOpen, setSettingsOpen] = useState<boolean>(false);
  const [changingPassword, setChangingPassword] = useState<boolean>(false);
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(false);
  const [chatOpen, setChatOpen] = useState<boolean>(false);
  const { theme, toggleTheme } = useTheme();

  // Synchronize hash with activeTab
  useEffect(() => {
    const handleHash = () => {
      let hash = window.location.hash.replace('#', '');
      // #inbox/919876543210 opens the inbox at that conversation.
      if (hash.startsWith('inbox/')) hash = 'inbox';
      // #applications/qualified opens the Qualified leads page inside Applications.
      if (hash.startsWith('applications/')) hash = 'applications';
      if (hash === 'inbox') hash = 'whatsapp-inbox';
      // Approval emails sent before this used #admin-approvals.
      if (hash === 'admin-approvals') hash = 'approvals';
      // 'approvals' is listed so the email link and a refresh land on the
      // queue; it still renders only for admins.
      if (['businesses', 'jobs', 'config', 'dashboard', 'whatsapp-campaign', 'whatsapp-templates', 'whatsapp-studio', 'whatsapp-history', 'whatsapp-insights', 'whatsapp-inbox', 'applications', 'dispositions', 'agent-quality', 'partners', 'approvals', 'dc-data', 'harness'].includes(hash)) {
        setActiveTab(hash as NavTab);
      }
    };
    handleHash();
    window.addEventListener('hashchange', handleHash);
    return () => window.removeEventListener('hashchange', handleHash);
  }, []);

  // Signed in with no page in the address: the person's own first tab (Kavya: Applications).
  useEffect(() => {
    if (user?.home_tab && !window.location.hash.replace('#', '')) setActiveTab(user.home_tab as NavTab);
  }, [user?.email, user?.home_tab]);

  const handleTabChange = (tab: NavTab, filter = 'All') => {
    setActiveTab(tab);
    // On a phone the drawer covers the page it just navigated to.
    setSidebarOpen(false);
    window.location.hash = tab;
    if (tab === 'jobs' && filter) {
      setJobsFilter(filter);
    }
  };

  const syncBackend = useCallback(async () => {
    setIsSyncing(true);
    try {
      const [healthRes, statsRes] = await Promise.all([
        checkBackendHealth().catch((e) => ({ status: 'error', latencyMs: e.latencyMs, err: e })),
        fetchStats().catch((e) => {
          setStatsError(e);
          return null;
        }),
      ]);

      if ('latencyMs' in healthRes && !('err' in healthRes)) {
        setIsBackendConnected(true);
        setLatencyMs(healthRes.latencyMs);
      } else {
        setIsBackendConnected(false);
      }

      if (statsRes) {
        setStats(statsRes);
        setStatsError(null);
        setIsBackendConnected(true);
      }

      // Fetch discovery status
      try {
        const disc = await fetchDiscoveryStatus();
        setDiscoveryStatus(disc);
      } catch {
        // Discovery status optional if backend has no active run
      }
    } catch (err: any) {
      setIsBackendConnected(false);
      setStatsError(err);
    } finally {
      setLoadingStats(false);
      setIsSyncing(false);
    }
  }, []);

  // Initial sync & periodic heartbeat (every 15s)
  useEffect(() => {
    syncBackend();
    const interval = setInterval(() => {
      syncBackend();
    }, 15000);
    return () => clearInterval(interval);
  }, [syncBackend]);

  // Until the session check answers, "signed out" and "not asked yet" look
  // the same, and showing the login screen in that gap would flash it at
  // someone who is already signed in.
  if (authLoading) {
    return (
      <div className="h-screen w-screen flex items-center justify-center bg-slate-950">
        <div className="w-8 h-8 border-3 border-sky-400 border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  if (!user) {
    return <LoginView onLogin={login} onSignup={signup} onGoogle={google} />;
  }

  // A tab the role may not open — reached by a typed address or a saved
  // link — falls back to the dashboard rather than showing a page of errors.
  const shownTab: NavTab = canOpen(user.role, activeTab, user.allowed_tabs) ? activeTab : homeTab(user.role, user.allowed_tabs, user.home_tab);
  const can = (tab: NavTab) => canOpen(user.role, tab, user.allowed_tabs);
  const readOnly = isReadOnly(user.role);

  return (
    <div className={`flex h-screen w-screen overflow-hidden bg-slate-950 text-slate-100 font-sans antialiased select-none ${readOnly ? 'read-only' : ''}`}>
      {/* Docked Navigation Sidebar (Fixed left, width 240px) */}
      <Sidebar
        activeTab={shownTab}
        role={user.role}
        allowedTabs={user.allowed_tabs}
        isAdmin={user?.role === 'admin'}
        onTabChange={(tab) => handleTabChange(tab)}
        isBackendConnected={isBackendConnected}
        latencyMs={latencyMs}
        onRefreshAll={syncBackend}
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
      />

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0 lg:pl-60 h-screen overflow-hidden">
        {/* Sticky Header */}
        <Header
          theme={theme}
          onToggleTheme={toggleTheme}
          activeTab={shownTab}
          isBackendConnected={isBackendConnected}
          latencyMs={latencyMs}
          onSyncBackend={syncBackend}
          isSyncing={isSyncing}
          onOpenSettings={() => setSettingsOpen(true)}
          onOpenMenu={() => setSidebarOpen(true)}
          user={user}
          onSignOut={logout}
          onChangePassword={() => setChangingPassword(true)}
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          chatOpen={chatOpen}
          onToggleChat={() => setChatOpen(o => !o)}
        />

        {/* The ticket stack that opened after every sign-in is gone (12 Dec 2026, Mansi): the tickets
            icon in the top bar counts and lists them (components/TicketsButton). */}

        {/* Dynamic Workspace Views */}
        <main className="flex-1 flex flex-col min-w-0 overflow-hidden relative">
          <Suspense fallback={
            <div className="flex-1 flex items-center justify-center">
              <div className="w-7 h-7 border-3 border-sky-400 border-t-transparent rounded-full animate-spin" />
            </div>
          }>
          {shownTab === 'dashboard' && (
            <DashboardView
              stats={stats}
              discoveryStatus={discoveryStatus}
              loading={loadingStats}
              error={statsError}
              onRefresh={syncBackend}
              onNavigate={handleTabChange}
            />
          )}

          {shownTab === 'businesses' && (
            <BusinessesView
              initialSearch={searchQuery}
              demo={isDemo(user.role)}
            />
          )}

          {shownTab === 'jobs' && (
            <JobsView
              stats={stats}
              initialFilter={jobsFilter}
              onRefreshStats={syncBackend}
            />
          )}

          {shownTab === 'config' && <ConfigView />}
          {shownTab === 'approvals' && user?.role === 'admin' && <ApprovalsView />}

          {shownTab === 'whatsapp-campaign' && <WhatsAppCampaignView />}

          {shownTab === 'whatsapp-templates' && <WhatsAppTemplatesView can={can} />}

          {shownTab === 'whatsapp-studio' && <TemplateStudioView can={can} />}

          {shownTab === 'whatsapp-inbox' && <InboxView readOnly={readOnly} scope={user.inbox_scope} isAdmin={user.role === 'admin'}
            canReviewUncertain={['admin', 'manager', 'operator'].includes(user.role) && can('whatsapp-inbox')} />}

          {shownTab === 'applications' && <ApplicationsView readOnly={readOnly} can={can} simple={!!user.simple_view} demo={isDemo(user.role)}
            canMask={user.role === 'admin' || user.role === 'manager'} />}
          {shownTab === 'dispositions' && <DispositionsView readOnly={readOnly} can={can} />}
          {shownTab === 'agent-quality' && <AgentQualityView can={can} isAdmin={user.role === 'admin'} canAudit={user.role === 'admin' || user.role === 'manager'} />}
          {shownTab === 'harness' && <HarnessView />}
          {shownTab === 'partners' && <PartnersView />}
          {shownTab === 'dc-data' && <DcDataView />}

          {shownTab === 'whatsapp-history' && <WhatsAppHistoryView can={can} />}

          {shownTab === 'whatsapp-insights' && <CampaignInsightsView can={can} />}
          </Suspense>
        </main>
      </div>

      {/* Backend API URL / Connection Diagnostics Modal */}
      {changingPassword && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
          <div className="w-full max-w-sm bg-slate-900 border border-slate-700 rounded-lg p-5 shadow-xl select-text">
            <h2 className="text-sm font-semibold text-slate-100 mb-3">Change your password</h2>
            <ChangePasswordForm
              email={user.email}
              onCancel={() => setChangingPassword(false)}
              onDone={message => {
                // The change ended every session, this one included, so the
                // sign-in page is where the new password is first used.
                setChangingPassword(false);
                window.alert(message);
                logout();
              }}
            />
          </div>
        </div>
      )}

      {/* Chat with DISHA: opened from its pill in the top bar (Header), floating under it. */}
      <DishaChat open={chatOpen} onOpenChange={setChatOpen} onNavigate={tab => handleTabChange(tab)} canOpen={can} />

      <BackendSettingsModal
        isOpen={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        onConfigChanged={syncBackend}
      />
    </div>
  );
}
