import React, { useEffect, useState } from 'react';
import { addSbiBranches, fetchBranchPins, type BranchPin, type BranchesAdded, type SbiBranch } from '../api';

// The bank's sheets name their columns in many ways: each field and the headers it may come under,
// compared as letters only, lower case.
const HEADERS: Record<keyof SbiBranch, string[]> = {
  branch_code: ['branchcode', 'brcode', 'branchcd', 'code', 'brcd', 'solid'],
  branch_name: ['branchname', 'brname', 'name', 'branch'],
  pincode: ['pincode', 'pin', 'postalcode', 'branchpincode', 'pinno'],
  ifsc: ['ifsc', 'ifsccode'],
  town: ['town', 'city', 'centre', 'center', 'place', 'location'],
  district: ['district', 'dist'],
  state: ['state'],
  tehsil: ['tehsil', 'taluka', 'block'],
  address: ['address', 'branchaddress'],
  circle: ['circle', 'lho'],
  network: ['network', 'nw'],
  module: ['module', 'ao', 'administrativeoffice'],
  region: ['region', 'rbo'],
  note: ['note', 'remarks', 'remark'],
};
const LIMIT: Partial<Record<keyof SbiBranch, number>> = { branch_code: 10, branch_name: 120, ifsc: 11, town: 120, district: 100,
  state: 100, tehsil: 100, address: 300, circle: 60, network: 20, module: 60, region: 20, note: 300 };
const letters = (s: string) => s.toLowerCase().replace(/[^a-z]/g, '');

type Parsed = { rows: SbiBranch[]; skipped: { line: number; why: string }[]; missing: string[]; file: string };

function parseRows(table: Record<string, unknown>[], file: string): Parsed {
  const headers = Object.keys(table[0] || {});
  const column: Partial<Record<keyof SbiBranch, string>> = {};
  (Object.keys(HEADERS) as (keyof SbiBranch)[]).forEach(field => {
    const hit = headers.find(h => HEADERS[field].includes(letters(h)) && !Object.values(column).includes(h));
    if (hit) column[field] = hit;
  });
  const missing = (['branch_code', 'branch_name', 'pincode'] as const).filter(f => !column[f]);
  const rows: SbiBranch[] = [];
  const skipped: Parsed['skipped'] = [];
  if (missing.length) return { rows, skipped, missing: missing as string[], file };
  table.forEach((raw, i) => {
    const get = (f: keyof SbiBranch) => {
      const v = column[f] ? String(raw[column[f] as string] ?? '').trim() : '';
      return v ? v.slice(0, LIMIT[f] ?? 300) : '';
    };
    const code = get('branch_code').replace(/\.0$/, '');
    const pin = get('pincode').replace(/\D/g, '');
    if (!code && !pin && !get('branch_name')) return;           // an empty line
    if (!code) return skipped.push({ line: i + 2, why: 'no branch code' });
    if (!get('branch_name')) return skipped.push({ line: i + 2, why: `branch ${code}: no name` });
    if (!/^\d{6}$/.test(pin)) return skipped.push({ line: i + 2, why: `branch ${code}: PIN "${get('pincode')}" is not 6 digits` });
    const row: SbiBranch = { branch_code: code, branch_name: get('branch_name'), pincode: pin };
    (Object.keys(HEADERS) as (keyof SbiBranch)[]).forEach(f => {
      if (!['branch_code', 'branch_name', 'pincode'].includes(f) && get(f)) (row as any)[f] = f === 'ifsc' ? get(f).toUpperCase() : get(f);
    });
    rows.push(row);
  });
  return { rows, skipped, missing: [], file };
}

