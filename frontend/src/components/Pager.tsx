import React from 'react';

/**
 * Page numbers under a list (25 Dec 2026, the user: the Applications list, 10 a page).
 * The first and last pages, the ones around this page, and "…" for each longer gap.
 */

/** The pages to show, 0-based, with null for "…". */
export function pageList(page: number, pages: number): (number | null)[] {
  if (pages <= 7) return Array.from({ length: pages }, (_, i) => i);
  const keep = new Set<number>([0, pages - 1, page - 1, page, page + 1]);
  if (page < 4) for (let i = 0; i < 5; i++) keep.add(i);
  if (page > pages - 5) for (let i = pages - 5; i < pages; i++) keep.add(i);
  const sorted = [...keep].filter(i => i >= 0 && i < pages).sort((a, b) => a - b);
  const out: (number | null)[] = [];
  sorted.forEach((n, i) => {
    const gap = i ? n - sorted[i - 1] : 1;
    if (gap === 2) out.push(n - 1);       // one page missing: show it rather than "…"
    else if (gap > 2) out.push(null);
    out.push(n);
  });
  return out;
}

const Arrow: React.FC<{ icon: string; label: string; disabled: boolean; onClick: () => void; edge?: boolean }> = ({ icon, label, disabled, onClick, edge }) => (
  <button onClick={onClick} disabled={disabled} title={label} aria-label={label}
    className={`h-8 w-7 sm:w-8 rounded-lg border border-slate-700 bg-slate-900 text-slate-300 hover:bg-slate-800 hover:text-slate-100 ${edge ? 'hidden sm:flex' : 'flex'} items-center justify-center shadow-sm transition-colors disabled:opacity-35 disabled:pointer-events-none`}>
    <span className="material-symbols-outlined text-[18px]" aria-hidden="true">{icon}</span>
  </button>
);

export const Pager: React.FC<{ page: number; pages: number; total: number; size: number; onPage: (p: number) => void }> = ({ page, pages, total, size, onPage }) => {
  if (pages <= 1) return null;
  const from = page * size + 1;
  const to = Math.min(total, (page + 1) * size);
  return (
    <nav aria-label="Pages" className="px-4 py-3 border-t border-slate-800 bg-slate-950/40 flex flex-wrap items-center justify-between gap-3">
      <span className="text-[12.5px] text-slate-400">
        Showing <b className="text-slate-100 tabular-nums">{from === to ? from : `${from}–${to}`}</b> of <b className="text-slate-100 tabular-nums">{total}</b>
        <span className="text-slate-500"> · page {page + 1} of {pages}</span>
      </span>
      <div className="flex flex-wrap items-center gap-1">
        <Arrow edge icon="first_page" label="First page" disabled={page === 0} onClick={() => onPage(0)} />
        <Arrow icon="chevron_left" label="Previous page" disabled={page === 0} onClick={() => onPage(page - 1)} />
        {pageList(page, pages).map((n, i) => n === null
          ? <span key={`gap-${i}`} className="w-4 sm:w-6 text-center text-slate-500 select-none">…</span>
          : n === page
            ? <span key={n} aria-current="page"
                className="h-8 min-w-7 sm:min-w-8 px-1.5 sm:px-2 rounded-lg bg-gradient-to-br from-sky-500 to-indigo-500 text-white text-[12.5px] font-bold tabular-nums flex items-center justify-center shadow-md ring-1 ring-white/20">{n + 1}</span>
            : <button key={n} onClick={() => onPage(n)} aria-label={`Page ${n + 1}`}
                className="h-8 min-w-7 sm:min-w-8 px-1.5 sm:px-2 rounded-lg border border-slate-700 bg-slate-900 text-slate-300 hover:bg-slate-800 hover:text-slate-100 text-[12.5px] font-semibold tabular-nums shadow-sm transition-colors">{n + 1}</button>)}
        <Arrow icon="chevron_right" label="Next page" disabled={page >= pages - 1} onClick={() => onPage(page + 1)} />
        <Arrow edge icon="last_page" label="Last page" disabled={page >= pages - 1} onClick={() => onPage(pages - 1)} />
      </div>
    </nav>
  );
};
