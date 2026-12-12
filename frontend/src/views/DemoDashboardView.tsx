import React, { useCallback, useEffect, useState } from 'react';
import type { NavTab } from '../components/Header';
import { JobDistributionDonut } from '../components/JobDistributionDonut';
import { ScaleBars } from '../components/ScaleBars';
import { fetchCampaigns, type WhatsAppCampaign } from '../api/whatsapp';
import { fetchDemoSummary, maskNumber, resetDemoChat, type DemoSummary } from '../api/demo';
import { formatDateTime } from '../utils/datetime';
import { tilt3d } from '../utils/tilt3d';

/**
 * The demo account's dashboard (12 Dec 2026). Built from the real dashboard's
 * own parts (the teal headline, the donut, the scale bars, the tiles and the
 * quick actions) with the demo's figures only: the messages DISHA has sent,
 * the leads estimated from them, and the demo campaigns. The estimate is
 * always labelled as one, so a client never takes it for a measured result.
 */
export const DemoDashboardView: React.FC<{ onNavigate: (tab: NavTab) => void }> = ({ onNavigate }) => {
  const [data, setData] = useState<DemoSummary | null>(null);
  const [campaigns, setCampaigns] = useState<WhatsAppCampaign[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [resetting, setResetting] = useState(false);

  const load = useCallback(() => {
    fetchDemoSummary().then(d => { setData(d); setError(null); }).catch(e => setError(e.message));
    fetchCampaigns().then(setCampaigns).catch(() => {});
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, [load]);

  const sent = data?.messages_sent ?? 0;
  const leads = data?.estimated_leads ?? 0;
  const rate = data?.lead_rate ?? 0.03;
  const pct = Math.round(rate * 1000) / 10;
  const n = (v: number) => v.toLocaleString('en-IN');
  const R = 46, C = 2 * Math.PI * R;
  // The ring shows the rate on a 0-10% scale, so 3% reads as a visible arc.
  const arc = Math.min(1, rate / 0.1);

  const demoSent = campaigns.reduce((a, c) => a + (c.successful_count || 0), 0);
  const demoRead = campaigns.reduce((a, c) => a + (c.read_count || 0), 0);
  const last = campaigns[0];
  const digits = (data?.demo_number || '').replace(/\D/g, '');

  const reset = async () => {
    setResetting(true);
    try {
      const r = await resetDemoChat();
      setActionMsg(r.reset ? 'The demo chat starts from the beginning again. Earlier messages are kept.' : (r.reason || 'Nothing to reset.'));
    } catch (e: any) {
      setActionMsg(e.message);
    } finally {
      setResetting(false);
    }
  };

  return (
    <div className="flex-1 p-4 lg:p-6 flex flex-col gap-6 overflow-y-auto select-none bg-slate-950 text-slate-100 [&>*]:shrink-0">
      {/* The headline, as on the real dashboard. */}
      <section {...tilt3d(1.2)} className="card-3d relative overflow-hidden rounded-2xl text-white"
        style={{ background: 'linear-gradient(120deg, #0a3543 0%, #16435a 55%, #1d5a6e 100%)' }}>
        <span className="material-symbols-outlined absolute -right-10 -bottom-16 text-[260px] text-white/5 pointer-events-none select-none">forum</span>
        <div className="relative p-6 flex flex-wrap items-center gap-6">
          <div className="relative h-[124px] w-[124px] shrink-0">
            <svg viewBox="0 0 110 110" className="h-full w-full -rotate-90" aria-hidden="true">
              <circle cx="55" cy="55" r={R} fill="none" stroke="rgba(255,255,255,0.14)" strokeWidth="10" />
              <circle cx="55" cy="55" r={R} fill="none" stroke="#f9ab10" strokeWidth="10" strokeLinecap="round"
                strokeDasharray={`${arc * C} ${C}`} className="transition-all duration-700" />
            </svg>
            <div className="absolute inset-0 flex flex-col items-center justify-center">
              <span className="text-[28px] font-bold tabular-nums leading-none">~{pct}%</span>
              <span className="text-[11px] text-white/70 mt-0.5">est. lead rate</span>
            </div>
          </div>
          <div className="flex-1 min-w-[240px]">
            <div className="text-[11px] uppercase tracking-[0.14em] font-semibold flex flex-wrap items-center gap-2" style={{ color: '#f9ab10' }}>
              WhatsApp outreach
              <span className={`normal-case tracking-normal inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[11px] font-semibold ${data?.can_send ? 'bg-emerald-400/20 text-emerald-200' : 'bg-white/10 text-white/80'}`}>
                <span className={`h-1.5 w-1.5 rounded-full ${data?.can_send ? 'bg-emerald-300 animate-pulse' : 'bg-white/50'}`} />
                {data?.can_send ? `Demo number ready · ${maskNumber(data.demo_number)}` : 'No demo number set'}
              </span>
            </div>
            <div className="mt-1 flex items-baseline flex-wrap gap-x-3">
              <span className="text-4xl sm:text-5xl font-semibold tabular-nums">{data ? n(sent) : '—'}</span>
              <span className="text-sm text-white/75">messages sent · <b className="text-white">~{n(leads)}</b> estimated leads</span>
            </div>
            <p className="text-sm text-white/70 mt-1">
              Estimated at about {pct}% of messages sent, a common rule of thumb for WhatsApp outreach to small businesses (2–5%).
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button onClick={() => onNavigate('whatsapp-campaign')}
              className="h-10 px-4 rounded-lg text-[13px] font-bold text-[#0a3543] inline-flex items-center gap-1.5 shadow-md hover:brightness-110 cursor-pointer"
              style={{ background: '#f9ab10' }}>
              <span className="material-symbols-outlined text-[18px]">play_arrow</span>Run the demo campaign
            </button>
            <button onClick={() => onNavigate('whatsapp-history')}
              className="h-10 px-4 rounded-lg text-[13px] font-semibold bg-white/10 hover:bg-white/20 ring-1 ring-white/20 inline-flex items-center gap-1.5 cursor-pointer">
              <span className="material-symbols-outlined text-[18px]">history</span>Campaign History
            </button>
          </div>
        </div>
        <div className="relative grid grid-cols-2 lg:grid-cols-4 gap-3 px-6 pb-6">
          {([
            ['sent', 'Messages sent', sent, 'send', '#7dd3fc', 1, 'whatsapp-history'],
            ['leads', 'Estimated leads', leads, 'trending_up', '#f9ab10', sent ? leads / sent : 0, null],
            ['demo', 'Demo messages sent', demoSent, 'smartphone', '#6ee7b7', demoSent ? 1 : 0, 'whatsapp-history'],
            ['read', 'Demo messages read', demoRead, 'done_all', '#c4b5fd', demoSent ? demoRead / demoSent : 0, 'whatsapp-history'],
          ] as const).map(([key, label, value, icon, colour, share, tab]) => (
            <button key={key} onClick={() => tab && onNavigate(tab)} {...tilt3d(6)}
              className={`card-3d-sm card-3d-glass text-left rounded-xl px-4 py-3 bg-white/10 ${tab ? 'hover:bg-white/15 cursor-pointer' : 'cursor-default'}`}>
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-white/75 text-[12px]">
                  <span className="material-symbols-outlined text-[16px]" style={{ color: colour }}>{icon}</span>{label}
                </span>
                {key === 'leads'
                  ? <span className="text-[10.5px] font-bold uppercase tracking-wide px-1.5 py-0.5 rounded bg-amber-400/20 text-amber-200">Estimated</span>
                  : <span className="text-[11.5px] tabular-nums text-white/60">{Math.round(share * 100)}%</span>}
              </div>
              <div className="text-2xl font-semibold tabular-nums mt-1">{key === 'leads' ? `~${n(value)}` : n(value)}</div>
              <div className="h-1.5 rounded-full bg-white/10 mt-2 overflow-hidden">
                <div className="h-full rounded-full" style={{ width: `${Math.max(share, value ? 0.02 : 0) * 100}%`, background: colour }} />
              </div>
            </button>
          ))}
        </div>
      </section>

      {actionMsg && (
        <div className="p-3 rounded-xl bg-sky-950 border border-sky-800 text-[12.5px] text-sky-300 flex items-center justify-between gap-3">
          <span className="flex items-center gap-2"><span className="material-symbols-outlined text-[18px]">info</span>{actionMsg}</span>
          <button onClick={() => setActionMsg(null)} className="text-sky-400 hover:text-sky-200 font-bold cursor-pointer">✕</button>
        </div>
      )}

      {error && (
        <div className="p-4 rounded-xl bg-rose-950 border border-rose-800 text-rose-200 space-y-2">
          <div className="flex items-center gap-2 font-semibold text-sm">
            <span className="material-symbols-outlined text-rose-400 text-[18px]">error</span>
            <span>Could not load the dashboard figures</span>
          </div>
          <p className="text-xs text-rose-300">{error}</p>
          <button onClick={load}
            className="px-3 py-1.5 rounded-lg bg-slate-900 border border-rose-700 hover:bg-slate-800 text-rose-300 text-xs font-semibold cursor-pointer">
            Try again
          </button>
        </div>
      )}

      {/* Messages to estimated leads beside the size of the outreach, as the real one's jobs and search. */}
      <section className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
        <div {...tilt3d(2)} className="card-3d lg:col-span-8 rounded-2xl border border-slate-800 bg-slate-900 p-5 flex flex-col gap-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
              <span className="h-8 w-8 rounded-lg bg-sky-950 text-sky-300 flex items-center justify-center"><span className="material-symbols-outlined text-[18px]">donut_large</span></span>
              From messages to leads
            </h3>
            <span className="text-[11.5px] text-slate-500">{n(sent)} messages · leads are estimated</span>
          </div>
          <JobDistributionDonut
            total={Math.max(1, sent)}
            heroValue={`~${pct}%`}
            heroLabel="Estimated leads"
            unit="messages"
            slices={[
              { key: 'leads', label: 'Estimated leads', value: leads, colorVar: '--chart-good' },
              { key: 'rest', label: 'Other messages', value: Math.max(0, sent - leads), colorVar: '--chart-muted' },
            ]}
          />
        </div>

        <div {...tilt3d(3)} className="card-3d lg:col-span-4 rounded-2xl border border-slate-800 bg-slate-900 p-5 flex flex-col gap-4">
          <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
            <span className="h-8 w-8 rounded-lg bg-violet-950 text-violet-300 flex items-center justify-center"><span className="material-symbols-outlined text-[18px]">grid_view</span></span>
            Size of the outreach
          </h3>
          <ScaleBars
            groups={[
              {
                title: 'WhatsApp',
                bars: [
                  { key: 'sent', label: 'Messages sent', value: sent, note: 'campaign messages' },
                  { key: 'leads', label: 'Estimated leads', value: leads, note: `~${pct}% · estimated` },
                ],
              },
              {
                title: 'Live demo',
                bars: [
                  { key: 'campaigns', label: 'Demo campaigns', value: campaigns.length, note: 'to the demo number',
                    onClick: () => onNavigate('whatsapp-history') },
                  { key: 'read', label: 'Demo messages read', value: demoRead, note: `${n(demoSent)} sent` },
                ],
              },
            ]}
          />
        </div>
      </section>

      {/* The last demo campaign, as the real one's last batch. */}
      <section className="card-3d rounded-2xl border border-slate-800 bg-slate-900 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
            <span className="h-8 w-8 rounded-lg bg-emerald-950 text-emerald-300 flex items-center justify-center"><span className="material-symbols-outlined text-[18px]">alt_route</span></span>
            Last demo campaign
          </h3>
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11.5px] font-semibold ${last?.status === 'RUNNING' ? 'bg-emerald-950 text-emerald-300' : 'bg-slate-800 text-slate-300'}`}>
            <span className={`h-1.5 w-1.5 rounded-full ${last?.status === 'RUNNING' ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'}`} />
            {last ? last.status.charAt(0) + last.status.slice(1).toLowerCase() : 'Nothing sent yet'}
          </span>
        </div>
        <div className="grid gap-3 grid-cols-2 lg:grid-cols-4">
          <div {...tilt3d(6)} className="card-3d-sm rounded-xl border border-slate-800 bg-slate-950 p-4">
            <div className="flex items-center gap-1.5 text-[11.5px] text-slate-400"><span className="material-symbols-outlined text-[16px] text-sky-400">schedule</span>Started</div>
            <div className="text-[14px] font-semibold text-slate-100 mt-1.5">{last?.started_at || last?.created_at ? formatDateTime((last.started_at || last.created_at)!) : '—'}</div>
          </div>
          <div {...tilt3d(6)} className="card-3d-sm rounded-xl border border-slate-800 bg-slate-950 p-4">
            <div className="flex items-center gap-1.5 text-[11.5px] text-slate-400"><span className="material-symbols-outlined text-[16px] text-emerald-400">send</span>Sent</div>
            <div className="text-2xl font-bold tabular-nums text-slate-100 mt-1">
              {last?.successful_count ?? 0}<span className="text-sm font-normal text-slate-500"> / {last?.total_contacts ?? 0}</span>
              {!!last?.failed_count && <span className="ml-2 text-[12px] font-semibold text-rose-400">{last.failed_count} failed</span>}
            </div>
          </div>
          <div {...tilt3d(6)} className="card-3d-sm rounded-xl border border-slate-800 bg-slate-950 p-4">
            <div className="flex items-center gap-1.5 text-[11.5px] text-slate-400"><span className="material-symbols-outlined text-[16px] text-emerald-400">done_all</span>Delivered · read</div>
            <div className="text-2xl font-bold tabular-nums text-emerald-400 mt-1">{last?.delivered_count ?? 0} · {last?.read_count ?? 0}</div>
            <div className="text-[11.5px] text-slate-500 mt-0.5">as WhatsApp reports them</div>
          </div>
          <div {...tilt3d(6)} className="card-3d-sm rounded-xl border border-slate-800 bg-slate-950 p-4">
            <div className="flex items-center gap-1.5 text-[11.5px] text-slate-400"><span className="material-symbols-outlined text-[16px] text-amber-400">touch_app</span>Replies & taps</div>
            <div className="text-2xl font-bold tabular-nums text-amber-400 mt-1">{(last?.button_click_count ?? 0) + (last?.unique_visits ?? 0)}</div>
            <div className="text-[11.5px] text-slate-500 mt-0.5">button taps and link visits</div>
          </div>
        </div>
      </section>

      <section className="card-3d rounded-2xl border border-slate-800 bg-slate-900 p-5 flex flex-col gap-4">
        <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
          <span className="h-8 w-8 rounded-lg bg-amber-950 text-amber-300 flex items-center justify-center"><span className="material-symbols-outlined text-[18px]">bolt</span></span>
          Quick actions
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {([
            { key: 'run', icon: 'play_circle', tint: 'bg-sky-950 text-sky-300', title: 'Run the demo campaign', sub: 'To the demo number only',
              onClick: () => onNavigate('whatsapp-campaign'), disabled: false },
            { key: 'chat', icon: 'forum', tint: 'bg-emerald-950 text-emerald-300', title: 'Open the demo chat', sub: 'Replies, qualification, handover',
              onClick: () => { window.location.hash = digits ? `inbox/${digits}` : 'whatsapp-inbox'; }, disabled: false },
            { key: 'history', icon: 'history', tint: 'bg-violet-950 text-violet-300', title: 'Campaign History', sub: `${n(campaigns.length)} demo campaigns`,
              onClick: () => onNavigate('whatsapp-history'), disabled: false },
            { key: 'reset', icon: 'restart_alt', tint: 'bg-amber-950 text-amber-300', title: 'Reset demo chat', sub: 'Start the journey again',
              onClick: reset, disabled: resetting },
          ]).map(a => (
            <button key={a.key} onClick={a.onClick} disabled={a.disabled}
              {...tilt3d(6)}
              className="card-3d-sm group flex items-center gap-3 text-left rounded-xl border border-slate-800 bg-slate-950 px-3.5 py-3 hover:border-slate-700 disabled:opacity-50 cursor-pointer disabled:cursor-not-allowed">
              <span className={`h-10 w-10 rounded-xl flex items-center justify-center shrink-0 ${a.tint}`}>
                <span className="material-symbols-outlined text-[20px]">{a.icon}</span>
              </span>
              <span className="min-w-0 flex-1">
                <span className="block text-[13px] font-semibold text-slate-100">{a.title}</span>
                <span className="block text-[11.5px] text-slate-500 truncate">{a.sub}</span>
              </span>
              <span className="material-symbols-outlined text-[18px] text-slate-600 group-hover:text-slate-300 transition">chevron_right</span>
            </button>
          ))}
        </div>
      </section>

      <footer className="pt-4 pb-1 border-t border-slate-800 flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-[11.5px] text-slate-500 text-center">
        <span>© {new Date().getFullYear()} Eko Bharat Ventures Private Limited. All rights reserved.</span>
        <span className="hidden sm:inline">·</span>
        <span>Eko™ is a trademark of Eko Bharat Ventures Private Limited.</span>
      </footer>
    </div>
  );
};