/** Add branches from the bank's sheet: read here, checked, shown, and saved only when asked. */
const AddBranches: React.FC<{ onAdded: () => void }> = ({ onAdded }) => {
  const [open, setOpen] = useState(false);
  const [parsed, setParsed] = useState<Parsed | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<BranchesAdded | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reset = () => { setParsed(null); setResult(null); setError(null); };
  const read = async (file: File) => {
    reset();
    try {
      const XLSX = await import('xlsx');
      const book = XLSX.read(await file.arrayBuffer(), { type: 'array' });
      const sheet = book.Sheets[book.SheetNames[0]];
      const table = XLSX.utils.sheet_to_json<Record<string, unknown>>(sheet, { defval: '', raw: false });
      if (!table.length) { setError('The sheet has no rows.'); return; }
      setParsed(parseRows(table, file.name));
    } catch {
      setError('This file could not be read. Use .xlsx, .xls or .csv.');
    }
  };
  const save = async () => {
    if (!parsed?.rows.length) return;
    setBusy(true); setError(null);
    try {
      const total: BranchesAdded = { branches_saved: 0, pins_created: [], jobs: { created: 0, existing: 0 }, problems: [] };
      for (let i = 0; i < parsed.rows.length; i += 500) {
        const r = await addSbiBranches(parsed.rows.slice(i, i + 500));
        total.branches_saved += r.branches_saved;
        total.pins_created.push(...r.pins_created);
        total.jobs.created += r.jobs.created; total.jobs.existing += r.jobs.existing;
        total.problems.push(...r.problems);
      }
      setResult(total); setParsed(null); onAdded();
    } catch (e: any) {
      setError(e?.message || 'The branches could not be saved.');
    } finally { setBusy(false); }
  };

  const states = parsed ? Array.from(new Set(parsed.rows.map(r => r.state).filter(Boolean))) : [];
  const pins = parsed ? new Set(parsed.rows.map(r => r.pincode)).size : 0;

  return (
    <>
      <button onClick={() => { reset(); setOpen(true); }}
        className="h-7 px-2.5 rounded text-[11px] font-semibold flex items-center gap-1 bg-amber-500/90 hover:bg-amber-400 text-slate-950">
        <span className="material-symbols-outlined text-[15px]">upload_file</span>Add branches from a sheet
      </button>
      {open && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-start justify-center p-4 sm:p-10 overflow-y-auto"
             onClick={() => !busy && setOpen(false)} role="dialog" aria-modal="true" aria-label="Add SBI branches">
          <div className="w-full max-w-2xl rounded-2xl border border-amber-700/50 bg-slate-950 shadow-2xl overflow-hidden" onClick={e => e.stopPropagation()}>
            <div className="relative px-5 py-4 text-white" style={{ background: 'linear-gradient(120deg,#5b3a06 0%,#a16207 60%,#ca8a04 100%)' }}>
              <span className="material-symbols-outlined absolute -right-4 -bottom-8 text-[120px] text-white/10 pointer-events-none">account_balance</span>
              <div className="text-[11px] uppercase tracking-[0.14em] font-semibold text-white/75">SBI branches</div>
              <div className="text-lg font-semibold">Add branches from the bank's sheet</div>
              <div className="text-[12px] text-white/80 mt-0.5">Each branch's PIN is scraped, and qualified leads within 50 km get the branch.</div>
            </div>
            <div className="p-5 space-y-4 text-sm text-slate-300">
              <label className="block rounded-xl border-2 border-dashed border-slate-700 hover:border-amber-500/70 bg-slate-900/60 p-5 text-center cursor-pointer">
                <span className="material-symbols-outlined text-[32px] text-amber-400">table_view</span>
                <div className="mt-1 font-semibold text-slate-100">Choose a sheet (.xlsx, .xls, .csv)</div>
                <div className="text-[12px] text-slate-500 mt-1">Needs columns for branch code, branch name and PIN code; IFSC, town, district, state, circle and module are kept too.</div>
                <input type="file" accept=".xlsx,.xls,.csv" className="hidden" onChange={e => e.target.files?.[0] && read(e.target.files[0])} />
              </label>

              {parsed && parsed.missing.length > 0 && (
                <div className="rounded-lg border border-rose-800/60 bg-rose-950/30 p-3 text-rose-200 text-[13px]">
                  {parsed.file}: no column for {parsed.missing.map(m => m.replace('_', ' ')).join(', ')}. Rename the column in the sheet and choose it again.
                </div>
              )}
              {parsed && !parsed.missing.length && (
                <div className="space-y-3">
                  <div className="grid grid-cols-3 gap-2">
                    {[{ n: parsed.rows.length, l: 'branches ready' }, { n: pins, l: 'PIN codes' }, { n: parsed.skipped.length, l: 'rows skipped' }].map(x => (
                      <div key={x.l} className="rounded-lg bg-slate-900 border border-slate-800 p-3">
                        <div className={`text-2xl font-bold tabular-nums ${x.l === 'rows skipped' && x.n ? 'text-amber-300' : 'text-slate-100'}`}>{x.n}</div>
                        <div className="text-[11px] text-slate-500">{x.l}</div>
                      </div>
                    ))}
                  </div>
                  {states.length > 0 && <div className="text-[12px] text-slate-400">States: {states.join(', ')}</div>}
                  <div className="max-h-48 overflow-auto rounded-lg border border-slate-800">
                    <table className="w-full text-[11.5px] font-mono-code">
                      <thead className="bg-slate-900 text-slate-500 sticky top-0"><tr><th className="px-2 py-1 text-left">Code</th><th className="px-2 py-1 text-left">Name</th><th className="px-2 py-1 text-left">PIN</th><th className="px-2 py-1 text-left">District</th><th className="px-2 py-1 text-left">State</th></tr></thead>
                      <tbody className="divide-y divide-slate-800">
                        {parsed.rows.slice(0, 50).map(r => (
                          <tr key={r.branch_code + r.pincode}><td className="px-2 py-1 text-sky-300">{r.branch_code}</td><td className="px-2 py-1">{r.branch_name}</td><td className="px-2 py-1 text-amber-300">{r.pincode}</td><td className="px-2 py-1">{r.district || '—'}</td><td className="px-2 py-1">{r.state || '—'}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {parsed.rows.length > 50 && <div className="text-[11px] text-slate-500">First 50 of {parsed.rows.length} shown.</div>}
                  {parsed.skipped.length > 0 && (
                    <details className="text-[12px] text-amber-200/90">
                      <summary className="cursor-pointer">Why {parsed.skipped.length} row{parsed.skipped.length === 1 ? ' was' : 's were'} skipped</summary>
                      <ul className="mt-1 space-y-0.5 max-h-32 overflow-auto">{parsed.skipped.slice(0, 100).map(s => <li key={s.line}>Line {s.line}: {s.why}</li>)}</ul>
                    </details>
                  )}
                </div>
              )}

              {result && (
                <div className="rounded-lg border border-emerald-800/60 bg-emerald-950/30 p-3 text-[13px] text-emerald-200 space-y-1">
                  <div><b>{result.branches_saved}</b> branches saved · <b>{result.pins_created.length}</b> new PIN codes · <b>{result.jobs.created}</b> scraping jobs made</div>
                  {result.problems.length > 0 && (
                    <div className="text-amber-200">{result.problems.length} PIN{result.problems.length === 1 ? '' : 's'} could not be placed on the map, so no jobs were made for {result.problems.length === 1 ? 'it' : 'them'}: {result.problems.slice(0, 10).map(p => p.pincode).join(', ')}</div>
                  )}
                </div>
              )}
              {error && <div className="text-rose-300 text-[13px]">{error}</div>}

              <div className="flex justify-end gap-2 pt-1">
                <button onClick={() => setOpen(false)} disabled={busy} className="h-8 px-3 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs">{result ? 'Done' : 'Cancel'}</button>
                {parsed && parsed.rows.length > 0 && (
                  <button onClick={save} disabled={busy} className="h-8 px-3 rounded bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-semibold disabled:opacity-60">
                    {busy ? 'Saving…' : `Save ${parsed.rows.length} branches`}
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
};

/**
 * PINs targeted because SBI branches there want CSP operators, each with the
 * branches it serves. They are scraped like every other PIN; this section
 * only keeps them, and their branch codes, in view.
 */
export const BranchPinsPanel: React.FC<{ refreshKey?: number }> = ({ refreshKey }) => {
  const [pins, setPins] = useState<BranchPin[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [added, setAdded] = useState(0);

  useEffect(() => {
    fetchBranchPins()
      .then(setPins)
      .catch((err: any) => setError(err?.message || 'Could not load the SBI branch PINs'));
  }, [refreshKey, added]);

  const branchCount = (pins || []).reduce((n, p) => n + p.branches.length, 0);

  return (
    <div className="shrink-0 mx-4 lg:mx-6 mt-4 bg-slate-900 border border-amber-800/70 rounded shadow-sm overflow-hidden">
      <div className="p-3 bg-slate-950 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="material-symbols-outlined text-amber-400 text-[18px]">account_balance</span>
          <h2 className="text-xs font-mono-code font-bold uppercase text-slate-200">
            SBI Branch PINs {pins ? `(${pins.length} PINs · ${branchCount} branches)` : ''}
          </h2>
        </div>
        <div className="flex items-center gap-3">
          <span className="text-[11px] text-slate-400 hidden md:inline">
            PIN codes of SBI branches looking for CSP operators · scraped like every other PIN
          </span>
          <AddBranches onAdded={() => setAdded(n => n + 1)} />
        </div>
      </div>

      {error ? (
        <div className="p-4 text-xs text-rose-300">{error}</div>
      ) : pins === null ? (
        <div className="p-6 text-center text-xs text-slate-500">Loading SBI branch PINs...</div>
      ) : pins.length === 0 ? (
        <div className="p-6 text-center text-xs text-slate-500">No branches yet. Add the bank's list from a sheet.</div>
      ) : (
        <div className="overflow-auto max-h-[420px]">
          <table className="w-full text-left border-collapse select-text text-xs font-mono-code">
            <thead className="sticky top-0 bg-slate-950/90 border-b border-slate-800 text-[10px] text-slate-400 uppercase font-bold">
              <tr className="h-8">
                <th className="px-3 border-r border-slate-800">PIN Code</th>
                <th className="px-3 border-r border-slate-800">Town</th>
                <th className="px-3 border-r border-slate-800">District</th>
                <th className="px-3 border-r border-slate-800">State</th>
                <th className="px-3 border-r border-slate-800">Branch Code</th>
                <th className="px-3 border-r border-slate-800">Branch Name</th>
                <th className="px-3 border-r border-slate-800">IFSC</th>
                <th className="px-3 border-r border-slate-800">SBI Module</th>
                <th className="px-3">Scraping</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {pins.map(pin => {
                const loc = pin.location;
                const done = pin.jobs.completed;
                return (
                  <tr key={pin.pincode} className="hover:bg-slate-800/50 align-top">
                    <td className="px-3 py-2 border-r border-slate-800 font-semibold text-amber-300">{pin.pincode}</td>
                    <td className="px-3 py-2 border-r border-slate-800 text-slate-300">
                      {loc?.anchor_name || pin.branches[0]?.town || '—'}
                    </td>
                    <td className="px-3 py-2 border-r border-slate-800 text-slate-300">
                      {loc?.district || pin.branches[0]?.district || '—'}
                    </td>
                    <td className="px-3 py-2 border-r border-slate-800 text-slate-300">
                      {loc?.state || pin.branches[0]?.state || '—'}
                    </td>
                    {/* A PIN can be served by several branches: one line each. */}
                    <td className="px-3 py-2 border-r border-slate-800 text-sky-300">
                      {pin.branches.map(b => <div key={b.branch_code}>{b.branch_code}</div>)}
                    </td>
                    <td className="px-3 py-2 border-r border-slate-800 text-slate-200">
                      {pin.branches.map(b => (
                        <div key={b.branch_code} title={b.note || b.address || undefined}>
                          {b.branch_name}{b.note ? ' ⚠' : ''}
                        </div>
                      ))}
                    </td>
                    <td className="px-3 py-2 border-r border-slate-800 text-slate-400">
                      {pin.branches.map(b => <div key={b.branch_code}>{b.ifsc || '—'}</div>)}
                    </td>
                    <td className="px-3 py-2 border-r border-slate-800 text-slate-400">
                      {pin.branches.map(b => <div key={b.branch_code}>{b.module || '—'}</div>)}
                    </td>
                    <td className="px-3 py-2 text-slate-300 whitespace-nowrap">
                      {!loc ? (
                        <span className="text-rose-300" title="This PIN could not be placed on the map, so it has no jobs">
                          Not on the map
                        </span>
                      ) : (
                        <span title={`${pin.jobs.pending} pending · ${pin.jobs.failed} failed`}>
                          {done}/{pin.jobs.total} jobs · {pin.businesses_saved} businesses
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
