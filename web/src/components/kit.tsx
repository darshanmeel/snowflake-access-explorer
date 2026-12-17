// Redesign building blocks: access ladder pill, path chips, finding chip, sensitive cell, filter chips, list toolbar,
// code output (SQL / Terraform / ticket), identity card, empty state, name list. Colours only from --ae-* variables.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { sqlOf, terraformOf, ticketOf, type Change, type Note } from "./codegen";
import { useCsv } from "./table";

export const LEVEL_WORD: Record<string, string> = { names: "Can see names", use: "Can use", read: "Read", change: "Read + change", own: "Owns", admin: "Admin" };

export function AccessPill({ level, privileges }: { level: string | null; privileges?: string[] }) {
  return (
    <span className="ae-access">
      {level && <span className={`ae-lvl ae-lvl-${level}`}>{LEVEL_WORD[level] ?? level}</span>}
      {privileges && privileges.length > 0 && <span className="ae-privs">{privileges.join(" · ")}</span>}
    </span>
  );
}

/** first role › grant holder, "+N more ways". Granted straight: just the holder. */
export function PathChips({ first, holder, ways, kinds, onOpen }: {
  first: string | null; holder: string; ways: number; kinds?: Record<string, string>; onOpen?: (id: string) => void;
}) {
  const chip = (id: string, lead = false) => (
    <button type="button" className={`ae-pchip${lead ? ` ae-pchip-${kinds?.[id] ?? "plain"}` : ""}`} onClick={() => onOpen?.(id)} title={id}>
      {id === "PUBLIC" ? "PUBLIC (everyone)" : id}
    </button>
  );
  return (
    <span className="ae-pathchips">
      {first && first !== holder ? <>{chip(first, true)}<span className="ae-sep" aria-hidden>›</span>{chip(holder)}</> : chip(holder, true)}
      {ways > 1 && <span className="ae-more">+{ways - 1} more way{ways === 2 ? "" : "s"}</span>}
    </span>
  );
}

export function FindingChip({ num, severity, label, onOpen }: { num: string; severity: string; label: string; onOpen?: () => void }) {
  return (
    <button type="button" className={`ae-fchip ae-fchip-${severity.toLowerCase()}`} onClick={onOpen} title={`Rule ${num}: ${label}`}>
      <b>{severity}</b> {label}
    </button>
  );
}

const LOCK = (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden>
    <rect x="4" y="10" width="16" height="11" rx="2" /><path d="M8 10V7a4 4 0 0 1 8 0v3" />
  </svg>
);

export function SensitiveCell({ sensitive, columns }: { sensitive: boolean; columns: { column: string; state: string; reason: string }[] }) {
  if (!sensitive && !columns.length) return <span className="ae-muted">—</span>;
  const clear = columns.filter((c) => c.state !== "masked");
  const state = !columns.length ? "tagged" : clear.length === columns.length ? "clear" : clear.length ? `${columns.length - clear.length} masked` : "masked";
  return (
    <span className="ae-sens-cell" title={columns.map((c) => `${c.column}: ${c.state} (${c.reason})`).join("\n")}>
      <span className="ae-sens-tag">{LOCK}{!columns.length ? "sensitive" : `${columns.slice(0, 5).map((c) => c.column).join(", ")}${columns.length > 5 ? ` +${columns.length - 5} more` : ""}`}</span>
      <span className={`ae-sens-state ae-sens-${state === "masked" ? "masked" : "clear"}`}>{state}</span>
    </span>
  );
}

export interface FilterItem { key: string; label: string; count?: number }

/** Segmented filter: one pressed at a time, counts at full contrast. */
export function FilterChips({ items, value, onPick, label }: { items: FilterItem[]; value: string; onPick: (k: string) => void; label: string }) {
  return (
    <div className="ae-seg2" role="group" aria-label={label}>
      {items.map((i) => (
        <button key={i.key} type="button" aria-pressed={i.key === value} className={i.key === value ? "on" : ""} onClick={() => onPick(i.key)}>
          {i.label}{i.count != null && <span className="ae-seg2-n">{i.count}</span>}
        </button>
      ))}
    </div>
  );
}

export const KINDS = [["read", "Read"], ["dml", "DML"], ["ddl", "DDL"], ["execute", "Execute"]] as const;
const KIND_HELP: Record<string, string> = { read: "SELECT, REFERENCES", dml: "INSERT, UPDATE, DELETE, TRUNCATE", ddl: "OWNERSHIP, CREATE, MODIFY, APPLY", execute: "procedures, functions, tasks" };

