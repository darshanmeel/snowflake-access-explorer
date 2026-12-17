// Pieces shared by the pages: pickers, load/error frame, graph card, findings, data views, usage.
import { useEffect, useState, type ReactNode } from "react";
import { clearCache, get, useApi, type ApiFail, type State } from "../api/client";
import type { Banner as B, BuiltinOn, ListItem, Meta, Note, Page, RiskItem, Sees, Finding, Graph as G, Refs, Severity, StateWhy, UsageCard } from "../api/types";
import { Banner, Card, Combo, copyText, DataTable, EmptyState, FindingList, Graph, PathText, RiskStrip, Toggle, Waiting, type Column } from "../components";
import { useApp, useOpen } from "../ctx";
import { PagedTable } from "./paged";
import { changeOfPath, WhatIfButton } from "./Whatif";
import type { CardHelp } from "../components";
import { HELP } from "./help";

export function col<R>(key: string, label: string, get: Column<R>["get"], more: Partial<Column<R>> = {}): Column<R> {
  return { key, label, get, ...more };
}

/** Shared data with nobody picked yet: the page waits for a pick instead of answering for someone chosen for it, and
 * offers where to start (server.starters: most findings, most read sensitive objects, the tables feeding the most). */
export function PickFirst({ what = "a person or role", of, onPick }: { what?: string; of?: "users" | "roles" | "objects" | "lineage"; onPick?: (id: string) => void }) {
  const c = useApp();
  const s = useApi<{ items: ListItem[] }>(of && onPick ? "list" : null, { view: c.view, what: "starters", of: of ?? null });
  const xs = s.data?.items ?? [];
  return (
    <EmptyState title={`Pick ${what}`}>
      {xs.length > 0 && onPick ? <span className="ae-starters"><span className="ae-muted">Start with:</span>
        {xs.map((x) => <button key={x.id} type="button" className="ae-chip ae-chip-plain" onClick={() => onPick(x.id)} title={x.note ?? undefined}>
          <span className="ae-mono">{x.name}</span> <span className="ae-muted ae-small">{x.note}</span></button>)}</span>
        : <>Search in the box above, or open any page on the left.</>}
    </EmptyState>
  );
}

/** Loading / error frame around a page's answer. */
export function Load<T>({ s, children, wait }: { s: State<T>; children: (d: T) => ReactNode; wait?: string }) {
  if (s.error) return <ErrorBox e={s.error} />;
  if (!s.data) return <Waiting what={wait} />;
  return <div className={s.loading ? "ae-fade" : undefined}>{children(s.data)}</div>;
}

export function ErrorBox({ e }: { e: ApiFail }) {
  const c = useApp();
  if (e.detail === "mine_not_loaded") return <Banner tone="warn" title="My access is not loaded">Use "Load my access" in the top bar.</Banner>;
  if (e.detail === "shared_unreadable")
    return (
      <Banner tone="bad" title="The shared snapshot cannot be read" lines={[e.message]}>
        {c?.meta?.mine_available !== false && <p>You can still look at your own access: switch to "My access" in the top bar.</p>}
        <button className="ae-btn" onClick={clearCache}>Try again</button>
      </Banner>
    );
  if (e.detail === "builtin_hidden")
    return (
      <Banner tone="warn" title="Snowflake's built-in grants are hidden" lines={[e.message]}>
        <button type="button" className="ae-btn" onClick={() => c.set({ builtin: "1" })}>Show them</button>
      </Banner>
    );
  return <Banner tone={e.status === 404 ? "warn" : "bad"} title={e.status === 404 ? "Not found" : "Something went wrong"} lines={[e.message]} />;
}

/** The note of a source that was not read (UNAVAILABLE), or with partly also one read only in part, else null: what
 * it feeds is then unknown, never "none" or 0. */
export function unread(m: Meta, key: string, partly = false): Note | null {
  const n = m.notes.find((x) => x.key === key);
  if (m.sources[key] === "UNAVAILABLE") return n ?? { key, title: `${key.replace(/_/g, " ")} not read`, meaning: "", fix: null, raw: "" };
  return partly && n ? n : null;
}

/** Walks stopped at the hop limit (capped): a missing path may be one of them, so a No is not conclusive. */
export function CutBanner({ capped, no }: { capped: string[]; no?: boolean }) {
  const c = useApp();
  if (!capped.length) return null;
  return <Banner tone="warn" title={no ? "Not conclusive: some walks were cut" : "Some walks were cut"}
    lines={[`Chains longer than ${c.meta.limits.max_hops} hops were stopped: ${capped.slice(0, 5).join(", ")}${capped.length > 5 ? ` and ${capped.length - 5} more` : ""}`]} />;
}

