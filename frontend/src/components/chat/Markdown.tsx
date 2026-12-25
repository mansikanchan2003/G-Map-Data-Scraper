/**
 * Markdown for Chat with DISHA's answers (25 Dec 2026): headings, bullet and numbered lists,
 * **bold**, *italic* / _italic_, `code`, fenced code blocks (with a copy button), [links](https://…), quotes
 * and pipe tables. Everything is drawn as React text, never as HTML, so an answer cannot inject
 * markup. Links open only for http(s) and site-relative addresses.
 */
import { useState } from 'react';
import type { ReactNode } from 'react';
import { Icon } from './Icon';

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|(?<![\w*])\*[^*\s][^*]*\*(?![\w*])|(?<![\w_])_[^_\s][^_]*_(?![\w_])|https?:\/\/[^\s)]+)/g;

const safeHref = (url: string) => (/^(https?:\/\/|\/)/i.test(url) ? url : null);

export function Inline({ text }: { text: string }) {
  return (
    <>
      {text.split(INLINE).filter(Boolean).map((part, i) => {
        if (part.startsWith('**') && part.endsWith('**') && part.length > 4)
          return <strong key={i} className="font-semibold text-slate-50"><Inline text={part.slice(2, -2)} /></strong>;
        if (part.startsWith('`') && part.endsWith('`') && part.length > 2)
          return <code key={i} className="disha-code-inline">{part.slice(1, -1)}</code>;
        const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part);
        if (link) {
          const href = safeHref(link[2]);
          return href
            ? <a key={i} href={href} target="_blank" rel="noopener noreferrer" className="disha-link">{link[1]}<Icon name="north_east" className="text-[11px] ml-0.5" /></a>
            : <span key={i}>{link[1]}</span>;
        }
        if (/^https?:\/\//.test(part))
          return <a key={i} href={part} target="_blank" rel="noopener noreferrer" className="disha-link break-all">{part}</a>;
        if (part.length > 2 && ((part.startsWith('*') && part.endsWith('*')) || (part.startsWith('_') && part.endsWith('_'))))
          return <em key={i} className="italic">{part.slice(1, -1)}</em>;
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}

function CodeBlock({ code, lang }: { code: string; lang: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => navigator.clipboard?.writeText(code).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1400); }).catch(() => undefined);
  return (
    <div className="disha-codeblock rounded-xl border border-slate-700/70 overflow-hidden">
      <div className="flex items-center justify-between px-2.5 py-1 text-[10.5px] text-slate-400 border-b border-slate-800">
        <span className="font-mono uppercase tracking-wider">{lang || 'code'}</span>
        <button onClick={copy} className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-slate-800 hover:text-slate-100 cursor-pointer">
          <Icon name={copied ? 'check' : 'content_copy'} className="text-[13px]" />{copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="overflow-x-auto px-3 py-2 text-[11.5px] leading-relaxed text-slate-200"><code>{code}</code></pre>
    </div>
  );
}

const cells = (line: string) => line.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
const isRule = (line: string) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line);

/** The whole answer text as blocks. */
export function Markdown({ text }: { text: string }) {
  const lines = (text || '').replace(/\r\n/g, '\n').split('\n');
  const out: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const key = `b${i}`;
    if (!line.trim()) { i++; continue; }

    const fence = /^\s*```(\w*)/.exec(line);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++]);
      i++;
      out.push(<CodeBlock key={key} code={body.join('\n')} lang={fence[1]} />);
      continue;
    }

    const h = /^\s*(#{1,4})\s+(.*)$/.exec(line);
    if (h) {
      out.push(<p key={key} className={`font-heading font-bold text-slate-50 ${h[1].length <= 2 ? 'text-[14.5px]' : 'text-[13.5px]'}`}><Inline text={h[2]} /></p>);
      i++;
      continue;
    }

    if (line.includes('|') && i + 1 < lines.length && isRule(lines[i + 1])) {
      const head = cells(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(cells(lines[i++]));
      out.push(
        <div key={key} className="rounded-xl border border-slate-700/70 bg-slate-900 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-[11.5px]">
              <thead className="bg-slate-800/80 text-slate-300"><tr>{head.map((c, j) => <th key={j} className="text-left font-semibold px-2.5 py-1.5 whitespace-nowrap"><Inline text={c} /></th>)}</tr></thead>
              <tbody>{rows.map((r, ri) => (
                <tr key={ri} className="border-t border-slate-800 odd:bg-slate-950/30">
                  {r.map((c, j) => <td key={j} className={`px-2.5 py-1.5 ${j === 0 ? 'text-slate-100 font-medium' : 'text-slate-400'} ${/^[\d,.\s₹%]+$/.test(c) ? 'tabular-nums text-right' : ''}`}><Inline text={c} /></td>)}
                </tr>))}
              </tbody>
            </table>
          </div>
        </div>,
      );
      continue;
    }

    if (/^\s*([-•*])\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*([-•*])\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-•*])\s+/, ''));
      out.push(
        <ul key={key} className="space-y-1">
          {items.map((t, j) => <li key={j} className="flex gap-2"><span className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full disha-bullet" /><span className="min-w-0"><Inline text={t} /></span></li>)}
        </ul>,
      );
      continue;
    }

    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*\d+[.)]\s+/, ''));
      out.push(
        <ol key={key} className="space-y-1.5">
          {items.map((t, j) => (
            <li key={j} className="flex gap-2">
              <span className="mt-px h-[18px] min-w-[18px] shrink-0 rounded-full disha-step text-[10px] font-bold text-white flex items-center justify-center tabular-nums">{j + 1}</span>
              <span className="min-w-0"><Inline text={t} /></span>
            </li>))}
        </ol>,
      );
      continue;
    }

    if (/^\s*>\s?/.test(line)) {
      const body: string[] = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ''));
      out.push(<blockquote key={key} className="border-l-2 border-sky-500/60 pl-2.5 text-slate-400 italic"><Inline text={body.join(' ')} /></blockquote>);
      continue;
    }

    out.push(<p key={key}><Inline text={line} /></p>);
    i++;
  }
  return <div className="disha-md space-y-2 leading-relaxed">{out}</div>;
}