/** The access-kind filter (kinds=read,dml,...): any combination, none picked = all. The same on every page that has it. */
export function KindChips({ value, onPick }: { value?: string | null; onPick: (v: string | null) => void }) {
  const on = new Set((value ?? "").split(",").filter(Boolean));
  const flip = (k: string) => { const n = new Set(on); if (n.has(k)) n.delete(k); else n.add(k); onPick(KINDS.map(([x]) => x).filter((x) => n.has(x)).join(",") || null); };
  return (
    <div className="ae-seg2" role="group" aria-label="Access kind">
      <button type="button" aria-pressed={!on.size} className={on.size ? "" : "on"} onClick={() => onPick(null)}>All</button>
      {KINDS.map(([k, l]) => (
        <button key={k} type="button" aria-pressed={on.has(k)} className={on.has(k) ? "on" : ""} title={KIND_HELP[k]} onClick={() => flip(k)}>{l}</button>
      ))}
    </div>
  );
}

/** The access kind as one small menu (the header line's form of KindChips): all, or one kind. */
export function KindPick({ value, onPick }: { value?: string | null; onPick: (v: string | null) => void }) {
  const one = KINDS.some(([k]) => k === value) ? value! : "";
  return (
    <label className="ae-pick-s"><span className="ae-sr">Kind</span>
      <select className="ae-input" value={one} onChange={(e) => onPick(e.target.value || null)}>
        <option value="">All kinds</option>
        {KINDS.map(([k, l]) => <option key={k} value={k} title={KIND_HELP[k]}>{l} only</option>)}
      </select>
    </label>
  );
}

/** Filter chips · search · toggles · CSV, the same on every list. */
export function ListToolbar({ children, search, onSearch, onCsv }: {
  children?: ReactNode; search?: string; onSearch?: (s: string) => void; onCsv?: () => void;
}) {
  const csvOn = useCsv();
  return (
    <div className="ae-toolbar">
      {children}
      {onSearch && (
        <label className="ae-search">
          <span className="ae-sr">Filter</span>
          <input type="search" className="ae-input" placeholder="Filter" value={search} onChange={(e) => onSearch(e.target.value)} />
        </label>
      )}
      {onCsv && csvOn && <button type="button" className="ae-btn ae-toolbar-csv" onClick={onCsv}>CSV</button>}
    </div>
  );
}

export function Toggle({ label, on, onPick }: { label: ReactNode; on: boolean; onPick: (v: boolean) => void }) {
  return <label className="ae-toggle"><input type="checkbox" checked={on} onChange={(e) => onPick(e.target.checked)} />{label}</label>;
}

const TABS = [["sql", "SQL"], ["tf", "Terraform"], ["ticket", "Ticket text"]] as const;

/** SQL / Terraform / ticket text of a change list, with copy and download. Text only: nothing runs. */
export function CodeOutput({ changes, note, name = "access_change", texts }: {
  changes: Change[]; note?: Note; name?: string; texts?: { sql: string; tf: string; ticket: string };
}) {
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("sql");
  const text = texts ? texts[tab] : tab === "sql" ? sqlOf(changes, note) : tab === "tf" ? terraformOf(changes, note) : ticketOf(changes, note);
  const file = `${name}.${tab === "sql" ? "sql" : tab === "tf" ? "tf" : "txt"}`;
  const [copied, setCopied] = useState<"" | "yes" | "no">("");
  const pre = useRef<HTMLPreElement>(null);
  const copy = () => copyText(text, pre.current).then((ok) => { setCopied(ok ? "yes" : "no"); setTimeout(() => setCopied(""), ok ? 1200 : 4000); });
  const save = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = file;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  return (
    <div className="ae-codeout">
      <div className="ae-codeout-head">
        <div className="ae-seg2" role="tablist" aria-label="Format">
          {TABS.map(([k, l]) => <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
        </div>
        <span className="ae-muted ae-mono">{file}</span>
        <span className="ae-codeout-act">
          <button type="button" className="ae-btn" onClick={copy}>{copied === "yes" ? "Copied" : "Copy"}</button>
          <button type="button" className="ae-btn" onClick={save}>Download</button>
        </span>
      </div>
      {copied === "no" && <p className="ae-codeout-warn" role="alert">The browser blocked copying here: the text is selected, press Ctrl+C (Cmd+C on a Mac).</p>}
      <pre className="ae-codeout-text" ref={pre} tabIndex={0}>{text}</pre>
      <p className="ae-muted ae-codeout-foot">Read-only: copy this into your infrastructure as code or a ticket. The app never runs it.</p>
    </div>
  );
}

/** Copy to the clipboard; where the browser refuses (plain http on a LAN host, a frame without clipboard rights) the
 * old execCommand route, and failing that the text is left selected for Ctrl+C. */
export async function copyText(text: string, el?: HTMLElement | null): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* no clipboard API or no permission */ }
  const sel = typeof getSelection === "function" ? getSelection() : null;
  if (el && sel) { const r = document.createRange(); r.selectNodeContents(el); sel.removeAllRanges(); sel.addRange(r); }
  try { if (el && document.execCommand?.("copy")) return true; } catch { /* refused */ }
  return false;
}

