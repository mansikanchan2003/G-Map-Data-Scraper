import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  createCampaign, fetchAccounts, fetchCampaigns, fetchTemplates,
  type WhatsAppAccount, type WhatsAppCampaign, type WhatsAppTemplate,
} from '../api/whatsapp';
import { fetchDemoSummary, maskNumber, resetDemoChat, type DemoSummary } from '../api/demo';
import { formatDateTime } from '../utils/datetime';

// The number campaigns usually send from (as on the WhatsApp Campaign page).
const DEFAULT_SENDER_SUFFIX = '9911844469';

/** Blanks a template needs filled for the demo, {{name}} and {{link}} aside. */
const fieldsOf = (t?: WhatsAppTemplate): string[] => {
  if (!t) return [];
  const found = Array.from((t.body || '').matchAll(/\{\{\s*([a-zA-Z_][\w]*)\s*\}\}/g)).map(m => m[1]);
  return Array.from(new Set([...(t.sheet_variables || []), ...found])).filter(k => k !== 'name' && k !== 'link');
};

const STAGES: [keyof WhatsAppCampaign | 'sent', string, string][] = [
  ['sent', 'Sent', 'send'],
  ['delivered_count', 'Delivered', 'done_all'],
  ['read_count', 'Read', 'visibility'],
];

/**
 * The demo account's campaign page (12 Dec 2026): one button sends a campaign
 * to the demo phone, and to nobody else. The server enforces that whatever
 * this page sends (services/demo_account), and checks again before each message.
 */