/** The risk strip at the top of a page; quiet: no "No risks found" line (Can they? shows it only when there is one). */
export function Risks({ list, quiet = false }: { list: RiskItem[] | null | undefined; quiet?: boolean }) {
  const c = useApp();
  if (!list || (quiet && !list.length)) return null;
  return <RiskStrip items={list} onOpen={(l) => c.nav(l.page as Page, l.params)} />;
}

/** Can they? and Who has access: built-in grants left out of this answer, with the switch that brings them in. */
export function BuiltinNote({ b }: { b: BuiltinOn | null | undefined }) {
  const c = useApp();
  const on = c.params.builtin === "1";
  if (!b && !on) return null;
  return (
    <Banner title={on ? "Snowflake's built-in grants are included"
      : `${b!.grants === 1 ? "1 built-in grant" : `${b!.grants} built-in grants`} here ${b!.grants === 1 ? "is" : "are"} left out of this answer`}
      lines={on ? [] : [`Held by ${b!.roles.slice(0, 5).join(", ")}${b!.roles.length > 5 ? ` and ${b!.roles.length - 5} more` : ""}`]}>
      <Toggle label="Show built-in grants" on={on} onPick={(v) => c.set({ builtin: v ? "1" : null })} />
    </Banner>
  );
}

export function Banners({ list }: { list: B[] }) {
  const c = useApp();
  return (
    <>
      {list.map((b, i) => (
        <Banner key={i} tone={b.tone} title={b.title} lines={b.lines}>
          {b.links?.map((l) => (
            <button key={l.label} className="ae-link" onClick={() => c.nav(l.page, l.params)}>{l.label}</button>
          ))}
        </Banner>
      ))}
    </>
  );
}

const KIND_SHORT: Record<string, string> = { user: "user", functional: "functional", technical: "technical", group: "group role",
  database_role: "database role", admin: "admin role", object: "object" };

/** Pick one value from a long list: the server searches as you type (what= users / roles / objects or a comma list,
 * 50 hits a keystroke, never the whole account), or `options` when the list is already small (holders on What if).
 * onPick gets the item too: its kind tells a user from a role of the same name. */
export function Pick({ label, value, what, params, options, onPick, width = 240, user }: {
  label: string; value: string; what?: string; params?: Record<string, string | undefined>; options?: string[];
  onPick: (v: string, item: ListItem) => void; width?: number;
  user?: boolean; // the shown value is a user (true) or a role: users and roles share names, so the same id can be a new pick
}) {
  const c = useApp();
  const search = (q: string): Promise<ListItem[]> => options
    ? Promise.resolve(options.filter((o) => o.toLowerCase().includes(q.toLowerCase())).slice(0, 50).map((o) => ({ id: o, name: o, kind: null, type: null, status: null })))
    : get<{ items: ListItem[] }>("list", { what: what ?? "objects", q, limit: "50", view: c.view, builtin: c.params?.builtin, ...params }).then((r) => r.items);
  return (
    <label className="ae-field">
      <span>{label}</span>
      {/* keyed by what it searches: a picker reused on another page or type never shows the last one's list */}
      <Combo<ListItem> key={`${what}|${c.params?.builtin ?? ""}|${JSON.stringify(params ?? {})}|${options ? "o" : ""}`} label={label} value={value} width={width}
        placeholder="type to search" search={search} keyOf={(i) => i.id}
        onPick={(i) => { if (i.id !== value || (user !== undefined && (i.kind === "user") !== user)) onPick(i.id, i); }}
        render={(i) => <><span className="ae-mono">{i.id}</span>{(i.kind || i.type) && <span className="ae-muted">{i.kind && i.kind !== "object" ? KIND_SHORT[i.kind] ?? i.kind : (i.type ?? "").toLowerCase()}</span>}{i.note && <span className="ae-muted ae-small">{i.note}</span>}{i.status && i.status !== "active" && <span className="ae-pick-status">{i.status}</span>}</>} />
    </label>
  );
}