export type Art = "empty" | "clear" | "search" | "plan" | "wait";

/** Small line drawings for empty states, in the theme's line and accent colours. */
function EmptyArt({ art }: { art: Art }) {
  const line = "var(--ae-line_strong)", acc = art === "clear" ? "var(--ae-ok_ink)" : "var(--ae-accent)";
  return (
    <svg className="ae-empty-art" width="72" height="52" viewBox="0 0 72 52" fill="none" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      {art === "clear" && <><path d="M36 5 L56 12 V25 C56 37 47 44 36 48 C25 44 16 37 16 25 V12 Z" stroke={line} strokeWidth="2" /><path d="M27 26 L33.5 32.5 L46 20" stroke={acc} strokeWidth="3" /></>}
      {art === "search" && <><rect x="8" y="9" width="34" height="6" rx="3" fill={line} opacity=".5" /><rect x="8" y="21" width="24" height="6" rx="3" fill={line} opacity=".35" /><rect x="8" y="33" width="18" height="6" rx="3" fill={line} opacity=".2" /><circle cx="48" cy="26" r="11" stroke={acc} strokeWidth="2.5" /><path d="M56 34 L64 42" stroke={acc} strokeWidth="3" /></>}
      {art === "plan" && <><rect x="6" y="14" width="22" height="16" rx="4" stroke={line} strokeWidth="2" /><rect x="44" y="14" width="22" height="16" rx="4" stroke={line} strokeWidth="2" strokeDasharray="4 3" /><path d="M28 22 H44" stroke={line} strokeWidth="2" strokeDasharray="3 3" /><path d="M55 17 V27 M50 22 H60" stroke={acc} strokeWidth="2.5" /><path d="M14 40 H58" stroke={line} strokeWidth="2" opacity=".4" /></>}
      {art === "wait" && <><rect x="8" y="10" width="24" height="32" rx="4" stroke={line} strokeWidth="2" /><rect x="40" y="10" width="24" height="32" rx="4" stroke={line} strokeWidth="2" strokeDasharray="4 3" /><path d="M14 20 H26 M14 27 H24 M14 34 H22" stroke={line} strokeWidth="2" /><circle cx="52" cy="26" r="8" stroke={acc} strokeWidth="2" /><path d="M52 21 V26 L55 28" stroke={acc} strokeWidth="2.2" /></>}
      {art === "empty" && <><path d="M10 28 L18 10 H54 L62 28 V44 H10 Z" stroke={line} strokeWidth="2" /><path d="M10 28 H26 L30 34 H42 L46 28 H62" stroke={acc} strokeWidth="2.2" /></>}
    </svg>
  );
}

export function EmptyState({ title, children, art = "empty" }: { title: ReactNode; children?: ReactNode; art?: Art }) {
  return <div className={`ae-empty ae-empty-${art}`}><EmptyArt art={art} /><b>{title}</b>{children && <p>{children}</p>}</div>;
}

export interface RiskLine {
  severity: "bad" | "warn"; text: string; n: number; link: { label: string; page: string; params: Record<string, string> };
  table?: { cols: string[]; rows: string[][]; total: number } | null; // opens under the line; the link has all of them
}
export const RISK_WORD = { bad: "Risk", warn: "Check" } as const;

/** What needs attention at the top of a page, worst first as the server sends it: the word (never colour alone), the
 * count, one line and a link to the detail. Nothing risky: one quiet line. */
