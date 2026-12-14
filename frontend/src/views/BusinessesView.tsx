import React, { useState, useEffect } from 'react';
import type { BusinessItem, PaginatedResponse, ApiError } from '../types/api';
import { fetchBusinesses, fetchBusinessStates, fetchBusinessTypes, fetchBusinessLabels, triggerCsvStream, triggerExcelStream,
         fetchLiveSheet, syncLiveSheet, type LiveSheetInfo, type HiringFor } from '../api';

/** The label each business carries for who it was found for (13 Nov 2026). */
const TYPE_STYLE: Record<HiringFor, { label: string; short: string; chip: string; on: string; icon: string }> = {
  CSP: { label: 'CSP', short: 'CSP', icon: 'storefront',
         chip: 'bg-sky-950/60 border-sky-800 text-sky-300', on: 'bg-sky-600 border-sky-500 text-white' },
  CSP_NEAR_DC: { label: 'CSPs near DCs', short: 'CSP near DC', icon: 'share_location',
                 chip: 'bg-teal-950/60 border-teal-800 text-teal-300', on: 'bg-teal-600 border-teal-500 text-white' },
  DC: { label: 'District Coordinator', short: 'DC', icon: 'hub',
        chip: 'bg-purple-950/60 border-purple-800 text-purple-300', on: 'bg-purple-600 border-purple-500 text-white' },
  STATE_HEAD: { label: 'State Head', short: 'State Head', icon: 'workspace_premium',
                chip: 'bg-amber-950/60 border-amber-800 text-amber-300', on: 'bg-amber-500 border-amber-400 text-white' },
  OTHER: { label: 'Other', short: 'Other', icon: 'label',
           chip: 'bg-rose-950/60 border-rose-800 text-rose-300', on: 'bg-rose-600 border-rose-500 text-white' },
};
import { DownloadMenu } from '../components/DownloadMenu';
import { AudienceSelector } from '../components/AudienceSelector';

interface BusinessesViewProps {
  initialSearch?: string;
  /** The demo account: its campaigns reach the demo number alone (services/demo_account). */
  demo?: boolean;
}