export function Sel({ label, value, options, onPick }: {
  label: string; value: string; options: [string, string][]; onPick: (v: string) => void;
}) {
  return (
    <label className="ae-field">
      <span>{label}</span>
      <select className="ae-input" value={value} onChange={(e) => onPick(e.target.value)}>
        {options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
      </select>
    </label>
  );
}

export function Tog({ label, on, onPick, help }: { label: string; on: boolean; onPick: (v: boolean) => void; help?: string }) {
  return (
    <label className="ae-field ae-check" title={help}>
      <input type="checkbox" checked={on} onChange={(e) => onPick(e.target.checked)} /> {label}
    </label>
  );
}


export const Controls = ({ children }: { children: ReactNode }) => <div className="ae-controls">{children}</div>;

/** One query to copy and run in Snowflake yourself. */
export function SqlBox({ title, sql }: { title?: string; sql: string }) {
  const [done, setDone] = useState("");
  return (
    <div className="ae-sqlbox">
      <div className="ae-sqlbox-h">{title && <b>{title}</b>}
        <button type="button" className="ae-btn" onClick={() => copyText(sql).then((ok) => { setDone(ok ? "Copied" : "Select and copy"); setTimeout(() => setDone(""), 1500); })}>{done || "Copy SQL"}</button></div>
      <pre tabIndex={0}>{sql}</pre>
    </div>
  );
}

/** The SQL behind a page (top bar "SQL", or a card's </> mark): every query, commented, with the SET lines
 * filled in for what the page shows, to run in Snowflake with your own role. */
export function SqlPanel({ page, params, onClose, hint = "" }: { page: string; params: Record<string, string | undefined>; onClose: () => void; hint?: string }) {
  const s = useApi<{ page: string; queries: { title: string; sql: string }[] }>("sql", { ...params, page });
  // the card it was opened from leads: queries whose title or comment share the most words with the card's title
  const words = hint.toLowerCase().split(/[^a-z0-9_]+/).filter((w) => w.length > 3);
  const score = (q: { title: string; sql: string }) => { const t = (q.title + " " + q.sql.slice(0, 500)).toLowerCase(); return words.filter((w) => t.includes(w)).length; };
  useEffect(() => { const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); }; addEventListener("keydown", k); return () => removeEventListener("keydown", k); }, [onClose]);
  return (
    <div className="ae-sqlpanel" role="dialog" aria-label="SQL behind this page">
      <div className="ae-sqlpanel-h"><div><h2>SQL behind this page</h2>
        <p className="ae-muted">Read-only queries over SNOWFLAKE.ACCOUNT_USAGE. Change the SET lines and run them in a worksheet with your own role; without access Snowflake says so. The app never runs them.</p></div>
        <button type="button" className="ae-btn" onClick={onClose}>Close</button></div>
      {hint && <p className="ae-sqlpanel-for">For <b>{hint}</b>: the closest queries first.</p>}
      <Load s={s}>{(d) => <>{[...d.queries].map((q, i) => ({ q, i, n: score(q) })).sort((a, b) => b.n - a.n || a.i - b.i)
        .map(({ q }) => <SqlBox key={q.title} title={q.title} sql={q.sql} />)}</>}</Load>
    </div>
  );
}

/** quiet: the page's own answer is its headline; the name is for screen readers (the menu shows it). */
export function Head({ title, sub, right, quiet = false }: { title: ReactNode; sub?: ReactNode; right?: ReactNode; quiet?: boolean }) {
  return (
    <div className={`ae-pagehead${quiet ? " ae-pagehead-quiet" : ""}`}>
      <div>{quiet ? <h2 className="ae-sr">{title}</h2> : <h2>{title}</h2>}{!quiet && sub && <p className="ae-muted">{sub}</p>}</div>
      {right}
    </div>
  );
}

/** A graph's lean= parameter: without PUBLIC, databases and schemas, future grants; every=1 in the URL draws them. */
export const lean = (c: ReturnType<typeof useApp>) => (c.params.every || c.params.builtin === "1" ? null : "1");

/** The page's main graph with its Show only this. Over-big summaries offer "draw all"; schema / type filters show as a
 * removable chip row. param: the URL param of its focus (a page with two graphs: one each, so a focus in one never
 * narrows the other), sent to the server as focus=. leans: a person's or role's graph, asked with lean=. */