export function RiskStrip({ items, onOpen, top = 3 }: { items: RiskLine[]; onOpen: (l: RiskLine["link"]) => void; top?: number }) {
  const [all, setAll] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  if (!items.length) return <p className="ae-risk-none">No risks found</p>;
  const shown = all ? items : items.slice(0, top); // the most severe first; the rest behind +N more
  return (
    <section className="ae-risks" aria-label="Risks">
      <ul>
        {shown.map((x) => (
          <li key={x.text} className={`ae-risk ae-tone-${x.severity}`}>
            <span className="ae-risk-word">{RISK_WORD[x.severity]}</span>
            <b className="ae-risk-n">{x.n.toLocaleString("en-US")}</b>
            {x.table ? (
              <button type="button" className="ae-risk-text ae-risk-toggle" title={x.text} aria-expanded={open === x.text}
                onClick={() => setOpen(open === x.text ? null : x.text)}>{open === x.text ? "▾" : "▸"} {x.text}</button>
            ) : <span className="ae-risk-text" title={x.text}>{x.text}</span>}
            <button type="button" className="ae-link ae-risk-link" onClick={() => onOpen(x.link)}>{x.table ? "Open all" : x.link.label} →</button>
            {x.table && open === x.text && (
              <div className="ae-risk-table">
                <table>
                  <thead><tr>{x.table.cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                  <tbody>{x.table.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{v}</td>)}</tr>)}</tbody>
                </table>
                {x.table.total > x.table.rows.length && <button type="button" className="ae-link" onClick={() => onOpen(x.link)}>
                  +{(x.table.total - x.table.rows.length).toLocaleString("en-US")} more: {x.link.label} →</button>}
              </div>
            )}
          </li>
        ))}
      </ul>
      {items.length > top && <button type="button" className="ae-link ae-risk-more" onClick={() => setAll(!all)}>
        {all ? "show fewer" : `+${items.length - top} more risk${items.length - top === 1 ? "" : "s"}`}</button>}
    </section>
  );
}

export interface BarPart { key: string; label: string; value: number; cls: string; text?: string } // cls: an ae-bar-* colour; text: the value as shown (hours, bytes)

/** One stacked bar with its legend: parts sized by value. onPick makes each part (and its legend entry) a filter. */
export function StackBar({ parts, onPick, on, legend = true, label }: {
  parts: BarPart[]; onPick?: (key: string) => void; on?: string | null; legend?: boolean; label?: string;
}) {
  const total = parts.reduce((n, p) => n + p.value, 0) || 1;
  return (
    <div className="ae-stack">
      <div className={`ae-bar${onPick ? " ae-bar-pick" : ""}`} role={onPick ? "group" : "img"} aria-label={label ?? parts.map((p) => `${p.label} ${p.value}`).join(", ")}>
        {parts.map((p) => p.value > 0 && (onPick
          ? <button type="button" key={p.key} className={`ae-bar-${p.cls}${on === p.key ? " on" : ""}`} style={{ width: `${(100 * p.value) / total}%` }}
              aria-pressed={on === p.key} title={`${p.label}: ${p.value}`} onClick={() => onPick(p.key)}><span className="ae-sr">{p.label} {p.value}</span></button>
          : <span key={p.key} className={`ae-bar-${p.cls}`} style={{ width: `${(100 * p.value) / total}%` }} title={`${p.label}: ${p.value}`} />))}
      </div>
      {legend && (
        <div className="ae-bar-legend">
          {parts.map((p) => onPick
            ? <button type="button" key={p.key} className={`ae-bar-key${on === p.key ? " on" : ""}`} aria-pressed={on === p.key} disabled={!p.value} onClick={() => onPick(p.key)}>
                <span className={`ae-dot2 ae-bar-${p.cls}`} />{p.label} <b>{p.text ?? p.value}</b></button>
            : <span key={p.key}><span className={`ae-dot2 ae-bar-${p.cls}`} />{p.label} <b>{p.text ?? p.value}</b></span>)}
        </div>
      )}
    </div>
  );
}

/** A small bar for a table cell: the parts against `of` (the column's largest total), the number after it. */
export function MiniBar({ parts, of, text }: { parts: BarPart[]; of: number; text?: ReactNode }) {
  const total = parts.reduce((n, p) => n + p.value, 0);
  return (
    <span className="ae-mini" title={parts.filter((p) => p.value).map((p) => `${p.label}: ${p.value}`).join("\n")}>
      <span className="ae-mini-track">
        {parts.map((p) => p.value > 0 && <span key={p.key} className={`ae-bar-${p.cls}`} style={{ width: `${(100 * p.value) / Math.max(1, of)}%` }} />)}
      </span>
      <span className="ae-mini-n">{text ?? total}</span>
    </span>
  );
}

/** One dot per sensitive column: filled green when masked, an open red ring when anyone reads it in the clear. */
export function MaskDots({ columns }: { columns: { column: string; masked: boolean }[] }) {
  return (
    <span className="ae-dots" role="img" aria-label={`${columns.filter((c) => c.masked).length} of ${columns.length} columns masked`}>
      {columns.map((c) => <span key={c.column} className={`ae-dotm ${c.masked ? "ae-dotm-ok" : "ae-dotm-bad"}`} title={`${c.column}: ${c.masked ? "masked" : "not masked"}`} />)}
    </span>
  );
}