export const BusinessesView: React.FC<BusinessesViewProps> = ({
  initialSearch = '',
  demo = false,
}) => {
  const [audienceOpen, setAudienceOpen] = useState(false);
  const [businesses, setBusinesses] = useState<BusinessItem[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [page, setPage] = useState<number>(1);
  const [pageSize] = useState<number>(100);
  const [totalPages, setTotalPages] = useState<number>(1);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [googleSheetsLoading, setGoogleSheetsLoading] = useState<boolean>(false);
  const [googleSheetsSuccess, setGoogleSheetsSuccess] = useState<string | null>(null);

  // Filters
  const [search, setSearch] = useState<string>(initialSearch);
  const [selectedState, setSelectedState] = useState<string>('All');
  // Who the businesses were found for; '' shows every type.
  const [hiringFor, setHiringFor] = useState<HiringFor | ''>('');
  const [typeCounts, setTypeCounts] = useState<{ type: HiringFor; label: string; count: number }[]>([]);
  useEffect(() => { fetchBusinessTypes().then(setTypeCounts).catch(() => setTypeCounts([])); }, []);
  // The states that have businesses, read from the data, not a fixed list.
  const [states, setStates] = useState<{ state: string; count: number }[]>([]);
  useEffect(() => { fetchBusinessStates().then(setStates).catch(() => setStates([])); }, []);
  const [jumpPage, setJumpPage] = useState<string>('');
  // A search's own label (1 Dec 2026): '' shows every business.
  const [label, setLabel] = useState('');
  const [labels, setLabels] = useState<{ label: string; count: number }[]>([]);
  useEffect(() => { fetchBusinessLabels().then(setLabels).catch(() => setLabels([])); }, []);

  // Each keystroke starts a load; only the latest one may fill the table, so
  // a slower answer for "Kio" cannot overwrite the one for "Kiosk".
  const latest = React.useRef(0);
  const loadData = async (targetPage = page, searchTerm = search, st = selectedState, hf = hiringFor, lb = label) => {
    const ticket = ++latest.current;
    setLoading(true);
    setError(null);
    try {
      const res: PaginatedResponse<BusinessItem> = await fetchBusinesses({
        page: targetPage,
        page_size: pageSize,
        search: searchTerm.trim() || undefined,
        state: st !== 'All' ? st : undefined,
        hiring_for: hf || undefined,
        label: lb || undefined,
      });
      if (ticket !== latest.current) return;
      setBusinesses(res.items);
      setTotal(res.total);
      setPage(res.page);
      setTotalPages(res.total_pages || Math.max(1, Math.ceil(res.total / pageSize)));
    } catch (err: any) {
      if (ticket === latest.current) setError(err);
    } finally {
      if (ticket === latest.current) setLoading(false);
    }
  };

  // Waits for a pause in typing before searching.
  useEffect(() => {
    const t = setTimeout(() => loadData(1, search, selectedState, hiringFor, label), 300);
    return () => clearTimeout(t);
  }, [search, selectedState, hiringFor, label]);

  // A download holds exactly what the filters show.
  const exportFilters = {
    hiring_for: hiringFor || undefined,
    state: selectedState !== 'All' ? selectedState : undefined,
    search: search.trim() || undefined,
    label: label || undefined,
  };

  const handlePageChange = (newPage: number) => {
    if (newPage >= 1 && newPage <= totalPages && newPage !== page) {
      setPage(newPage);
      loadData(newPage, search, selectedState, hiringFor, label);
    }
  };

  const handleJump = () => {
    const num = parseInt(jumpPage, 10);
    if (!isNaN(num) && num >= 1 && num <= totalPages) {
      handlePageChange(num);
      setJumpPage('');
    }
  };

  const [liveSheet, setLiveSheet] = useState<LiveSheetInfo | null>(null);

  // Asked for on load so the menu can offer the link straight away. It only
  // reads — a sheet is never created as a side effect of opening the page.
  useEffect(() => {
    fetchLiveSheet().then(setLiveSheet).catch(() => setLiveSheet(null));
  }, []);

  const handleSheetSync = async () => {
    setGoogleSheetsLoading(true);
    setGoogleSheetsSuccess(null);
    setError(null);
    try {
      const res = await syncLiveSheet();
      setLiveSheet(res);
      setGoogleSheetsSuccess(res.url);
    } catch (err: any) {
      setError(err);
    } finally {
      setGoogleSheetsLoading(false);
    }
  };

  const startRecord = total > 0 ? (page - 1) * pageSize + 1 : 0;
  const endRecord = total > 0 ? Math.min(page * pageSize, total) : 0;

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full bg-slate-950 text-slate-100 select-none">
      {/* Content Header & Filter Bar */}
      <div className="px-6 py-4 border-b border-slate-800 bg-slate-900 flex flex-col gap-3 shrink-0">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-3">
              <h1 className="text-2xl font-semibold text-slate-100 tracking-tight">Business Data</h1>
              <span className="px-2 py-0.5 bg-sky-950/80 border border-sky-800 text-sky-400 font-mono-code text-xs rounded flex items-center gap-1.5 font-medium">
                <span className="h-1.5 w-1.5 rounded-full bg-sky-400 animate-ping" />
                {total.toLocaleString()} records discovered
              </span>
            </div>
            <p className="text-xs text-slate-400 mt-0.5">
              Discovered, deduplicated, and geographically validated Google Maps business records
            </p>
          </div>

          {/* Action Bar */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => loadData(page)}
              disabled={loading}
              className="h-8 px-3 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-xs font-mono-code rounded flex items-center gap-1.5 transition-all shadow-sm cursor-pointer active:scale-95 disabled:opacity-50"
            >
              <span className={`material-symbols-outlined text-[16px] text-slate-400 ${loading ? 'animate-spin' : ''}`}>
                refresh
              </span>
              <span>Refresh</span>
            </button>

            <DownloadMenu
              onCsv={() => triggerCsvStream(exportFilters)}
              onExcel={() => triggerExcelStream(exportFilters)}
              sheetUrl={liveSheet?.url ?? null}
              onSheetSync={handleSheetSync}
              sheetBusy={googleSheetsLoading}
              sheetUnavailable={liveSheet?.reason ?? null}
            />
            
            {/* WhatsApp Campaign Button */}
            <button
              data-edit onClick={() => setAudienceOpen(true)}
              className="h-8 px-3.5 bg-emerald-600 hover:bg-emerald-500 text-white font-mono-code text-xs font-semibold rounded flex items-center gap-2 transition-all shadow-sm cursor-pointer active:scale-95"
              title="Launch WhatsApp Campaign with Scraped Data"
            >
              <span className="material-symbols-outlined text-[17px]">campaign</span>
              <span>Send WhatsApp</span>
            </button>
          </div>
        </div>

        {/* Filter and Search Bar */}
        <div className="flex flex-col lg:flex-row lg:flex-wrap items-stretch lg:items-center justify-between gap-3 pt-1">
          <div className="flex items-center gap-2 flex-1 min-w-0 lg:min-w-[440px] max-w-2xl">
            <div className="relative flex-1">
              <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500 text-[16px] material-symbols-outlined">
                search
              </span>
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search name, category, district, tehsil or phone, e.g. Kiosk Agra"
                className="w-full bg-slate-950 border border-slate-700 focus:border-sky-500 focus:ring-1 focus:ring-sky-500 rounded pl-8 pr-3 h-8 text-xs font-mono-code text-slate-100 placeholder:text-slate-500 outline-none transition-all"
              />
            </div>

            <select
              value={selectedState}
              onChange={(e) => setSelectedState(e.target.value)}
              className="h-8 px-2 bg-slate-950 border border-slate-700 text-slate-200 text-xs font-mono-code rounded shadow-sm focus:outline-none focus:border-sky-500 cursor-pointer"
            >
              <option value="All">State: All</option>
              {states.map(s => (
                <option key={s.state} value={s.state}>{s.state} ({s.count.toLocaleString('en-IN')})</option>
              ))}
            </select>
          </div>

          {/* Type: who the businesses were found for */}
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Type">
            <span className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold mr-0.5">Type</span>
            <button type="button" onClick={() => setHiringFor('')}
              className={`h-8 px-3 rounded-full border text-xs font-semibold transition-colors ${
                hiringFor === '' ? 'bg-slate-200 border-slate-200 text-slate-900' : 'bg-slate-950 border-slate-700 text-slate-400 hover:border-slate-500'}`}>
              All
            </button>
            {(Object.keys(TYPE_STYLE) as HiringFor[]).map(k => {
              const st = TYPE_STYLE[k];
              const n = typeCounts.find(t => t.type === k)?.count;
              const on = hiringFor === k;
              return (
                <button key={k} type="button" onClick={() => setHiringFor(k)} title={`Show only businesses found for ${st.label}`}
                  className={`h-8 pl-2 pr-3 rounded-full border text-xs font-semibold flex items-center gap-1.5 transition-colors ${
                    on ? st.on : `${st.chip} hover:brightness-125`}`}>
                  <span className="material-symbols-outlined text-[15px]">{st.icon}</span>
                  {st.label}
                  {n !== undefined && (
                    <span className={`ml-0.5 rounded-full px-1.5 text-[10px] ${on ? 'bg-white/25' : 'bg-slate-900/70'}`}>
                      {n.toLocaleString('en-IN')}
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          {/* Label: what a search named its finds (1 Dec 2026) */}
          {labels.length > 0 && (
            <div className="flex items-center gap-1.5">
              <span className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Label</span>
              <select value={label} onChange={e => setLabel(e.target.value)}
                className="h-8 px-2 rounded-full border border-rose-800/70 bg-slate-950 text-xs text-slate-200 cursor-pointer">
                <option value="">All labels</option>
                {labels.map(l => <option key={l.label} value={l.label}>{l.label} ({l.count.toLocaleString('en-IN')})</option>)}
              </select>
            </div>
          )}

          <div className="flex items-center gap-2 self-end lg:self-auto px-2.5 py-1 bg-slate-950 border border-slate-800 rounded text-xs font-mono-code text-slate-400">
            <span className="h-2 w-2 rounded-full bg-emerald-400" />
            <span>
              Server-side page size: <strong className="text-slate-200 font-semibold">{pageSize} / page</strong>
            </span>
          </div>
        </div>
      </div>

      {/* Error State Banner */}
      {error && (
        <div className="m-4 p-4 bg-rose-950/70 border border-rose-800 rounded text-rose-200 space-y-2">
          <div className="flex items-center gap-2 font-semibold text-sm">
            <span className="material-symbols-outlined text-rose-400">error</span>
            <span>Unable to load business records</span>
          </div>
          <p className="text-xs font-mono-code text-rose-300">
            {error.isNetworkError
              ? `Backend connection error at ${error.endpoint || '/api/v1/businesses'}. Ensure FastAPI is running.`
              : error.message}
          </p>
          <button
            onClick={() => loadData(page)}
            className="px-3 py-1 bg-slate-900 border border-rose-700 hover:bg-slate-800 text-rose-300 text-xs font-mono-code rounded font-semibold cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {/* Google Sheets Success Banner */}
      {googleSheetsSuccess && (
        <div className="m-4 p-4 bg-emerald-950/70 border border-emerald-800 rounded text-emerald-200 space-y-2 flex justify-between items-center">
          <div className="flex items-center gap-2 font-semibold text-sm">
            <span className="material-symbols-outlined text-emerald-400">check_circle</span>
            <span>Google Sheet created successfully</span>
          </div>
          <a
            href={googleSheetsSuccess}
            target="_blank"
            rel="noreferrer"
            className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-mono-code rounded font-semibold flex items-center gap-1 transition-colors"
          >
            <span>Open Google Sheet</span>
            <span className="material-symbols-outlined text-[14px]">open_in_new</span>
          </a>
        </div>
      )}

      {/* DENSE DATA TABLE */}
      <div className="flex-1 overflow-auto relative bg-slate-950 border-b border-slate-800">
        <table className="w-full text-left border-collapse select-text">
          <thead className="sticky top-0 z-20 bg-slate-900 border-b-2 border-slate-800">
            <tr className="h-9">
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold border-r border-slate-800 min-w-[200px]">
                Name
              </th>
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold border-r border-slate-800 min-w-[260px]">
                Address
              </th>
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold border-r border-slate-800 min-w-[130px]">
                Phone
              </th>
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold border-r border-slate-800 min-w-[160px]">
                Email
              </th>
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold border-r border-slate-800 min-w-[140px]">
                Website
              </th>
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold border-r border-slate-800 min-w-[160px]">
                Category
              </th>
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold border-r border-slate-800 min-w-[120px]">
                District
              </th>
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold border-r border-slate-800 min-w-[90px]">
                PIN code
              </th>
              <th className="px-3 text-[10px] font-mono-code uppercase tracking-wider text-slate-400 font-bold min-w-[110px]">
                State
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800 text-xs font-mono-code">
            {loading ? (
              <tr>
                <td colSpan={10} className="py-16 text-center text-slate-400 bg-slate-950">
                  <div className="flex flex-col items-center justify-center gap-2">
                    <span className="w-6 h-6 border-2 border-sky-400 border-t-transparent rounded-full animate-spin" />
                    <span>Loading businesses (page {page} of {totalPages})...</span>
                  </div>
                </td>
              </tr>
            ) : businesses.length === 0 ? (
              <tr>
                <td colSpan={10} className="py-16 text-center text-slate-400 bg-slate-950">
                  <div className="flex flex-col items-center justify-center gap-2">
                    <span className="material-symbols-outlined text-[32px] text-slate-500">inventory_2</span>
                    <span className="font-semibold text-slate-300">No businesses discovered yet.</span>
                    <span className="text-xs text-slate-500">
                      Run discovery batches from the Dashboard or Jobs Monitor to populate records.
                    </span>
                  </div>
                </td>
              </tr>
            ) : (
              businesses.map((biz) => (
                <tr key={biz.business_id} className="h-9 hover:bg-slate-900/60 transition-colors bg-slate-950/40">
                  <td className="px-3 border-r border-slate-800 font-medium text-slate-100 font-sans">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate max-w-[220px]" title={biz.name}>
                        {biz.name}
                      </span>
                      {(biz.hiring_for?.length ? biz.hiring_for : ['CSP' as HiringFor]).map(k => (
                        <span key={k} title={`Found for ${TYPE_STYLE[k].label}`}
                          className={`shrink-0 rounded px-1.5 py-px text-[9px] font-bold uppercase tracking-wide border ${TYPE_STYLE[k].chip}`}>
                          {TYPE_STYLE[k].short}
                        </span>
                      ))}
                      {(biz.labels || []).map(l => (
                        <span key={l} title={`Label: ${l}`}
                          className="shrink-0 inline-flex items-center gap-0.5 rounded px-1.5 py-px text-[9px] font-semibold border bg-rose-950/40 border-rose-800/70 text-rose-300 max-w-[140px] truncate">
                          <span className="material-symbols-outlined text-[11px]">label</span>{l}
                        </span>
                      ))}
                      {biz.verified && (
                        <span
                          className="material-symbols-outlined text-[15px] text-emerald-400 shrink-0"
                          title="Verified valid business"
                        >
                          verified
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-3 border-r border-slate-800 text-slate-400 truncate max-w-[260px]" title={biz.address || '—'}>
                    {biz.address || '—'}
                  </td>
                  <td className="px-3 border-r border-slate-800 text-slate-200">
                    {biz.phone || '—'}
                  </td>
                  <td className="px-3 border-r border-slate-800 text-sky-400 truncate max-w-[160px]">
                    {biz.email ? (
                      <a href={`mailto:${biz.email}`} className="hover:underline">{biz.email}</a>
                    ) : '—'}
                  </td>
                  <td className="px-3 border-r border-slate-800">
                    {biz.website ? (
                      <a
                        href={biz.website.startsWith('http') ? biz.website : `https://${biz.website}`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300 truncate max-w-[130px]"
                      >
                        <span className="truncate">{biz.website.replace(/^https?:\/\//, '')}</span>
                        <span className="material-symbols-outlined text-[12px]">open_in_new</span>
                      </a>
                    ) : (
                      <span className="text-slate-500">—</span>
                    )}
                  </td>
                  <td className="px-3 border-r border-slate-800">
                    <span className="inline-block px-1.5 py-0.5 rounded text-[10px] uppercase bg-slate-800 text-slate-300 border border-slate-700 truncate max-w-[150px]">
                      {biz.category || 'General'}
                    </span>
                  </td>
                  <td className="px-3 border-r border-slate-800 text-slate-300 font-sans truncate max-w-[120px]">
                    {biz.district || '—'}
                  </td>
                  <td className="px-3 border-r border-slate-800 text-slate-300 tabular-nums">
                    {biz.pincode || '—'}
                  </td>
                  <td className="px-3 text-slate-300 font-sans truncate max-w-[110px]">
                    {biz.state || '—'}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* SERVER-SIDE PAGINATION FOOTER */}
      <footer className="h-12 bg-slate-900 border-t border-slate-800 px-4 flex flex-col sm:flex-row items-center justify-between gap-2 select-none shadow-sm shrink-0">
        <div className="flex items-center gap-4 text-xs font-mono-code text-slate-400">
          <div>
            Showing <span className="text-slate-100 font-bold">{startRecord} - {endRecord}</span> of{' '}
            <span className="text-slate-100 font-bold">{total.toLocaleString()}</span> records
          </div>
          <div className="hidden md:flex items-center gap-1 text-slate-500">
            <span>•</span>
            <span>Server-side pagination (100 / page)</span>
          </div>
        </div>

        <div className="flex items-center gap-2 font-mono-code text-xs">
          <button
            onClick={() => handlePageChange(page - 1)}
            disabled={page <= 1 || loading}
            className="h-7 px-2.5 bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 rounded flex items-center gap-1 transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <span className="material-symbols-outlined text-[14px]">chevron_left</span>
            <span>Prev</span>
          </button>

          <span className="text-slate-200 font-semibold px-1">
            Page {page} of {totalPages}
          </span>

          <button
            onClick={() => handlePageChange(page + 1)}
            disabled={page >= totalPages || loading}
            className="h-7 px-2.5 bg-slate-800 hover:bg-slate-700 text-slate-300 border border-slate-700 rounded flex items-center gap-1 transition-colors cursor-pointer shadow-sm disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <span>Next</span>
            <span className="material-symbols-outlined text-[14px]">chevron_right</span>
          </button>

          {/* Jump to page input */}
          <div className="hidden sm:flex items-center gap-1.5 ml-2 pl-2 border-l border-slate-800 text-slate-400">
            <span className="text-[10px] uppercase font-semibold">Go to:</span>
            <input
              type="text"
              value={jumpPage}
              onChange={(e) => setJumpPage(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleJump()}
              placeholder={String(page)}
              className="h-7 w-12 bg-slate-950 border border-slate-700 text-center text-xs text-slate-200 rounded focus:border-sky-500 focus:outline-none"
            />
            <button
              onClick={handleJump}
              className="h-7 px-2 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 text-[10px] rounded uppercase font-semibold cursor-pointer"
            >
              Jump
            </button>
          </div>
        </div>
      </footer>
      <AudienceSelector
        isOpen={audienceOpen}
        demo={demo}
        onClose={() => setAudienceOpen(false)}
        onCampaign={() => {
          setAudienceOpen(false);
          window.location.hash = 'whatsapp-campaign';
        }}
        onTemplateFirst={() => {
          setAudienceOpen(false);
          try { localStorage.setItem('autogmap-studio-mode', 'business'); } catch { /* opens on its default */ }
          window.location.hash = 'whatsapp-studio';
        }}
      />
    </div>
  );
};