export function GraphCard({ g, title, refs, param = "focus", leans, help }: { g: G | null; title?: string; refs?: Refs; param?: string; leans?: boolean; help?: CardHelp }) {
  const c = useApp();
  const o = useOpen(refs);
  if (!g) return null;
  const filters = (["schema", "otype"] as const).filter((k) => c.params[k]);
  return (
    <Card help={help} title={title ?? g.title} sub={<>{g.header}{leans && (g.header.includes("left out:") || c.params.every) && <> · <button type="button" className="ae-link" onClick={() => c.set({ every: c.params.every ? null : "1" })}>{c.params.every ? "Leave out PUBLIC, schemas and future grants" : "Show them"}</button></>}</>}
      right={g.level === "summary" && !g.full ? <button className="ae-btn" onClick={() => c.set({ full: "1" })}>Draw all</button>
        : c.params.full ? <button className="ae-btn" onClick={() => c.set({ full: null })}>Fold again</button> : undefined}>
      {filters.length > 0 && (
        <div className="ae-graph-open">
          Showing
          {filters.map((k) => <button key={k} className="ae-chip ae-chip-plain" onClick={() => c.set({ [k]: null })}>{k === "otype" ? "type" : c.params[k]!.includes(".") ? "schema" : "database"} {c.params[k]} ×</button>)}
        </div>
      )}
      {g.note && <p className="ae-graph-note">{g.note}</p>}
      {g.nodes.length > 3 && !g.focus && <p className="ae-graph-hintbar">Click a box to show only what passes through it; a folded box opens.</p>}
      <Graph graph={g} theme={c.theme} onNodeClick={o.node} onOnly={(id) => c.set({ [param]: id }, { push: true, stay: true })}
        onRules={(id) => c.nav("rules", { grantee: id.replace(/ \(user\)$/, "") })} />
    </Card>
  );
}

export function PathCell({ path, refs }: { path: string[]; refs: Refs }) {
  const o = useOpen(refs);
  return <PathText path={path} kinds={refs.kinds} onOpen={o.open} />;
}

export const pathCol = <R extends { path?: string[] | null }>(refs: Refs, label = "Path"): Column<R> =>
  col<R>("path", label, (r) => (r.path ?? []).join(" > "), { render: (r) => (r.path ? <PathCell path={r.path} refs={refs} /> : null), wrap: "nowrap" });

export function NameLink({ id, refs, label }: { id: string; refs: Refs; label?: string }) {
  const o = useOpen(refs);
  const k = refs.kinds[id] ?? "plain";
  return <button className={`ae-link ae-k-${k}`} onClick={() => o.open(id)} title={id}>{label ?? id}</button>;
}

// a new scope: a focused or picked box may not be in it
const UNFOCUS = { focus: null, sel: null, tfocus: null, afocus: null };

const SCOPE: [string, string][] = [["on", "object"], ["priv", "privilege"]]; // schema / otype: the graph card shows them

/** Database or schema filter of a person's or role's privileges (schema=: a database name or DB.SCHEMA), every tab. */
export function ScopePick() {
  const c = useApp();
  return (
    <>
      <Pick label="Database or schema" value={c.params.schema ?? ""} what="databases,objects" params={{ type: "SCHEMA" }} onPick={(v) => c.set({ schema: v, ...UNFOCUS })} />
      {c.params.schema && <button type="button" className="ae-chip ae-chip-plain" onClick={() => c.set({ schema: null, ...UNFOCUS })} aria-label="Clear database or schema">Clear ×</button>}
    </>
  );
}

/** The filters this page carries in its URL, as chips: × removes one. Keeps a picked object or schema from silently
 * narrowing other tabs. */
export function ScopeChips() {
  const c = useApp();
  const on = SCOPE.filter(([k]) => c.params[k]);
  if (!on.length) return null;
  return (
    <div className="ae-graph-open">
      Showing only
      {on.map(([k, w]) => <button key={k} className="ae-chip ae-chip-plain" onClick={() => c.set({ [k]: null })}>{w} {c.params[k]} ×</button>)}
      {on.length > 1 && <button className="ae-link" onClick={() => c.set(Object.fromEntries(on.map(([k]) => [k, null])))}>clear all</button>}
    </div>
  );
}

/** Rule findings of a user, role or object: compact "High 2 · Medium 1" that opens the severity tabs in place. */
/** A user's or role's findings: the worst ones the server sent (`total` counts all, `sev` per severity), the rest of
 * the subject's own on Risks & fixes. */
export function Findings({ list, total = list.length, sev, grantee, of, refs }: { list: Finding[]; total?: number; sev?: Partial<Record<Severity, number>>; grantee?: string; of?: "user" | "role"; refs: Refs }) {
  const c = useApp();
  const o = useOpen(refs);
  if (!list.length) return null;
  const more = total > list.length && (
    <p className="ae-muted">The worst {list.length} of {total} findings.{grantee && <> <button type="button" className="ae-link" onClick={() => c.nav("rules", { grantee, ...(of && { of }), sev: "all" })}>All {total} on Findings</button></>}</p>);
  return (
    <section className="ae-card ae-card-tight">
      <FindingList list={list} compact kinds={refs.kinds} onOpen={o.open} onRule={(num) => c.nav("rules", { rule: num })} sev={sev} more={more}
        whatIf={(p) => { const ch = changeOfPath(p, refs.kinds); return ch && <WhatIfButton ch={[ch]} />; }} />
    </section>
  );
}

