import React, { useEffect, useState } from 'react';
import {
  fetchRecordings, fetchRecordingsSummary, fetchTestRecordings, recordingAudioUrl, recordingsExportUrl,
  type CallRecording, type RecordingsSummary, type TestRecording,
} from '../api/inbox';

/**
 * Recordings of phone calls with one applicant, from the call-recorder app on
 * Kavya Ma'am's phone (11 Nov 2026): each call with its direction, time and
 * length, and a player. The header carries the totals and a zip of every
 * recording for Sumit's AI calling agent. Hidden for anyone who may not listen
 * (members), and when this person has no recordings.
 */

const Icon: React.FC<{ name: string; className?: string }> = ({ name, className = '' }) =>
  <span className={`material-symbols-outlined ${className}`} aria-hidden="true">{name}</span>;

const HERO = 'linear-gradient(120deg, #3b0764 0%, #6d28d9 55%, #8b5cf6 100%)';
const when = (iso: string | null) => iso
  ? new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })
  : 'Time not sent';
const length = (s: number | null) => (s == null ? '' : s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`);
const hours = (s: number) => (s < 3600 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} hr`);

const DIRECTION = {
  in: { label: 'Unhone call kiya', icon: 'call_received', chip: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' },
  out: { label: 'Humne call kiya', icon: 'call_made', chip: 'bg-sky-500/15 text-sky-300 border-sky-500/30' },
  none: { label: 'Call', icon: 'call', chip: 'bg-slate-500/15 text-slate-300 border-slate-500/30' },
} as const;

export const CallRecordingsCard: React.FC<{ phone: string; version?: string }> = ({ phone, version }) => {
  const [rows, setRows] = useState<CallRecording[] | null>(null);
  const [total, setTotal] = useState<RecordingsSummary | null>(null);

  useEffect(() => {
    let alive = true;
    fetchRecordings(phone).then(r => alive && setRows(r)).catch(() => alive && setRows([]));
    fetchRecordingsSummary().then(s => alive && setTotal(s)).catch(() => alive && setTotal(null));
    return () => { alive = false; };
  }, [phone, version]);

  // Members may not listen (the summary is refused for them); nothing to show without recordings.
  if (!rows || !rows.length || !total) return null;
  const seconds = rows.reduce((n, r) => n + (r.duration_seconds || 0), 0);

  return (
    <div className="rounded-xl overflow-hidden border border-slate-800 bg-slate-900 shadow-sm">
      <div className="px-4 py-3 text-white" style={{ background: HERO }}>
        <div className="flex items-center gap-2.5">
          <span className="h-8 w-8 rounded-lg bg-white/15 flex items-center justify-center shrink-0">
            <Icon name="graphic_eq" className="text-[19px]" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="text-[13px] font-semibold leading-tight">Call recordings</div>
            <div className="text-[11px] text-white/75">
              {rows.length} {rows.length === 1 ? 'call' : 'calls'}{seconds ? ` · ${length(seconds)}` : ''} · Kavya Ma'am ke phone se
            </div>
          </div>
          <a href={recordingsExportUrl()} download
             className="shrink-0 inline-flex items-center gap-1 rounded-full bg-white/15 hover:bg-white/25 px-2.5 py-1 text-[11px] font-semibold transition-colors"
             title={`All ${total.recordings} recordings (${hours(total.seconds)}, ${total.people} people) as one zip, for Sumit's AI calling agent`}>
            <Icon name="download" className="text-[15px]" /> Sabki zip
          </a>
        </div>
      </div>
      <ul className="divide-y divide-slate-800">
        {rows.map(r => {
          const d = DIRECTION[r.direction || 'none'];
          return (
            <li key={r.recording_id} className="px-4 py-3">
              <div className="flex items-center gap-2 text-[12px]">
                <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-semibold ${d.chip}`}>
                  <Icon name={d.icon} className="text-[14px]" /> {d.label}
                </span>
                <span className="text-slate-400">{when(r.started_at)}</span>
                {r.duration_seconds != null && <span className="ml-auto text-slate-300 font-semibold tabular-nums">{length(r.duration_seconds)}</span>}
              </div>
              <audio controls preload="none" src={recordingAudioUrl(r.recording_id)} className="mt-2 w-full h-9" />
              {r.outcome_note && (
                <div className="mt-2 flex items-start gap-1.5 rounded-lg border border-violet-500/30 bg-violet-500/10 px-2.5 py-1.5 text-[12px] text-violet-200">
                  <Icon name="swap_horiz" className="text-[16px] shrink-0 mt-px" />
                  <span><b>Disposition changed.</b> {r.outcome_note}</span>
                </div>
              )}
              {r.transcript ? (
                <details className="mt-2 group">
                  <summary className="cursor-pointer select-none text-[11px] font-semibold text-slate-400 hover:text-slate-200 inline-flex items-center gap-1">
                    <Icon name="notes" className="text-[14px]" /> Call ki baatein (likhit)
                  </summary>
                  <p className="mt-1.5 text-[12px] leading-relaxed text-slate-300 whitespace-pre-wrap">{r.transcript}</p>
                </details>
              ) : r.transcript_error ? (
                <div className="mt-1.5 text-[11px] text-slate-500">Could not write it out: {r.transcript_error}</div>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
};


const TEST_HERO = 'linear-gradient(120deg, #78350f 0%, #b45309 55%, #f59e0b 100%)';

/**
 * Calls with the team's own test phones (CALL_RECORDER_TEST_NUMBERS), to check the
 * call-recorder app before real use (19 Nov 2026). Their chats are not in the Inbox,
 * so they are listed on the Applications tab. Never in Sumit's zip. Hidden when
 * there are none, and for anyone who may not listen.
 */
export const TestRecordingsCard: React.FC = () => {
  const [rows, setRows] = useState<TestRecording[] | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let alive = true;
    fetchTestRecordings().then(r => alive && setRows(r)).catch(() => alive && setRows([]));
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);
  if (!rows || !rows.length) return null;
  const seconds = rows.reduce((n, r) => n + (r.duration_seconds || 0), 0);
  const phones = new Set(rows.map(r => r.phone_ends)).size;
  // Behind a button, the list in a popup (22 Dec 2026, the user): the players are drawn only when asked for.
  return (
    <>
      <button onClick={() => setOpen(true)}
        className="group flex-1 w-full text-left rounded-2xl overflow-hidden shadow-md transition-all hover:-translate-y-0.5 hover:shadow-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300"
        style={{ background: TEST_HERO }}>
        <div className="relative h-full px-5 py-3.5 flex items-center justify-between gap-3 text-white">
          <span className="material-symbols-outlined absolute -right-3 -bottom-8 text-[110px] text-white/10 pointer-events-none select-none">graphic_eq</span>
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="h-9 w-9 rounded-lg flex items-center justify-center bg-white/20 shrink-0 group-hover:scale-105 transition-transform">
              <Icon name="science" className="text-[20px]" />
            </span>
            <div className="min-w-0">
              <div className="text-[15px] font-semibold whitespace-nowrap">Test recordings
                <span className="ml-1.5 px-2 py-0.5 rounded-full bg-white/20 text-xs font-bold align-middle">{rows.length}</span></div>
              <div className="text-xs text-white/75 truncate">
                {seconds ? `${length(seconds)} · ` : ''}{phones} test {phones === 1 ? 'phone' : 'phones'} · click to listen
              </div>
            </div>
          </div>
          <span className="relative shrink-0 h-7 px-2.5 rounded-lg bg-white/15 group-hover:bg-white/25 hidden xl:flex items-center gap-1 text-[11.5px] font-semibold transition-colors">
            Open<Icon name="open_in_new" className="text-[15px]" /></span>
        </div>
      </button>
      {open && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-start justify-center p-3 sm:p-6 overflow-y-auto"
          onClick={() => setOpen(false)}>
          <div className="relative w-full max-w-3xl my-auto" onClick={e => e.stopPropagation()}>
            <button onClick={() => setOpen(false)} title="Close (Esc)"
              className="absolute top-3 right-3 z-10 h-8 w-8 rounded-full bg-white/15 hover:bg-white/25 text-white flex items-center justify-center">
              <Icon name="close" className="text-[18px]" /></button>
    <section className="rounded-xl overflow-hidden border border-slate-800 bg-slate-900 shadow-sm">
      <div className="px-4 py-3 pr-14 text-white" style={{ background: TEST_HERO }}>
        <div className="flex items-center gap-2.5">
          <span className="h-8 w-8 rounded-lg bg-white/15 flex items-center justify-center shrink-0">
            <Icon name="science" className="text-[19px]" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="text-[13px] font-semibold leading-tight">Test recordings</div>
            <div className="text-[11px] text-white/80">
              {rows.length} test {rows.length === 1 ? 'call' : 'calls'}{seconds ? ` · ${length(seconds)}` : ''} · team ke test phones se, Sumit ki zip mein nahi jaati
            </div>
          </div>
        </div>
      </div>
      <ul className="divide-y divide-slate-800 max-h-[70vh] overflow-y-auto">
        {rows.map(r => {
          const d = DIRECTION[r.direction || 'none'];
          return (
            <li key={r.recording_id} className="px-4 py-3">
              <div className="flex flex-wrap items-center gap-2 text-[12px]">
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/30 bg-amber-500/15 px-2 py-0.5 font-semibold text-amber-300">
                  <Icon name="smartphone" className="text-[14px]" /> ••{r.phone_ends}
                </span>
                <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-semibold ${d.chip}`}>
                  <Icon name={d.icon} className="text-[14px]" /> {d.label}
                </span>
                <span className="text-slate-400">{when(r.started_at || r.received_at)}</span>
                {r.duration_seconds != null && <span className="ml-auto text-slate-300 font-semibold tabular-nums">{length(r.duration_seconds)}</span>}
              </div>
              <audio controls preload="none" src={recordingAudioUrl(r.recording_id)} className="mt-2 w-full h-9" />
              {r.transcript && (
                <details className="mt-2">
                  <summary className="cursor-pointer select-none text-[11px] font-semibold text-slate-400 hover:text-slate-200 inline-flex items-center gap-1">
                    <Icon name="notes" className="text-[14px]" /> Call ki baatein (likhit)
                  </summary>
                  <p className="mt-1.5 text-[12px] leading-relaxed text-slate-300 whitespace-pre-wrap">{r.transcript}</p>
                </details>
              )}
            </li>
          );
        })}
      </ul>
    </section>
          </div>
        </div>
      )}
    </>
  );
};