const initials = (n: string) => (n.match(/[A-Z0-9]+/g) ?? [n]).slice(0, 2).map((w) => w[0]).join("") || n.slice(0, 2);

export function IdentityCard({ name, tag, line, roles }: {
  name: string; tag?: string; line: ReactNode; roles?: { id: string; note?: string; kind?: string }[];
}) {
  return (
    <div className="ae-idcard">
      <span className="ae-avatar" aria-hidden>{initials(name)}</span>
      <div className="ae-idcard-main">
        <div><span className="ae-mono ae-idname">{name}</span>{tag && <span className="ae-idtag">{tag}</span>}</div>
        <div className="ae-muted">{line}</div>
      </div>
      {roles && roles.length > 0 && (
        <div className="ae-idroles">
          <span className="ae-muted">Roles in use</span>
          {roles.map((r) => <span key={r.id} className={`ae-pchip ae-pchip-${r.kind ?? "plain"}`} title={r.id}>{r.id}{r.note ? ` · ${r.note}` : ""}</span>)}
        </div>
      )}
    </div>
  );
}

/** "Loading…" with its seconds, and why once it takes a while: on a big account a page's first open builds its lookups. */
/** Loading text with the seconds; `what` says what the page is working out, from the start. */
export function Waiting({ what }: { what?: string }) {
  const [s, setS] = useState(0);
  useEffect(() => { const t = window.setInterval(() => setS((x) => x + 1), 1000); return () => clearInterval(t); }, []);
  return (
    <p className="ae-muted ae-waiting" role="status"><span className="ae-spin" aria-hidden />{what ? `${what}…` : "Loading…"}{s >= 3 && ` ${s} s`}
      {s >= 10 && " · still working: on a big account the first open of a page works out its lookups, which can take a minute. It opens by itself."}</p>
  );
}

export interface NameItem { key: string; label?: ReactNode; n?: ReactNode; open?: () => void }

/** One name per line, the first max of them, the rest behind +N more. */
export function Rows({ items, max = 5, bad }: { items: string[]; max?: number; bad?: boolean }) {
  const [all, setAll] = useState(false);
  return (
    <ul className={`ae-rowlist${bad ? " ae-bad" : ""}`}>
      {(all ? items : items.slice(0, max)).map((x) => <li key={x} title={x}>{x}</li>)}
      {items.length > max && <li><button type="button" className="ae-link" onClick={(e) => { e.stopPropagation(); setAll(!all); }}>{all ? "show fewer" : `+${items.length - max} more`}</button></li>}
    </ul>
  );
}

/** Names one per line, never comma text: the first `max` (links when they open), then "+N more", which opens `onMore`
 *  or shows the rest here. Only spans and buttons, so it sits in a banner or a tile; `plain` (no buttons) inside a button. */
export function NameList({ items, total = items.length, max = 8, onOpen, onMore, plain }: {
  items: (string | NameItem)[]; total?: number; max?: number; onOpen?: (k: string) => void; onMore?: () => void; plain?: boolean;
}) {
  const [all, setAll] = useState(false);
  if (!items.length && total <= 0) return null;
  const xs = items.map((x) => (typeof x === "string" ? { key: x } as NameItem : x));
  const shown = all ? xs : xs.slice(0, max), rest = total - shown.length;
  const more = `+${rest.toLocaleString("en-US")} more`;
  return (
    <span className="ae-names">
      {shown.map((x) => {
        const open = plain ? undefined : x.open ?? (onOpen && (() => onOpen(x.key)));
        return (
          <span key={x.key} className="ae-names-i">
            {open ? <button type="button" className="ae-link ae-mono" title={x.key} onClick={open}>{x.label ?? x.key}</button>
              : <span className="ae-mono" title={x.key}>{x.label ?? x.key}</span>}
            {x.n != null && <span className="ae-muted">{x.n}</span>}
          </span>
        );
      })}
      {rest > 0 && (plain ? <span className="ae-muted">{more}</span>
        : onMore ? <button type="button" className="ae-link ae-names-more" onClick={onMore}>{more} →</button>
        : !all && xs.length > shown.length ? <button type="button" className="ae-link ae-names-more" onClick={() => setAll(true)}>{more}</button>
        : <span className="ae-muted">{more}</span>)}
    </span>
  );
}