const tone = (s: string) => (s === "masked" || s === "none" ? "ae-st-masked" : s === "clear" || s === "all" ? "ae-st-clear" : "ae-st-unknown");

/** A state chip (clear / masked / all / filtered / unknown) with its reason on hover. */
const WORD: Record<string, string> = { clear: "visible", masked: "masked", all: "all rows", filtered: "filtered rows", none: "no rows", unknown: "unknown" };
export const StateTag = (x: StateWhy<string>) => <span className={`ae-st ${tone(x.state)}`} title={x.reason}>{WORD[x.state] ?? x.state}</span>;

interface VRow { object: string; item: string; state: string; reason: string }

/** What a role or user sees in each object they can read: columns clear or masked, rows all or filtered. The server
 * pages it by object (v_offset); the CSV asks for every one. */
export function DataViews({ s, path, title = "What they see when they read" }: { s: Sees | null; path: string; title?: string }) {
  if (!s?.total) return null;
  const flat = (x: Sees): VRow[] => x.rows.flatMap((v) => [
    ...v.columns.map((c) => ({ object: v.object, item: c.column, state: c.state as string, reason: c.reason })),
    { object: v.object, item: "(rows)", state: v.rows.state as string, reason: v.rows.reason + (v.rows.condition ? ` · ${v.rows.condition}` : "") },
  ]);
  return (
    <Card help={HELP["common.protect"]} title={title} sub={`Only objects with sensitive columns or row policies · ${s.total} objects`}>
      <PagedTable path={path} at="v_offset" total={s.total} offset={s.offset} pick={(d: { can_read: Sees | null }) => (d.can_read ? flat(d.can_read) : [])}
        csv="data_views.csv" rows={flat(s)}
        columns={[
          col("o", "Object", (r: VRow) => r.object, { wrap: "wrap" }),
          col("i", "Column", (r: VRow) => r.item),
          col("s", "State", (r: VRow) => r.state, { render: (r: VRow) => StateTag(r) }),
          col("r", "Why", (r: VRow) => r.reason, { wrap: "wrap" }),
        ]} />
    </Card>
  );
}

const USE = { used: "used", secondary: "used as secondary", unused: "not used" } as const;

/** Every role granted to the user straight: held against used (bar = share of queries), unused first as candidates to
 * remove, with what removing it takes away; warehouses on one line. */
export function Usage({ u, refs }: { u: UsageCard; refs?: Refs }) {
  const o = useOpen(refs);
  const max = Math.max(1, ...u.roles.map((r) => r.queries));
  return (
    <Card help={HELP["common.roleuse"]} title="Role usage" sub={u.source}>
      {!u.readable ? <p className="ae-muted">Query history is not readable with this role, so use is unknown.</p> : (
        <>
          <div className="ae-usage">
            {u.roles.map((r) => (
              <div key={r.role} className={`ae-use ae-use-${r.status}`}>
                <button className={`ae-chip ae-chip-${r.kind}`} onClick={() => o.open(r.role)}>{r.role}</button>
                <span className="ae-use-bar"><span style={{ width: `${(100 * r.queries) / max}%` }} /></span>
                <span className="ae-use-n">{r.queries ? `${r.queries} queries` : ""}</span>
                <span className="ae-muted">{r.last_used ? `last ${r.last_used.slice(0, 10)}` : ""}</span>
                <span className={`ae-tag ae-tag-${r.status === "unused" ? "warn" : "ok"}`}>
                  {r.status === "unused" ? `not used in ${u.days} days · candidate to remove` : USE[r.status]}{r.default ? " · default" : ""}
                </span>
                {r.takes != null && <span className="ae-muted">{r.takes ? `removing it takes away ${r.takes} object${r.takes === 1 ? "" : "s"}` : "removing it takes nothing away"}</span>}
              </div>
            ))}
          </div>
          {u.warehouses.length > 0 && <p className="ae-muted">Warehouses: {u.warehouses.map((w) => `${w.name} (${w.queries})`).join(" · ")}</p>}
        </>
      )}
    </Card>
  );
}