export const DemoCampaignView: React.FC = () => {
  const [summary, setSummary] = useState<DemoSummary | null>(null);
  const [accounts, setAccounts] = useState<WhatsAppAccount[]>([]);
  const [templates, setTemplates] = useState<WhatsAppTemplate[]>([]);
  const [campaigns, setCampaigns] = useState<WhatsAppCampaign[]>([]);
  const [templateId, setTemplateId] = useState('');
  const [name, setName] = useState('');
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<'send' | 'reset' | null>(null);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);

  const loadCampaigns = useCallback(() => { fetchCampaigns().then(setCampaigns).catch(() => {}); }, []);

  useEffect(() => {
    fetchDemoSummary().then(setSummary).catch(e => setNote({ ok: false, text: e.message }));
    fetchAccounts().then(setAccounts).catch(() => {});
    fetchTemplates().then(ts => {
      const approved = ts.filter(t => (t.status || '').toUpperCase() === 'APPROVED');
      setTemplates(approved);
      if (approved[0]) setTemplateId(approved[0].template_id);
    }).catch(() => {});
    loadCampaigns();
    // Delivery and read ticks arrive by webhook: refresh while the demo runs.
    const t = setInterval(loadCampaigns, 5000);
    return () => clearInterval(t);
  }, [loadCampaigns]);

  const account = useMemo(() =>
    accounts.find(a => a.phone_number?.replace(/\D/g, '').endsWith(DEFAULT_SENDER_SUFFIX))
    || accounts.find(a => a.status === 'Connected') || accounts[0], [accounts]);
  const template = templates.find(t => t.template_id === templateId);
  const fields = fieldsOf(template);
  const missing = fields.filter(f => !(values[f] || '').trim());
  const canSend = !!summary?.can_send && !!account && !!template && missing.length === 0 && busy === null;

  const send = async () => {
    if (!canSend || !template || !account) return;
    setBusy('send'); setNote(null);
    try {
      const vars = Object.fromEntries(fields.map(f => [f, values[f].trim()]));
      await createCampaign({
        name: `Demo · ${template.name} · ${new Date().toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}`,
        template_id: template.template_id, account_id: account.account_id, data_source_type: 'upload',
        // The server replaces the number with the demo number whatever is sent here.
        contacts: [{ name: name.trim() || 'Demo', phone: summary?.demo_number, variables: fields.length ? vars : undefined }],
      });
      setNote({ ok: true, text: 'Sent. Watch the demo phone: the message arrives in a few seconds.' });
      loadCampaigns();
    } catch (e: any) {
      setNote({ ok: false, text: e.message || 'The demo campaign could not be sent.' });
    } finally {
      setBusy(null);
    }
  };

  const reset = async () => {
    setBusy('reset'); setNote(null);
    try {
      const r = await resetDemoChat();
      setNote(r.reset ? { ok: true, text: 'The demo chat starts from the beginning again. Earlier messages are kept.' }
        : { ok: false, text: r.reason || 'Nothing to reset.' });
    } catch (e: any) {
      setNote({ ok: false, text: e.message });
    } finally {
      setBusy(null);
    }
  };

  const digits = (summary?.demo_number || '').replace(/\D/g, '');
  const field = 'h-10 w-full px-3 rounded-lg border border-slate-700 bg-slate-950 text-sm text-slate-100 outline-none focus:border-sky-500';

  return (
    <div className="flex-1 p-4 lg:p-6 flex flex-col gap-6 overflow-y-auto bg-slate-950 text-slate-100 [&>*]:shrink-0">
      <section className="relative overflow-hidden rounded-2xl shadow-md text-white"
        style={{ background: 'linear-gradient(120deg, #0a3543 0%, #16435a 55%, #1d5a6e 100%)' }}>
        <span className="material-symbols-outlined absolute -right-8 -bottom-14 text-[220px] text-white/5 pointer-events-none select-none">campaign</span>
        <div className="relative p-6 flex flex-wrap items-center gap-5">
          <span className="h-14 w-14 rounded-2xl bg-white/10 ring-1 ring-white/20 flex items-center justify-center">
            <span className="material-symbols-outlined text-[30px]" style={{ color: '#f9ab10' }}>lock_person</span>
          </span>
          <div className="flex-1 min-w-[220px]">
            <div className="text-[11px] uppercase tracking-[0.14em] font-semibold" style={{ color: '#f9ab10' }}>Live demo campaign</div>
            <h1 className="text-2xl font-semibold mt-1">Sends to one number only</h1>
            <p className="text-sm text-white/70 mt-1">
              {summary?.can_send
                ? <>Every campaign from this account goes to <b className="text-white">{maskNumber(summary.demo_number)}</b> and can reach no other number.</>
                : 'No demo number is set on the server yet (DEMO_NUMBER), so nothing can be sent.'}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {digits && (
              <a href={`#inbox/${digits}`}
                className="h-10 px-4 rounded-lg text-[13px] font-semibold bg-white/10 hover:bg-white/20 ring-1 ring-white/20 inline-flex items-center gap-1.5">
                <span className="material-symbols-outlined text-[18px]">forum</span>Open the chat
              </a>
            )}
            <button onClick={reset} disabled={busy !== null}
              className="h-10 px-4 rounded-lg text-[13px] font-semibold bg-white/10 hover:bg-white/20 ring-1 ring-white/20 inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
              title="Start the demo chat's journey again for the next demo">
              <span className="material-symbols-outlined text-[18px]">restart_alt</span>Reset demo chat
            </button>
          </div>
        </div>
      </section>

      {note && (
        <div className={`p-3 rounded-xl border text-[12.5px] flex items-center justify-between gap-3 ${note.ok
          ? 'bg-emerald-950 border-emerald-800 text-emerald-200' : 'bg-rose-950 border-rose-800 text-rose-200'}`}>
          <span className="flex items-center gap-2">
            <span className="material-symbols-outlined text-[18px]">{note.ok ? 'check_circle' : 'error'}</span>{note.text}
          </span>
          <button onClick={() => setNote(null)} className="font-bold cursor-pointer opacity-70 hover:opacity-100">✕</button>
        </div>
      )}

      <section className="grid gap-5 lg:grid-cols-12">
        <div className="lg:col-span-7 rounded-2xl border border-slate-800 bg-slate-900 p-5 shadow-sm flex flex-col gap-4">
          <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
            <span className="h-8 w-8 rounded-lg bg-sky-950 text-sky-300 flex items-center justify-center">
              <span className="material-symbols-outlined text-[18px]">edit_note</span>
            </span>
            The first message
          </h3>
          <label className="block">
            <span className="text-[11px] font-semibold text-slate-400">Approved template</span>
            <select value={templateId} onChange={e => { setTemplateId(e.target.value); setValues({}); }} className={`${field} mt-1 cursor-pointer`}>
              {templates.length === 0 && <option value="">No approved template</option>}
              {templates.map(t => <option key={t.template_id} value={t.template_id}>{t.name}</option>)}
            </select>
          </label>
          <label className="block">
            <span className="text-[11px] font-semibold text-slate-400">Name in the message (optional)</span>
            <input value={name} onChange={e => setName(e.target.value)} placeholder="Demo" className={`${field} mt-1`} />
          </label>
          {fields.length > 0 && (
            <div className="grid gap-3 sm:grid-cols-2">
              {fields.map(f => (
                <label key={f} className="block">
                  <span className="text-[11px] font-semibold text-slate-400">{`{{${f}}}`}</span>
                  <input value={values[f] || ''} onChange={e => setValues(v => ({ ...v, [f]: e.target.value }))}
                    className={`${field} mt-1`} />
                </label>
              ))}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3 pt-1">
            <button onClick={send} disabled={!canSend}
              className="h-11 px-5 rounded-lg text-[14px] font-bold text-[#0a3543] inline-flex items-center gap-2 shadow-md hover:brightness-110 disabled:opacity-40 cursor-pointer"
              style={{ background: '#f9ab10' }}>
              <span className={`material-symbols-outlined text-[20px] ${busy === 'send' ? 'animate-spin' : ''}`}>{busy === 'send' ? 'progress_activity' : 'send'}</span>
              Send to the demo phone
            </button>
            {missing.length > 0 && <span className="text-[12px] text-amber-300">Fill {missing.map(m => `{{${m}}}`).join(', ')} first.</span>}
            {!account && <span className="text-[12px] text-amber-300">No WhatsApp account is connected.</span>}
          </div>
        </div>

        {/* The message as WhatsApp shows it. */}
        <div className="lg:col-span-5 rounded-2xl border border-slate-800 p-5 shadow-sm" style={{ background: '#0b141a' }}>
          <div className="text-[11px] uppercase tracking-[0.14em] font-semibold text-emerald-300/80 mb-3">Preview</div>
          <div className="max-w-[340px] rounded-lg rounded-tl-none px-3 py-2 text-[13px] leading-relaxed whitespace-pre-wrap text-[#e9edef] shadow"
            style={{ background: '#202c33' }}>
            {template
              ? (template.body || '').replace(/\{\{\s*(\w+)\s*\}\}/g, (_, k: string) =>
                k === 'name' ? (name.trim() || 'Demo') : k === 'link' ? 'https://…' : (values[k] || `{{${k}}}`))
              : 'Choose a template.'}
            {template?.footer && <div className="text-[11.5px] text-[#8696a0] mt-1.5">{template.footer}</div>}
          </div>
          {Array.isArray(template?.buttons) && template!.buttons.length > 0 && (
            <div className="max-w-[340px] mt-1 grid gap-1">
              {template!.buttons.map((b: any, i: number) => (
                <div key={i} className="rounded-lg py-1.5 text-center text-[13px] text-[#53bdeb]" style={{ background: '#202c33' }}>{b.text}</div>
              ))}
            </div>
          )}
        </div>
      </section>

      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5 shadow-sm">
        <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
          <span className="h-8 w-8 rounded-lg bg-violet-950 text-violet-300 flex items-center justify-center">
            <span className="material-symbols-outlined text-[18px]">history</span>
          </span>
          Demo campaigns
        </h3>
        {campaigns.length === 0 ? (
          <p className="text-[12.5px] text-slate-500 mt-3">None sent yet.</p>
        ) : (
          <ul className="mt-3 divide-y divide-slate-800">
            {campaigns.slice(0, 10).map(c => (
              <li key={c.campaign_id} className="py-3 flex flex-wrap items-center gap-3">
                <div className="flex-1 min-w-[200px]">
                  <div className="text-[13.5px] text-slate-200 font-medium truncate">{c.name}</div>
                  <div className="text-[11.5px] text-slate-500">{formatDateTime(c.created_at)} · {c.status}</div>
                </div>
                <div className="flex gap-1.5">
                  {STAGES.map(([key, label, icon]) => {
                    const value = key === 'sent' ? c.successful_count : Number(c[key] || 0);
                    return (
                      <span key={label} className={`inline-flex items-center gap-1 px-2 py-1 rounded-full text-[11.5px] font-semibold ${value > 0
                        ? 'bg-emerald-950 text-emerald-300 ring-1 ring-emerald-800' : 'bg-slate-800 text-slate-500'}`}>
                        <span className="material-symbols-outlined text-[14px]">{icon}</span>{label}
                      </span>
                    );
                  })}
                  {c.failed_count > 0 && (
                    <span className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-[11.5px] font-semibold bg-rose-950 text-rose-300 ring-1 ring-rose-800">
                      <span className="material-symbols-outlined text-[14px]">error</span>Failed
                    </span>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
};
