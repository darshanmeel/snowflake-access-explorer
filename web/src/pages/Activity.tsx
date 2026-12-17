// Activity tab, laid out as an access log and shaped by what is open: a table or view (who used it and how), a
// Streamlit app (who opened it, who could, who saw its owner's sensitive data), a database or schema (every object in
// it), a warehouse (who ran queries on it), a person or a role (the objects they used). Sections: off-hours use, hours
// of use (UTC, working hours on a slider), objects busiest first, an object in detail (clients, statements, role x
// client, per day), who used it, sensitive data seen, grant paths, every query as copy-only SQL, the checks.
// ACCESS_HISTORY + QUERY_HISTORY + SESSIONS metadata only, never query text.
import { HELP } from "./help";
import { createContext, Fragment, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useApi } from "../api/client";
import type { ActivityBy, ActivityKey, ActivityPage, ActivityRow, ActivitySensitive, ChangedBy, Inferred, Readers, Through } from "../api/types";
import { Fold, Banner, Card, CodeOutput, copyText, DataTable, DayStack, EmptyState, FilterChips, KindPick, NameList, own, Pager, Tabs, type TabItem } from "../components";
import { useApp } from "../ctx";
import { col, GraphCard, Load } from "./common";
import { FileSections } from "./Files";

const LABEL: Record<ActivityKey, string> = { user: "User", role: "Role", client: "Client", type: "Statement", object: "Table" };
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;
const fmt = (n: number) => n.toLocaleString("en-US");
const sum = (b: ActivityBy) => b.read + b.write + b.ddl;
const ROWS = { all: "all rows", filtered: "filtered rows", none: "no rows", unknown: "rows unknown" } as const;
const ACT = { WRITE: "var(--ae-e_write)", READ: "var(--ae-warn_ink)", DDL: "var(--ae-ok_ink)" } as const;
const ACT_LABEL = { WRITE: "Writes", READ: "Reads", DDL: "DDL" } as const;
const ACTS = ["WRITE", "READ", "DDL"] as const;
type Work = { start: number; end: number; tz: number }; // business hours, local; tz: local = UTC + tz hours
type Open = (k: ActivityKey, v: string) => void;
/** Off-hours queries of a row: weekends, plus weekday hours outside [start, end) local time (UTC + tz). */
/** Queries outside business hours by people by hand: a service user, an app, a procedure or task run is scheduled
 * work, not off-hours use (on a big account most rows are). Rows already in business time (localize). */
export const offOf = (r: Pick<ActivityRow, "hours" | "weekend"> & Partial<Pick<ActivityRow, "kind" | "run_by">>, w: Work) =>
  (r.kind && r.kind !== "person") || r.run_by?.length ? 0
    : r.weekend + r.hours.reduce((n, v, h) => n + (h < w.start || h >= w.end ? v : 0), 0);

/** Rows moved from UTC to business time (UTC + tz hours): each query to its local day and hour (dh), weekends by the
 * local day; queries shifted out of the window at either end drop out, and those before day `from`. */
export function localize(rows: ActivityRow[], tz: number, first: string, days: number, from = 0): ActivityRow[] {
  if (!tz && !from) return rows;
  const wd0 = new Date(first + "T00:00:00Z").getUTCDay();
  const firstDay = (daily: number[], was: string) => { // of the days kept
    const i = daily.findIndex(Boolean);
    return i < 0 ? was : new Date(Date.parse(first + "T00:00:00Z") + i * 864e5).toISOString().slice(0, 10);
  };
  return rows.map((r) => {
    if (!r.dh?.length) { // a snapshot from before hours were kept: days only, the hours in the same share
      if (!from) return r;
      const left = r.daily.map((v, i) => (i < from ? 0 : v)), n = left.reduce((a, v) => a + v, 0), f = r.queries ? n / r.queries : 0;
      const cut = (xs: number[]) => xs.map((v) => Math.round(v * f));
      return { ...r, daily: left, first_day: firstDay(left, r.first_day), queries: n, days: left.filter(Boolean).length, hours: cut(r.hours), weekend: Math.round(r.weekend * f), weekend_hours: cut(r.weekend_hours) };
    }
    const daily = Array(days).fill(0) as number[], hours = Array(24).fill(0) as number[], wh = Array(24).fill(0) as number[];
    for (const [i, h, n] of r.dh) {
      const t = i * 24 + h + tz, di = Math.floor(t / 24), lh = ((t % 24) + 24) % 24;
      if (di < from || di >= days) continue;
      daily[di] += n;
      ([0, 6].includes((wd0 + di) % 7) ? wh : hours)[lh] += n;
    }
    const weekend = wh.reduce((a, v) => a + v, 0);
    return { ...r, daily, first_day: firstDay(daily, r.first_day), hours, weekend, weekend_hours: wh, queries: daily.reduce((a, v) => a + v, 0), days: daily.filter(Boolean).length };
  }).filter((r) => r.queries > 0);
}
/** "UTC+2", "UTC−5", "UTC+0". */
const tzl = (w: Work) => `UTC${w.tz < 0 ? "−" : "+"}${Math.abs(w.tz)}`;
/** Business hours as text: "07:00–19:00 UTC+2". */
const biz = (w: Work) => `${hh(w.start)}–${hh(w.end)} ${tzl(w)}`;
/** "3 Nov"; "–" for a missing or unreadable day. */
export const short = (d?: string | null) => { const t = Date.parse((d ?? "").slice(0, 10) + "T00:00:00Z"); return Number.isNaN(t) ? "–" : new Date(t).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" }); };
const hh = (h: number) => `${String(h).padStart(2, "0")}:00`;
const initials = (n?: string | null) => { const w = (n ?? "").split(/[_\s.]+/).filter(Boolean); return ((w[0]?.[0] ?? "") + (w[1]?.[0] ?? w[0]?.[1] ?? "")).toUpperCase(); };

export function ActivityTab({ what, name, user }: { what: "object" | "user" | "role"; name: string; user?: string }) {
  const c = useApp();
  const s = useApi<ActivityPage>("activity", { view: c.view, builtin: c.params.builtin, [what === "object" ? "name" : what]: name, as: user, focus: c.params.afocus, kinds: c.params.kinds });
  return <Load s={s}>{(d) => <>{d.user && <Only d={d} />}<Activity d={d} /></>}</Load>;
}

/** The object page's "Access for" person narrows the tab to their use; one click shows everyone again. */
function Only({ d }: { d: ActivityPage }) {
  const c = useApp();
  return (
    <div className="ae-row">
      <span className="ae-chip ae-chip-plain">Only {d.user}'s use</span>
      <button type="button" className="ae-btn" onClick={() => c.set({ as: null })}>All users</button>
    </div>
  );
}

/** One line for the "Access for" strip: what this person did on the object in the activity window. */
export function UseLine({ name, user }: { name: string; user: string }) {
  const c = useApp();
  const s = useApi<ActivityPage>(user ? "activity" : null, { view: c.view, builtin: c.params.builtin, name, as: user, kinds: c.params.kinds });
  const d = s.data;
  if (!d || d.what === "warehouse") return null;
  if (!d.available) return <span className="ae-muted" title={d.reason ?? ""}>Use: –</span>;
  const n = d.daily!.reduce((a, v) => a + v, 0);
  if (!n) return <span className="ae-muted">Not used in {d.days} days</span>;
  const last = d.by!.user[0]?.last.slice(0, 10);
  return (
    <button type="button" className="ae-link" onClick={() => c.nav("object", { name, show: "activity", as: user, ...(c.params.builtin && { builtin: c.params.builtin }) })}>
      {d.likely && d.rows!.every((r) => r.likely) ? "Likely used" : "Used"}: {n} quer{n === 1 ? "y" : "ies"} in {d.days} days as {d.by!.role.map((r) => r.key).join(", ")} ({d.by!.client.map((r) => r.key).join(", ")}), last {last}
    </button>
  );
}

/** The SQL behind each section (activity_page section_sql), by section key. */
const SectionSql = createContext<Record<string, string>>({});

/** A section card; sql: the key of the query behind it, shown on its SQL button. */
function Sec({ title, sub, right, children, id, sql, help }: { title: ReactNode; sub?: ReactNode; right?: ReactNode; children: ReactNode; id?: string; sql?: string; help?: string }) {
  return <div id={id}><Card title={title} sub={sub} right={right} sql={useContext(SectionSql)[sql ?? ""]} help={HELP[`activity.${help ?? sql}`]}>{children}</Card></div>;
}

function Seg<K extends string>({ value, items, onPick, label }: { value: K; items: [K, string][]; onPick: (k: K) => void; label: string }) {
  return <FilterChips label={label} value={value} onPick={(k) => onPick(k as K)} items={items.map(([key, l]) => ({ key, label: l }))} />;
}

function Tile({ label, value, cap, tone, children }: { label: ReactNode; value: ReactNode; cap?: ReactNode; tone?: "warn" | "bad" | null; children?: ReactNode }) {
  return <div className={`ae-log-tile${tone ? ` ae-tone-${tone}` : ""}`}><span className="ae-log-tl">{label}</span><span className="ae-log-tv">{value}</span>{cap != null && <span className="ae-muted">{cap}</span>}{children}</div>;
}

const TOP = 3; // names listed in a tile; the rest are "+N more", in the section the tile links to

/** The first names of a tile as links, each with its count, then "+N more" to the section with all of them. */
function TileList({ items, onItem, more }: { items: { key: string; n: number }[]; onItem: (k: string) => void; more: string }) {
  if (!items.length) return null;
  return (
    <>
      <ul className="ae-tile-ul">
        {items.slice(0, TOP).map((x) => (
          <li key={x.key}><button type="button" className="ae-link ae-mono" title={x.key} onClick={() => onItem(x.key)}>{x.key}</button><span className="ae-muted">{fmt(x.n)}</span></li>
        ))}
      </ul>
      <a className="ae-link" href={more}>{items.length > TOP ? `+${items.length - TOP} more` : "Details"} →</a>
    </>
  );
}

function Activity({ d: raw }: { d: ActivityPage }) {
  const c = useApp();
  const [work, setWork] = useState<Work>({ ...(raw.work ?? { start: 7, end: 19 }), tz: 0 });
  const [period, setPeriod] = useState((raw.days ?? 60) > 30 ? "30" : String(raw.days ?? 60)); // days back; the whole window is the last choice
  const all = raw.days ?? 60, from = Math.max(0, all - Number(period));
  // everything below sees the rows of the period in business time: days, hours, weekends and off-hours follow the slider
  const d = useMemo(() => {
    if (!raw.rows || (!work.tz && !from) || Number.isNaN(Date.parse(raw.first ?? ""))) return raw;
    const rows = localize(raw.rows, work.tz, raw.first!, all, from).sort((x, y) => y.queries - x.queries);
    const zero = Array(all).fill(0) as number[];
    const by = { ...raw.by! };
    if (from) for (const k of Object.keys(by) as ActivityKey[]) by[k] = combine(rows, [k]);
    return { ...raw, rows, by, daily: rows.reduce((t, r) => t.map((v, i) => v + r.daily[i]), zero),
      ddl: localize(raw.ddl ?? [], work.tz, raw.first!, all, from) };  // the server's list has every change, not only the rows sent
  }, [raw, work.tz, from]);
  // each section's SQL with the slider's business time filled in
  const secSql = useMemo(() => Object.fromEntries(Object.entries(raw.section_sql ?? {}).map(([k, v]) => [k, v.replace("SET TZ_HOURS = 0;", `SET TZ_HOURS = ${work.tz};`)])), [raw.section_sql, work.tz]);
  const open: Open = (k, v) => k === "object" ? c.nav("object", { name: v, show: "activity" })
    : k === "user" ? c.nav("access", { user: v, show: "activity" }) : k === "role" && v !== "–" && v !== UNKNOWN_ROLE ? c.nav("access", { role: v, show: "activity" }) : undefined;
  if (d.what === "warehouse") return <Warehouse d={d} />;
  if (!d.available || Number.isNaN(Date.parse(d.first ?? ""))) return <div className="ae-log"><Card><EmptyState title="– No table activity" art="wait">{d.reason}</EmptyState></Card><FileSections d={d} open={open} /></div>;
  const rows = d.rows!;
  if (!raw.rows!.length) return (
    <div className="ae-log">
      {d.what === "app" && d.app && <AppViewers d={d} />}
      <Card><EmptyState title={d.note ? "Activity partly read" : d.through?.n || d.inferred ? "No direct use" : "No table use"} art={d.note ? "wait" : "clear"}>{d.note && <>{d.note}. </>}
        {d.what === "user" || d.what === "role" ? `${d.name} touched no table or view in ACCESS_HISTORY` : d.user ? `${d.user} did not use ${d.name}` : d.through?.n || d.inferred ? `No query named ${d.name}` : `Nothing used ${d.name}`} between {d.first} and {d.last}.
        {(d.what === "user" || d.what === "role") && " Admin and other statements (GRANT, SHOW, CREATE USER, ...) are not recorded here."}
        {d.admin && <> <button type="button" className="ae-link" onClick={() => c.nav("rules", { rule: "26" })}>Rule 26: admin role used on data</button>.</>}
        {d.kind && !["TABLE", "VIEW", "MATERIALIZED VIEW", "DYNAMIC TABLE", "EXTERNAL TABLE", "STREAMLIT", "DATABASE", "SCHEMA", "STAGE", "FUNCTION"].includes(d.kind)
          && ` Snowflake records table and view use in ACCESS_HISTORY; a ${d.kind.toLowerCase()} may not show up there. Who can use it is under Who.`}</EmptyState></Card>
      {d.readers && <ReadersCard r={d.readers} open={open} />}
      {d.through && <ThroughCard t={d.through} what={d.what} open={open} />}
      {d.inferred && <InferredCard x={d.inferred} open={open} />}
      <FileSections d={d} open={open} />
    </div>
  );
  const objs = d.by!.object.length, total = d.daily!.reduce((a, v) => a + v, 0);
  const one = d.what === "object" || d.what === "app";
  const days = Math.min(Number(period), all);
  const periods = <label className="ae-pick-s"><span className="ae-sr">Period</span>
    <select className="ae-input" value={period} onChange={(e) => setPeriod(e.target.value)}>
      {([["7", "Last 7 days"], ["30", "Last 30 days"], [String(all), `Last ${all} days`]] as const).filter(([k], i) => i === 2 || Number(k) < all).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
    </select></label>;
  // the log's parts as sub-tabs (URL asub=): Overview has the main figures, each other tab one part in full
  const nf = d.findings?.length ?? 0;
  const subs: TabItem[] = [{ key: "overview", label: "Overview" }, { key: "who", label: "Who and how" },
    ...((d.changed_by?.length ?? 0) > 0 || d.files || (d.file_cmds?.length ?? 0) > 0 || d.runs
      ? [{ key: "files", label: d.files || d.file_cmds?.length ? "Files and loads" : d.runs ? "What it runs" : "What writes it" }] : []),
    ...(d.through?.rows.length || d.inferred ? [{ key: "through", label: "Through views" }] : []),
    { key: "when", label: "When" }, { key: "detail", label: "Detail and SQL" },
    { key: "checks", label: "Checks", count: nf || null, tone: nf ? "bad" : null }];
  const sub = subs.some((t) => t.key === c.params.asub) ? c.params.asub! : "overview";
  return (
    <SectionSql.Provider value={secSql}>
    <div className="ae-log">
      {d.note && <Banner title="Activity partly read" lines={[d.note]} />}
      {rows.length < (d.total ?? 0) && <Banner tone="warn" title={`Detail uses the ${fmt(rows.length)} busiest of ${fmt(d.total!)} rows`}
        lines={["Off-hours, who touched what, hours, the matrix, clients and the object detail count only these rows, so quiet use (often the odd-hours rows) may be missing. Moving the business time recounts the days from them too. The DDL list has every change."]} />}
      <div className="ae-act-head">
        <p className="ae-log-lead">{rows.length ? lead(d, objs, total, days, from) : `No use in the last ${days} days. Pick a longer period.`}</p>
        <span className="ae-act-picks">{periods}<KindPick value={c.params.kinds} onPick={(v) => c.set({ kinds: v })} /></span>
      </div>
      {!rows.length ? null : <>
      <Tabs nav={2} tabs={subs} active={sub} onChange={(k) => c.set({ asub: k === "overview" ? undefined : k }, { stay: true })} />
      {sub === "overview" && d.what === "object" && <ObjOverview d={d} work={work} from={from} days={days} open={open} go={(k) => c.set({ asub: k }, { stay: true })} />}
      {sub === "overview" && d.what !== "object" && <>
        {d.what === "app" ? <AppViewers d={d} /> : <Brief d={d} work={work} days={days} thru={d.readers ? readersIn(d.readers, from).reduce((a, x) => a + x.tn, 0) : 0} />}
        <WithWhat d={d} work={work} open={open} />
        {d.readers && <ReadersCard r={d.readers} from={from} open={open} />}
        {d.findings!.length > 0 && <p className="ae-muted"><button type="button" className="ae-link ae-bad" onClick={() => c.set({ asub: "checks" }, { stay: true })}>{plural(d.findings!.length, "finding")} on this tab</button>: see Checks.</p>}
      </>}
      {sub === "who" && <>
        {d.what === "object" && d.readers && <ReadersCard r={d.readers} from={from} open={open} />}
        {d.what === "object" && <WithWhat d={d} work={work} open={open} />}
        <WhoUsed d={d} work={work} open={open} />
        <Sensitive d={d} />
        {(d.what === "object" || d.what === "user" || d.what === "role") && <Paths d={d} />}
      </>}
      {sub === "files" && <FileSections d={d} open={open} />}
      {sub === "through" && <>
        {d.through && (d.what === "object" ? <ThroughViews t={d.through} r={d.readers} name={d.name} from={from} open={open} />
          : <ThroughCard t={d.through} what={d.what} from={from} open={open} />)}
        {d.inferred && <InferredCard x={d.inferred} open={open} />}
      </>}
      {sub === "when" && <div className="ae-log">
        <div className="ae-log-bar-top">
          <label className="ae-log-slide ae-log-biz"><span className="ae-log-tl">Business time</span><b>{tzl(work)}</b>
            <input type="range" min={-12} max={14} value={work.tz} aria-label="Business time, hours from UTC" onChange={(e) => setWork({ ...work, tz: +e.target.value })} />
            <span className="ae-muted">{hh(work.start)}–{hh(work.end)} local, Monday to Friday · moves every day, hour, weekend and off-hours count on this tab (stored in UTC)</span></label>
        </div>
        {d.what !== "app" && <Tiles d={d} work={work} open={open} from={from} />}
        {one && d.rows?.some((r) => offOf(r, work) > 0) && <OffHours d={d} work={work} open={open} />}
        {!one && <>
          <OffHours d={d} work={work} open={open} />
          <Touched d={d} work={work} open={open} />
          <Hours d={d} work={work} />
        </>}
      </div>}
      {sub === "detail" && <div className="ae-log">
        <p className="ae-muted ae-log-src">Source SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY with QUERY_HISTORY and SESSIONS · {d.first} → {d.last} · days and hours in business time {tzl(work)} · reads, writes and DDL · no query text
          {d.what === "app" && " · the queries this Streamlit app ran for each user; opening it without a table query leaves no row"}
          {!!d.housekeeping && ` · ${fmt(d.housekeeping)} queries on the app itself and its version stage (the runtime describing and listing its files) left out`}
          {!!d.likely && ` · ${fmt(d.likely)} likely: they name no app, but ran as its owner role, which the user does not hold (another app or owner's-rights code of that role looks the same)`}</p>
        <Detail key={period} d={d} work={work} open={open} />
        {d.ddl!.length > 0 && (
          <Sec title="DDL changes" sub="CREATE, REPLACE, ALTER, REFRESH and DROP, newest first." sql="ddl">
            <Plain d={d} rows={d.ddl!} open={open} />
          </Sec>
        )}
        <QuerySql d={d} />
      </div>}
      {sub === "checks" && <Checks d={d} />}
      </>}
    </div>
    </SectionSql.Provider>
  );
}

/** An object's Overview: four figures (who reads it, what writes it, off-hours, checks), the readers next to what
 * changes it (procedure, task or person), then every day of the period with the days a person changed it marked. */
/** days: the period picked; every figure and card names its window (What changes it reads the whole window). */
function ObjOverview({ d, work, from, open, go, days }: { d: ActivityPage; work: Work; from: number; open: Open; go: (k: string) => void; days: number }) {
  const rows = d.rows!, n = (a: string) => rows.filter((r) => r.action === a).reduce((s, r) => s + r.queries, 0);
  const total = rows.reduce((s, r) => s + r.queries, 0), off = rows.reduce((s, r) => s + offOf(r, work), 0);
  const rd = d.readers ? readersIn(d.readers, from) : [];
  const direct = rd.filter((x) => x.dn > 0).length, thru = rd.filter((x) => x.tn > 0).length, both = rd.filter((x) => x.dn > 0 && x.tn > 0).length;
  const cb = d.changed_by ?? [], f = d.findings ?? [];
  const who = (x: ChangedBy) => (x.kind === "direct" ? x.users.join(", ") || "hand" : `${x.kind} ${(x.name ?? "").split(".").pop()}`);
  const top = Math.max(1, ...rd.map((x) => x.dn + x.tn));
  return (
    <>
      <div className="ae-fig4">
        <Tile label={`read it · ${days} days`} value={fmt(rd.length)} cap={rd.length ? `${direct} directly · ${thru} through a view${both ? ` (${both} both)` : ""}` : "no one read it in the period; copies out of it are under Lineage"} />
        <Tile label={`writes · ${days} days`} value={fmt(n("WRITE"))} cap={cb.length ? `by ${cb.slice(0, 2).map(who).join(" and ")}${cb.length > 2 ? ` and ${cb.length - 2} more` : ""}` : `${fmt(n("DDL"))} definition changes`} />
        <Tile label={`outside business hours (${tzl(work)})`} value={fmt(off)} tone={off ? "warn" : null} cap={`${total ? Math.round((100 * off) / total) : 0}% of ${fmt(total)} queries · people by hand, not scheduled runs`} />
        <Tile label={f.length === 1 ? "check to look at" : "checks to look at"} value={fmt(f.length)} tone={f.length ? "bad" : null} cap={f.length ? <button type="button" className="ae-link" onClick={() => go("checks")}>{f[0].title}</button> : "none on this object"} />
      </div>
      <div className="ae-two">
        <Card help={HELP["activity.readers"]} title={`Who reads it · ${days} days`} right={<button type="button" className="ae-link" onClick={() => go("who")}>All {rd.length} in Who and how →</button>}>
          {rd.length ? <ul className="ae-plain ae-readbars">{[...rd].sort((a, b) => b.dn + b.tn - a.dn - a.tn).slice(0, 5).map((x) => (
            <li key={x.user}>
              <button type="button" className="ae-link ae-mono" onClick={() => open("user", x.user)}>{x.user}</button>
              <span className="ae-readbar" aria-hidden><i style={{ width: `${(100 * x.dn) / top}%` }} /><i className="ae-readbar-thru" style={{ width: `${(100 * x.tn) / top}%` }} /></span>
              <b>{fmt(x.dn + x.tn)}</b>
              {(() => { // one short line; the full views and roles on hover, in full under Who and how
                const vs = x.via.filter((v) => v.view).map((v) => tail2(v.view!));
                return <small className="ae-muted" title={[...vs.map((v) => `through ${v}`), ...x.roles].join("\n")}>
                  {[x.dn > 0 && "direct", vs.length === 1 ? `through ${vs[0]}` : vs.length > 1 && `through ${vs.length} views`,
                    x.roles.length === 1 ? x.roles[0] : x.roles.length > 1 && `${x.roles.length} roles`].filter(Boolean).join(" · ")}</small>;
              })()}
            </li>))}</ul> : <p className="ae-muted">No reads in the period.</p>}
          <p className="ae-muted ae-small">Light bar: through a view (counted per view)</p>
        </Card>
        <Card help={HELP["activity.changed_by"]} title={`What changes it · all ${d.days ?? days} days`} sub={(d.days ?? days) > days ? "Every run in the window read, not only the period picked" : undefined} right={cb.length > 0 && <button type="button" className="ae-link" onClick={() => go("files")}>Every run →</button>}>
          {cb.length ? cb.slice(0, 3).map((x) => (
            <div key={`${x.kind}${x.name}${x.users.join()}`} className={`ae-writer${x.kind === "direct" ? " ae-writer-hand" : ""}`}>
              <div><span className="ae-otag">{x.kind === "direct" ? "By hand" : x.kind === "task" ? "Task" : "Procedure"}</span> <b className="ae-mono">{x.kind === "direct" ? x.users.join(", ") : x.name}</b>{x.task && x.task !== x.name && <span className="ae-muted"> (task {x.task.split(".").pop()})</span>}</div>
              <span>{x.types.map(([t, q]) => `${t.toLowerCase()} ${fmt(q)}`).join(" · ")} · {x.kind !== "direct" && x.per_day >= 1 ? `${Math.round(x.per_day)} a day` : `on ${x.days} ${x.days === 1 ? "day" : "days"}`}</span>
              <span className="ae-muted">{fmt(x.rows.inserted)} rows inserted · {fmt(x.rows.updated)} updated{x.rows.deleted ? ` · ${fmt(x.rows.deleted)} deleted` : ""} · last {x.last.slice(0, 16)}</span>
            </div>)) : <p className="ae-muted">{n("WRITE") + n("DDL") ? "Writes recorded without a procedure, task or person attached." : "Nothing wrote to it in the period."}</p>}
        </Card>
      </div>
      <ByType d={d} rows={rows} work={work} brief />
    </>
  );
}

/** Queries, the main client and off-hours use of the period. */
function Brief({ d, work, days, thru = 0 }: { d: ActivityPage; work: Work; days: number; thru?: number }) {
  const rows = d.rows!, n = (a: string) => rows.filter((r) => r.action === a).reduce((s, r) => s + r.queries, 0);
  const total = rows.reduce((s, r) => s + r.queries, 0), off = rows.reduce((s, r) => s + offOf(r, work), 0);
  const cl = d.by!.client;
  const pc = (v: number) => `${total ? Math.round((100 * v) / total) : 0}%`;
  return (
    <div className="ae-log-tiles ae-log-three">
      <Tile label={`queries in ${days} days`} value={fmt(total)} cap={`${fmt(n("READ"))} reads, ${fmt(n("WRITE"))} writes, ${fmt(n("DDL"))} definition changes${thru ? `; reads through views (${fmt(thru)}) are not in this total` : ""}`} />
      <Tile label={`is the main client${cl[0] ? `, ${pc(sum(cl[0]))}` : ""}`} value={cl[0]?.key ?? "–"} cap={cl[0] ? (cl[1] ? `then ${cl.slice(1, 4).map((x) => x.key).join(", ")}` : "the only one") : ""} />
      <Tile label="off-hours, by hand" value={fmt(off)} cap={`${pc(off)} of all · people, not scheduled runs (Hours of use counts every query)`} tone={off ? "warn" : null} />
    </div>
  );
}

const PAIRS: Record<string, [ActivityKey, ActivityKey][]> = {
  user: [["role", "client"], ["object", "client"], ["object", "role"], ["type", "client"]],
  role: [["user", "client"], ["object", "client"], ["user", "object"], ["type", "client"]],
  object: [["user", "client"], ["user", "role"], ["role", "client"], ["type", "client"]],
  app: [["user", "client"], ["user", "object"], ["user", "role"]],
  scope: [["user", "client"], ["user", "role"], ["object", "user"], ["role", "client"]],
};

/** Which client, with which role: one dimension down, another across; red = of these, outside business hours. */
function WithWhat({ d, work, open }: { d: ActivityPage; work: Work; open: Open }) {
  const pairs = PAIRS[d.what] ?? PAIRS.object;
  const [at, setAt] = useState("0");
  const [r, c] = pairs[Number(at)] ?? pairs[0];
  const n = new Map<string, number>(), o = new Map<string, number>(), rt = new Map<string, number>(), ct = new Map<string, number>();
  d.rows!.forEach((x) => {
    const k = `${x[r]}\u0001${x[c]}`;
    n.set(k, (n.get(k) ?? 0) + x.queries); o.set(k, (o.get(k) ?? 0) + offOf(x, work));
    rt.set(x[r], (rt.get(x[r]) ?? 0) + x.queries); ct.set(x[c], (ct.get(x[c]) ?? 0) + x.queries);
  });
  const names = (m: Map<string, number>) => [...m].sort((p, q) => q[1] - p[1]).map(([k]) => k);
  const link = (k: ActivityKey, v: string) => k === "client" || k === "type" ? v
    : <button type="button" className="ae-link ae-mono" title={v} onClick={() => open(k, v)}>{k === "object" ? v.split(".").slice(-2).join(".") : v}</button>;
  return (
    <Sec title="Which client, with which role" sql="matrix">
      <Seg label="Show" value={at} onPick={setAt} items={pairs.map(([p, q], i) => [String(i), `${LABEL[p]} × ${LABEL[q].toLowerCase()}`])} />
      <Heat corner={LABEL[r]} colName={LABEL[c]} rows={names(rt)} cols={names(ct)} color="var(--ae-accent)"
        value={(p, q) => n.get(`${p}\u0001${q}`) ?? 0} off={(p, q) => o.get(`${p}\u0001${q}`) ?? 0} rowHead={(p) => link(r, p)} colHead={(q) => link(c, q)} />
    </Sec>
  );
}

function lead(d: ActivityPage, objs: number, total: number, days: number, from: number): ReactNode {
  const n = d.name;
  const top = (k: ActivityKey) => { const b = d.by![k][0]; return b && total ? { key: b.key, pc: Math.round((100 * sum(b)) / total) } : null; };
  const u = top("user"), ob = top("object");
  if (d.what === "object" && u) return <>{d.readers && <>{readersHead(d.readers, from)} · </>}{d.readers ? "most" : "Most"} queries by {u.key} ({u.pc}%)</>;
  if (d.what === "app") { const ppl = d.by!.user.filter((b) => !d.app?.runtime[b.key]).length;
    return <>The app {n} ran {fmt(total)} queries on {plural(objs, "object")}{ppl ? ` for ${ppl === 1 ? "1 person" : `${ppl} people`}` : ""} in {days} days, with its owner's rights.</>; }
  if (d.what === "scope") return <>{plural(objs, "object")} in {d.kind?.toLowerCase()} {n} {objs === 1 ? "was" : "were"} read or changed {fmt(total)} times in {days} days.</>;
  if (d.what === "role") return <>{n} is used by {plural(d.by!.user.length, "user")}, on {plural(objs, "object")}</>;
  return <>{n} used {plural(objs, "object")}{ob && objs === 1 ? <>: {own(ob.key)}</> : ob && <>, mostly {own(ob.key)} ({ob.pc}%)</>}</>;
}

function Tiles({ d, work, open, from }: { d: ActivityPage; work: Work; open: Open; from: number }) {
  const rows = d.rows!;
  const n = (a: string) => rows.filter((r) => r.action === a).reduce((s, r) => s + r.queries, 0);
  const offU = new Set(rows.filter((r) => offOf(r, work)).map((r) => r.user));
  const offBy = new Map<string, number>();
  rows.forEach((r) => { const k = offOf(r, work); if (k) offBy.set(r.user, (offBy.get(r.user) ?? 0) + k); });
  const busy = d.by!.object[0];
  return (
    <div className="ae-log-tiles">
      {d.what === "object" ? <>
        <Tile label="Reads" value={fmt(n("READ"))} cap={`${d.readers ? readersHead(d.readers, from) : plural(new Set(rows.map((r) => r.user)).size, "user")} · ${plural(new Set(rows.map((r) => r.role)).size, "role")}`} />
        <Tile label="Writes" value={fmt(n("WRITE"))} cap={[...new Set(rows.filter((r) => r.action === "WRITE").map((r) => r.type))].join(", ") || "none"} />
        <Tile label="DDL" value={fmt(n("DDL"))} cap="CREATE, ALTER, DROP and the like" tone={n("DDL") ? "warn" : null} />
        <Tile label="Clients" value={new Set(rows.map((r) => r.client)).size} cap={[...new Set(rows.map((r) => r.client))].join(", ")} />
      </> : <>
        <Tile label="Objects touched" value={d.by!.object.length} cap={`${plural(d.by!.user.length, "user")} · ${plural(d.by!.role.length, "role")}`} />
        <Tile label="Busiest object" value={<span className="ae-mono ae-log-tvs">{busy?.key.split(".").slice(-2).join(".")}</span>}
          cap={busy ? `${fmt(sum(busy))} queries · ${plural(new Set(rows.filter((r) => r.object === busy.key).map((r) => r.user)).size, "user")}` : ""} />
        <Tile label="Sensitive objects" value={d.by!.object.filter((b) => d.objects?.[b.key]?.sensitive).length} cap="read or changed in the window" />
      </>}
      <Tile label="People off-hours" value={offU.size} tone={offU.size ? "warn" : null}
        cap={`on ${plural(new Set(rows.filter((r) => offOf(r, work)).map((r) => r.object)).size, "object")} · weekends or outside ${biz(work)}`}>
        <TileList items={[...offBy].map(([key, n]) => ({ key, n })).sort((a, b) => b.n - a.n)} onItem={(u) => open("user", u)} more="#ae-log-off" />
      </Tile>
      <Warn d={d} />
    </div>
  );
}

function Warn({ d }: { d: ActivityPage }) {
  const n = d.findings!.length;
  return (
    <div className={`ae-log-tile ae-log-warn${n ? "" : " ok"}`}>
      <span className="ae-log-tl">{n ? plural(n, "warning") : "No warnings"}</span>
      <span className="ae-muted">{n ? d.findings!.map((f) => `#${f.num} ${f.title}`).join(" · ") : "No activity rule fires here."}</span>
      {n > 0 && <a className="ae-link" href="#ae-log-checks">See checks →</a>}
    </div>
  );
}

/** A Streamlit app: who opened it, who could and never did, who saw its owner's sensitive data they can't read. */
function AppViewers({ d }: { d: ActivityPage }) {
  const c = useApp();
  const a = d.app!;
  const can = Object.keys(a.can), opened = Object.keys(a.opened), saw = Object.keys(a.saw);
  const someLikely = (us: string[]) => (us.some((u) => a.opened[u]?.likely) ? " · some likely" : "");
  const people = [...new Set([...can, ...opened])].sort((x, y) => (a.opened[y]?.queries ?? 0) - (a.opened[x]?.queries ?? 0));
  return (
    <>
      <div className="ae-log-tiles">
        <Tile label="Opened it" value={opened.length} cap={`of ${can.length === 1 ? "1 person" : `${can.length} people`} who can · ${d.days} days${someLikely(opened)}`} />
        <Tile label="Can open, never did" value={a.never.length} cap={a.never.length ? "access nobody uses: worth trimming" : "everyone with access used it"} tone={a.never.length ? "warn" : null} />
        <Tile label="Saw data they can't read" value={saw.length} cap={`sensitive data its owner reads, through the app${someLikely(saw)}`} tone={saw.length ? "bad" : null} />
        <Tile label="Opened without access now" value={opened.filter((u) => !a.can[u]).length} cap={`used it, but hold no USAGE${someLikely(opened.filter((u) => !a.can[u]))}`} tone={opened.some((u) => !a.can[u]) ? "warn" : null} />
        <Warn d={d} />
      </div>
      {Object.keys(a.runtime).length > 0 && <Sec help="runtime" title="Run by the app itself" sub="Snowflake runs a container-runtime app as its own user, so its queries name no viewer. Next to each: the role it ran as and who opened the app in the same hour (UTC).">
        <table className="ae-log-table">
          <thead><tr><th>App runtime user</th><th>Role</th><th className="num">Queries</th><th>Last</th><th>Opened the app in the same hour</th></tr></thead>
          <tbody>{Object.entries(a.runtime).sort((x, y) => y[1].queries - x[1].queries).map(([u, o]) => (
            <tr key={u}>
              <td className="ae-mono ae-wrap">{u}</td>
              <td>{o.roles.map((r) => <button key={r} type="button" className="ae-link ae-mono ae-wrap" onClick={() => c.nav("role", { name: r })}>{r}</button>)}</td>
              <td className="num">{fmt(o.queries)}</td>
              <td className="ae-muted">{o.last.slice(0, 16)}</td>
              <td>{o.people.length ? <NameList items={o.people} max={5} onOpen={(p) => c.nav("access", { user: p })} /> : <span className="ae-muted">no opening in those hours</span>}</td>
            </tr>
          ))}</tbody>
        </table>
      </Sec>}
      <Sec help="app_open" title="Who can open it, and who did" sub="Everyone holding USAGE on the app (through which role) next to who ran it in the window. The app runs with its owner's rights.">
        <table className="ae-log-table">
          <thead><tr><th>User</th><th>Can open through</th><th className="num">Queries</th><th>Last opened</th><th>Saw sensitive data they can't read</th></tr></thead>
          <tbody>{people.map((u) => (
            <tr key={u} className={a.saw[u] ? "bad" : !a.opened[u] ? "muted" : ""}>
              <td><button type="button" className="ae-link ae-mono" onClick={() => c.nav("access", { user: u })}>{u}</button></td>
              <td className="ae-mono">{a.can[u] ?? <span className="ae-bad">no USAGE now</span>}</td>
              <td className="num">{a.opened[u] ? `${a.opened[u].likely ? "likely " : ""}${fmt(a.opened[u].queries)}` : <span className="ae-muted">never</span>}</td>
              <td className="ae-muted">{a.opened[u]?.last.slice(0, 16) ?? "—"}</td>
              <td>{a.saw[u] ? <b className="ae-bad">{a.opened[u]?.likely && "likely "}{a.saw[u].join(", ")}</b> : <span className="ae-muted">—</span>}</td>
            </tr>
          ))}</tbody>
        </table>
      </Sec>
    </>
  );
}

/** A warehouse: who ran queries on it (QUERY_HISTORY), and who can use it but did not. */
function Warehouse({ d }: { d: ActivityPage }) {
  const c = useApp();
  if (!d.available) return <Card><EmptyState title="– No query history" art="wait">{d.reason}</EmptyState></Card>;
  const w = d.warehouse!;
  const top = Math.max(1, ...w.used.map((r) => r.queries));
  return (
    <div className="ae-log">
      <p className="ae-log-lead"><span className="ae-mono">{d.name}</span> ran queries for {plural(w.used.length, "user")}. {w.unused.length === 1 ? "1 other person" : `${w.unused.length} other people`} can use it but did not.</p>
      <p className="ae-muted ae-log-src">Source QUERY_HISTORY as the snapshot read it ({d.source}): queries per user, 30 days · a warehouse has no ACCESS_HISTORY rows</p>
      <div className="ae-log-tiles">
        <Tile label="Users" value={w.used.length} cap={`${fmt(w.used.reduce((n, r) => n + r.queries, 0))} queries`} />
        <Tile label="Can use, didn't" value={w.unused.length} cap="USAGE, OPERATE or ownership, no queries" tone={w.unused.length ? "warn" : null} />
      </div>
      <Sec help="wh_who" title="Who ran queries on it" sub="Most queries first">
        <table className="ae-log-table">
          <thead><tr><th>User</th><th>Queries</th><th>Last used</th></tr></thead>
          <tbody>{w.used.map((r) => (
            <tr key={r.user}><td><button type="button" className="ae-link ae-mono" onClick={() => c.nav("access", { user: r.user })}>{r.user}</button></td>
              <td><span className="ae-log-act" style={{ width: `${Math.max(3, (100 * r.queries) / top)}%` }}><i style={{ flex: 1, background: ACT.WRITE }} /></span> <b>{fmt(r.queries)}</b></td>
              <td className="ae-muted">{r.last}</td></tr>
          ))}</tbody>
        </table>
      </Sec>
      {w.unused.length > 0 && <Sec help="unused" title="Can use it, did not" sub="Access nobody used in the window: candidates to trim (Granted vs used)."><NameList items={w.unused} onOpen={(u) => c.nav("access", { user: u })} /></Sec>}
    </div>
  );
}

/** People who used the objects off-hours, each with the objects they touched; next to it, who touched what. */
function OffHours({ d, work, open }: { d: ActivityPage; work: Work; open: Open }) {
  const [by, setBy] = useState<"user" | "object">("user");
  const [more, setMore] = useState(false);
  const rows = d.rows!.filter((r) => offOf(r, work) > 0);
  const sub = `Queries at weekends or outside ${biz(work)} (business time at the top) · service users and pipelines left in`;
  if (!rows.length) return <Sec help="off" title="Off-hours use by people" sub={sub}><p className="ae-muted">No off-hours use in this window.</p></Sec>;
  const group = (k: "user" | "object") => {
    const m = new Map<string, ActivityRow[]>();
    rows.forEach((r) => m.set(r[k], [...(m.get(r[k]) ?? []), r]));
    return [...m.entries()].map(([key, rs]) => ({ key, rs, off: rs.reduce((n, r) => n + offOf(r, work), 0) })).sort((a, b) => b.off - a.off);
  };
  const gs = group(by), shown = more ? gs : gs.slice(0, 4);
  const max = Math.max(1, ...gs.flatMap((g) => g.rs.map((r) => offOf(r, work))));
  const kind = new Map(d.rows!.map((r) => [r.user, r.kind]));
  return (
    <Sec id="ae-log-off" title="Off-hours use by people" sub={sub} sql="off" right={<Seg label="Group off-hours" value={by} items={[["user", "By user"], ["object", "By object"]]} onPick={setBy} />}>
      <div className="ae-log-people">
          {shown.map((g) => {
            const m = new Map<string, { off: number; types: Set<string>; via: Set<string>; last: string }>();
            g.rs.forEach((r) => { const k = by === "user" ? r.object : r.user; const x = m.get(k) ?? { off: 0, types: new Set(), via: new Set(), last: "" };
              x.off += offOf(r, work); x.types.add(r.type); x.via.add(`${r.role} · ${r.client}`); x.last = r.last > x.last ? r.last : x.last; m.set(k, x); });
            return (
              <div key={g.key} className="ae-log-person">
                <div className="ae-log-ph">
                  <span className="ae-log-av">{initials(by === "object" ? own(g.key ?? "") : (g.key ?? "").split("@")[0])}</span>
                  <div><button type="button" className="ae-link ae-mono" onClick={() => open(by, g.key)}>{g.key}</button>
                    {by === "user" && kind.get(g.key) !== "person" && <span className={`ae-otag ae-log-k-${kind.get(g.key)}`}>{kind.get(g.key)}</span>}
                    {by === "object" && d.objects?.[g.key]?.sensitive && <span className="ae-otag ae-sens-tag">sensitive</span>}
                    <div className="ae-muted">{plural(m.size, by === "user" ? "object" : "user")} · last {short([...m.values()].map((x) => x.last).sort().pop() ?? "")}</div></div>
                  <span className="ae-log-offn"><b>{g.off}</b> off-hours queries</span>
                </div>
                {[...m.entries()].sort((a, b) => b[1].off - a[1].off).map(([k, x]) => (
                  <div key={k} className="ae-log-prow">
                    <span className="ae-mono ae-log-trunc" title={k}>{k}{by === "user" && d.objects?.[k]?.sensitive && <span className="ae-otag ae-sens-tag">sensitive</span>}</span>
                    <span className="ae-log-bar"><i style={{ width: `${(100 * x.off) / max}%` }} /></span>
                    <b className="ae-log-num">{x.off}</b>
                    <span className="ae-log-small"><span className="ae-mono">{[...x.types].join(", ")}</span><br /><span className="ae-muted">{[...x.via].join("; ")}</span></span>
                    <span className="ae-muted">{short(x.last)}</span>
                  </div>
                ))}
              </div>
            );
          })}
          {gs.length > 4 && <button type="button" className="ae-link" onClick={() => setMore(!more)}>{more ? "Show fewer" : `Show ${gs.length - 4} more`}</button>}
      </div>
    </Sec>
  );
}

/** A heat grid: rows down, columns across, each cell a count (darker = more), row and column totals. Columns are
 * named, or days (narrow cells, a date every 5 days, weekends marked). */
const MAX_ROWS = 12, MAX_COLS = 8;

export function Heat({ corner, colName, rows: allRows, cols: allCols, value: cell, off: offCell, color, rowHead, colHead, days }: {
  corner: string; colName?: string; rows: string[]; cols: string[]; value: (r: string, c: string) => number; off?: (r: string, c: string) => number; color: string;
  rowHead?: (r: string) => ReactNode; colHead?: (c: string) => ReactNode; days?: boolean;
}) {
  const [all, setAll] = useState(false);
  // the busiest MAX_ROWS rows and MAX_COLS columns (callers sort them), the rest summed as Other: a wide account has
  // hundreds of roles and clients, and a cell nobody can find says nothing
  const fold = (xs: string[], max: number) => (all || xs.length <= max ? [xs, []] : [xs.slice(0, max), xs.slice(max)]);
  const [rs, rx] = fold(allRows, MAX_ROWS), [cs, cx] = days ? [allCols, []] : fold(allCols, MAX_COLS);
  const ro = `Other (${rx.length})`, co = `Other (${cx.length})`;
  const rows = rx.length ? [...rs, ro] : rs, cols = cx.length ? [...cs, co] : cs;
  const fill = (f: (r: string, c: string) => number) => { const at = (r: string, c: string): number => r === ro ? rx.reduce((n, x) => n + at(x, c), 0)
    : c === co ? cx.reduce((n, x) => n + at(r, x), 0) : f(r, c); return at; };
  const value = fill(cell), off = offCell && fill(offCell);
  const top = Math.max(1, ...rows.flatMap((r) => cols.map((c) => value(r, c))));
  const rt = (r: string) => cols.reduce((n, c) => n + value(r, c), 0), ct = (c: string) => rows.reduce((n, r) => n + value(r, c), 0);
  const total = rows.reduce((n, r) => n + rt(r), 0);
  const weekend = (c: string) => days && [0, 6].includes(new Date(c + "T00:00:00Z").getUTCDay());
  if (!days && !offCell && (allRows.length === 1 || allCols.length === 1)) { // one row or one column: bars say it better
    const one = allRows.length === 1, line = one ? allCols : allRows;
    const n = (x: string) => (one ? cell(allRows[0], x) : cell(x, allCols[0]));
    const max = Math.sqrt(Math.max(1, ...line.map(n)));
    return (
      <div>
        <p>{fmt(total)} queries, all {one ? `${corner.toLowerCase()} ` : `${(colName ?? "").toLowerCase()} `}
          <b className="ae-mono">{one ? allRows[0] : allCols[0]}</b>{line.length === 1 && <> · <b className="ae-mono">{line[0]}</b></>}.</p>
        {line.length > 1 && <div className="ae-hbars">{line.map((x) => (
          <div key={x} className="ae-hbar"><span className="ae-area-name ae-mono" title={x}>{x}</span>
            <span className="ae-area-track" style={{ width: `${(100 * Math.sqrt(n(x))) / max}%`, background: color }} />
            <b className="ae-area-n">{fmt(n(x))}</b></div>))}</div>}
      </div>
    );
  }
  return (
    <div className="ae-scroll">
      <table className={`ae-log-heat${days ? " ae-log-heat-days" : ""}`}>
        <thead><tr><th>{corner}</th>
          {cols.map((c, i) => <th key={c} title={c} className={weekend(c) ? "wk" : ""}>{days ? (i % 5 === 0 || i === cols.length - 1 ? short(c) : "") : colHead && c !== co ? colHead(c) : c}</th>)}
          <th className="tot">All</th></tr></thead>
        <tbody>
          {rows.map((r) => <tr key={r} className={r === ro ? "other" : undefined}><th className="ae-mono">{rowHead && r !== ro ? rowHead(r) : r}</th>
            {cols.map((c) => { const v = value(r, c);
              return <td key={c} title={`${r} · ${days ? c : c}: ${fmt(v)}`} className={weekend(c) ? "wk" : ""}
                style={{ background: v ? `color-mix(in srgb, ${color} ${off ? 8 + (34 * v) / top : 12 + (78 * v) / top}%, var(--ae-panel))` : undefined, color: !off && v / top > 0.55 ? "#fff" : undefined }}>
                {days ? "" : v ? fmt(v) : "·"}{off && off(r, c) > 0 && <em className="ae-log-offn2" title="outside business hours">{fmt(off(r, c))}</em>}</td>; })}
            <td className="tot"><b>{fmt(rt(r))}</b></td></tr>)}
          {rows.length > 1 && <tr className="sum"><th>All</th>{cols.map((c) => <td key={c}>{days ? "" : <b>{fmt(ct(c))}</b>}</td>)}<td className="tot"><b>{fmt(total)}</b></td></tr>}
        </tbody>
      </table>
      <p className="ae-muted ae-log-legend">{(rx.length > 0 || cx.length > 0 || all) && (
        <button type="button" className="ae-link" onClick={() => setAll(!all)}>{all ? "Fold the quiet ones into Other" : `Show all ${allRows.length} rows${cx.length ? ` and ${allCols.length} columns` : ""}`}</button>)}
        {days ? <>Fewer <i className="ae-log-ramp" style={{ background: `linear-gradient(90deg, color-mix(in srgb, ${color} 12%, var(--ae-panel)), ${color})` }} /> More</>
          : <><i className="ae-log-sw" style={{ background: `color-mix(in srgb, ${color} 42%, var(--ae-panel))` }} /> queries, darker = more{offCell && <b className="ae-bad"> red = of these, outside business hours</b>}</>}</p>
    </div>
  );
}

/** Last 30 days of the window as dates, oldest first, and the index of each in a row's daily counts. */
function lastDays(d: ActivityPage, n = 30) {
  const all = d.days ?? 60, from = Math.max(0, all - n);
  return Array.from({ length: all - from }, (_, i) => ({ i: from + i, day: new Date(Date.parse(d.first!) + (from + i) * 864e5).toISOString().slice(0, 10) }));
}

/** Who touched what: one dimension down, another across (objects, roles, clients, statements, or the days one by
 * one), over the last 30 days (default) or the whole window; all queries or off-hours only. */
function Touched({ d, work, open }: { d: ActivityPage; work: Work; open: Open }) {
  type K = "user" | "role" | "client" | "object" | "type";
  const NAME: Record<K | "day", string> = { user: "Users", role: "Roles", client: "Clients", object: "Objects", type: "Statements", day: "Days" };
  const [rk, setRk] = useState<K>("user");
  const [ck, setCk] = useState<K | "day">("object");
  const [period, setPeriod] = useState<"30" | "all">("30");
  const [only, setOnly] = useState<"all" | "off">("all");
  const [objs, setObjs] = useState<"all" | "sens">("all");
  const all = d.days ?? 60, from = period === "30" ? Math.max(0, all - 30) : 0;
  const days = Array.from({ length: all - from }, (_, i) => ({ i: from + i, day: new Date(Date.parse(d.first!) + (from + i) * 864e5).toISOString().slice(0, 10) }));
  const at = new Map(days.map((x) => [x.day, x.i]));
  // off-hours are kept per row, not per day: a row's off-hours share spreads over its days
  const share = (r: ActivityRow) => (only === "off" ? offOf(r, work) / Math.max(1, r.queries) : 1);
  const inPeriod = (r: ActivityRow) => days.reduce((n, x) => n + r.daily[x.i], 0) * share(r);
  const rows = d.rows!.filter((r) => inPeriod(r) > 0 && (objs === "all" || d.objects?.[r.object]?.sensitive));
  const tot = (k: K, v: string) => rows.filter((r) => r[k] === v).reduce((s, r) => s + inPeriod(r), 0);
  const across = ck === rk ? (rk === "object" ? "user" : "object") : ck;  // never the same dimension both ways
  const people = [...new Set(rows.map((r) => r[rk]))].sort((a, b) => tot(rk, b) - tot(rk, a)).slice(0, 12);
  const cols = across === "day" ? days.map((x) => x.day)
    : [...new Set(rows.map((r) => r[across]))].sort((a, b) => tot(across, b) - tot(across, a)).slice(0, 10);
  const value = (p: string, c: string) => Math.round(across === "day"
    ? rows.filter((r) => r[rk] === p).reduce((s, r) => s + r.daily[at.get(c)!] * share(r), 0)
    : rows.filter((r) => r[rk] === p && r[across] === c).reduce((s, r) => s + inPeriod(r), 0));
  const link = (k: K, v: string) => k === "client" || k === "type" ? <span className="ae-mono">{v}</span>
    : <><button type="button" className="ae-link ae-mono" title={v} onClick={() => open(k, v)}>{k === "object" ? v.split(".").slice(-2).join(".") : v}</button>
      {k === "object" && d.objects?.[v]?.sensitive && <span className="ae-otag ae-sens-tag">sensitive</span>}</>;
  const keys = (["user", "role", "client", "object", "type"] as K[]);
  return (
    <Sec title="Who touched what" sql="touched" sub={`${NAME[rk]} down, ${NAME[across].toLowerCase()} across · ${period === "30" ? "last 30 days" : `all ${all} days`} · ${only === "off" ? `off-hours queries (weekends or outside ${biz(work)})` : "all queries"} · darker = more`}
      right={<div className="ae-row"><span className="ae-muted">Rows</span><Seg label="Rows" value={rk} items={keys.filter((k) => k !== "type").map((k) => [k, NAME[k]])} onPick={setRk} />
        <span className="ae-muted">Across</span><Seg label="Across" value={across} items={[...keys.filter((k) => k !== rk).map((k) => [k, NAME[k]] as [K | "day", string]), ["day", "Days"]]} onPick={setCk} />
        <Seg label="Objects" value={objs} items={[["sens", "Sensitive objects"], ["all", "All objects"]]} onPick={setObjs} />
        <Seg label="Period" value={period} items={[["30", "Last 30 days"], ["all", "Overall"]]} onPick={setPeriod} />
        <Seg label="Count" value={only} items={[["all", "All queries"], ["off", "Off-hours"]]} onPick={setOnly} /></div>}>
      {!rows.length ? <p className="ae-muted">No {only === "off" ? "off-hours " : ""}queries{objs === "sens" ? " on sensitive objects" : ""} in this period.</p> : (
        <Heat corner={NAME[rk].replace(/s$/, "")} rows={people} cols={cols} value={value} days={across === "day"}
          color={only === "off" ? "var(--ae-warn_ink)" : "var(--ae-accent)"} rowHead={(p) => link(rk, p)} colHead={(c) => link(across as K, c)} />
      )}
    </Sec>
  );
}

/** Queries by UTC hour of day per user (or object): one column per hour, business hours shaded, each bar weekday
 * (on or off hours) and weekend (off) queries stacked; then the on / off split and off per 1 on. */
function Hours({ d, work }: { d: ActivityPage; work: Work }) {
  const [by, setBy] = useState<"user" | "object">("user");
  const m = new Map<string, { hours: number[]; we: number[]; n: number; sens: Set<string> }>();
  d.rows!.forEach((r) => { const k = r[by]; const x = m.get(k) ?? { hours: Array(24).fill(0), we: Array(24).fill(0), n: 0, sens: new Set<string>() };
    r.hours.forEach((v, h) => { x.hours[h] += v; }); r.weekend_hours.forEach((v, h) => { x.we[h] += v; }); x.n += r.queries;
    if (d.objects?.[r.object]?.sensitive) x.sens.add(by === "user" ? r.object : r.user); m.set(k, x); });
  const list = [...m.entries()].map(([k, x]) => ({ k, x, off: offOf({ hours: x.hours, weekend: x.we.reduce((a, v) => a + v, 0) }, work) }))
    .sort((a, b) => b.off / Math.max(1, b.x.n) - a.off / Math.max(1, a.x.n)).slice(0, 10);
  const top = Math.max(1, ...list.flatMap(({ x }) => x.hours.map((v, h) => v + x.we[h])));
  const inside = (h: number) => h >= work.start && h < work.end;
  const utc = (l: number) => l;  // rows are already in business time (localize)
  return (
    <Sec title="Hours of use" sql="hours" sub={`Every query, scheduled runs included (the off-hours figure counts people by hand), by hour of day, ${tzl(work)} (stored in UTC; slide to your business time: ${hh(work.start)}–${hh(work.end)} local, Monday to Friday) · business hours ${hh(work.start)}–${hh(work.end)} shaded · weekends count as off hours · most off-hours first · business time at the top`}
      right={<div className="ae-row">
        <Seg label="Hours of use by" value={by} items={[["user", "Users"], ["object", "Objects"]]} onPick={setBy} />
      </div>}>
      <div className="ae-log-hours">
        <div className="ae-log-hh"><span>{by === "user" ? "User" : "Object"}</span>
          <span className="ae-log-hx">{[0, 6, 12, 18, 23].map((h) => <i key={h} style={{ left: `${(h / 24) * 100}%` }}>{String(h).padStart(2, "0")}</i>)}</span>
          <span>On vs off hours</span><span className="num">Off : on</span></div>
        {list.map(({ k, x, off }) => {
          const on = x.n - off, pc = (v: number) => Math.round((100 * v) / Math.max(1, x.n)), ratio = off / Math.max(1, on);
          return (
            <div key={k} className="ae-log-hrow">
              <span className="ae-log-trunc"><b className="ae-mono" title={k}>{k}</b><br /><span className="ae-muted">{plural(x.sens.size, by === "user" ? "sensitive object" : "user of sensitive data")}</span></span>
              <span className="ae-log-hbars">
                {x.hours.map((_, h) => {
                  const v = x.hours[utc(h)], offv = (inside(h) ? 0 : v) + x.we[utc(h)], onv = inside(h) ? v : 0;
                  return (
                    <span key={h} className={inside(h) ? "biz" : ""} title={`${hh(h)} ${tzl(work)} · ${onv} on hours · ${offv} off hours`}>
                      {offv > 0 && <em style={{ height: `${Math.max(4, (100 * offv) / top)}%` }} />}
                      {onv > 0 && <i style={{ height: `${Math.max(4, (100 * onv) / top)}%` }} />}
                    </span>
                  );
                })}
              </span>
              <span className="ae-log-onoff"><span><i style={{ width: `${pc(on)}%` }} /><em style={{ width: `${pc(off)}%` }} /></span>
                <small><span>{pc(on)}% on · {fmt(on)}</span><span className="ae-warn-ink">{pc(off)}% off · {fmt(off)}</span></small></span>
              <span className="ae-log-ratio"><b className={ratio >= 0.5 ? "ae-warn-ink" : ""}>{ratio.toFixed(2)}</b><small className="ae-muted">off per 1 on</small></span>
            </div>
          );
        })}
      </div>
      <p className="ae-muted ae-log-legend"><span><i className="ae-log-on" />On hours</span><span><i className="ae-log-off" />Off hours</span><span><i className="ae-log-wk" />Business hours</span><span>top {list.length} of {m.size}</span></p>
    </Sec>
  );
}

/** Objects busiest first (person, role, app, database, schema), then the picked one in detail. */
function Detail({ d, work, open }: { d: ActivityPage; work: Work; open: Open }) {
  const list = d.by!.object;
  const [sel, setSel] = useState(list[0]?.key ?? "");
  const [q, setQ] = useState("");
  const [only, setOnly] = useState<"all" | "sens">("all");
  const one = d.what === "object";
  const obj = one ? d.name : sel;
  const rows = one ? d.rows! : d.rows!.filter((r) => r.object === obj);
  const users = (o: string) => new Set(d.rows!.filter((r) => r.object === o).map((r) => r.user)).size;
  const shown = list.filter((b) => (!q || b.key.toLowerCase().includes(q.toLowerCase())) && (only === "all" || d.objects?.[b.key]?.sensitive));
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [q, only, list]);
  const size = 50;
  const at = Math.min(page, Math.max(0, Math.ceil(shown.length / size) - 1));
  const top = Math.max(1, ...list.map(sum));
  return (
    <>
      {!one && (
        <Sec title={d.what === "app" ? "Tables it read for its viewers" : "Objects, busiest first"} sql="objects" sub={`All queries in the window · ${plural(list.length, "object")} · click one for its detail below`}
          right={<div className="ae-row"><input className="ae-input" placeholder="Filter tables, views and stages" value={q} onChange={(e) => setQ(e.target.value)} />
            <Seg label="Objects shown" value={only} items={[["all", "All"], ["sens", "Sensitive"]]} onPick={setOnly} /></div>}>
          <table className="ae-log-table">
            <thead><tr><th>Object</th><th>Kind</th><th>Activity</th><th className="num">Reads</th><th className="num">Writes</th><th className="num">DDL</th><th className="num">Users</th><th>Last</th></tr></thead>
            <tbody>{shown.slice(at * size, at * size + size).map((b) => (
              <tr key={b.key} className={`ae-log-click${b.key === sel ? " on" : ""}`} onClick={() => setSel(b.key)}>
                <td><span className="ae-mono ae-wrap">{b.key}</span>{d.objects?.[b.key]?.sensitive && <span className="ae-otag ae-sens-tag">sensitive</span>}{b.key === sel && <span className="ae-otag">details below</span>}</td>
                <td className="ae-muted">{d.objects?.[b.key]?.kind}</td>
                <td><Act n={{ WRITE: b.write, READ: b.read, DDL: b.ddl }} w={(100 * sum(b)) / top} /></td>
                <td className="num">{fmt(b.read)}</td><td className="num">{fmt(b.write)}</td><td className="num">{fmt(b.ddl)}</td><td className="num">{users(b.key)}</td><td className="ae-muted">{short(b.last)}</td>
              </tr>
            ))}</tbody>
          </table>
          {shown.length > size && <Pager at={at} size={size} total={shown.length} onPage={setPage} />}
          <Legend />
        </Sec>
      )}
      {obj && rows.length > 0 && (
        <>
          {!one && <div className="ae-log-objhead"><span className="ae-muted">OBJECT DETAIL</span><button type="button" className="ae-link ae-mono" onClick={() => open("object", obj)}>{obj}</button>
            {d.objects?.[obj]?.sensitive && <span className="ae-otag ae-sens-tag">sensitive</span>}<span className="ae-otag">{d.objects?.[obj]?.kind}</span></div>}
          {!one && <ObjTiles rows={rows} />}
          <div className="ae-log-two">
            <ByClient rows={rows} />
            <Kinds rows={rows} />
          </div>
          <Matrix d={d} rows={rows} />
          <ByType d={d} rows={rows} work={work} />
        </>
      )}
    </>
  );
}

function Act({ n, w }: { n: Record<"WRITE" | "READ" | "DDL", number>; w: number }) {
  return <span className="ae-log-act" style={{ width: `${Math.max(3, w)}%` }}>{ACTS.map((a) => n[a] ? <i key={a} style={{ flex: n[a], background: ACT[a] }} /> : null)}</span>;
}

function Legend() {
  return <p className="ae-muted ae-log-legend">{ACTS.map((a) => <span key={a}><i style={{ background: ACT[a] }} />{ACT_LABEL[a]}</span>)}</p>;
}

function ObjTiles({ rows }: { rows: ActivityRow[] }) {
  const n = (a: string) => rows.filter((r) => r.action === a).reduce((s, r) => s + r.queries, 0);
  return (
    <div className="ae-log-tiles">
      <Tile label="Reads" value={fmt(n("READ"))} cap={`${plural(new Set(rows.map((r) => r.user)).size, "user")} · ${plural(new Set(rows.map((r) => r.role)).size, "role")}`} />
      <Tile label="Writes" value={fmt(n("WRITE"))} cap={[...new Set(rows.filter((r) => r.action === "WRITE").map((r) => r.type))].join(", ") || "none"} />
      <Tile label="DDL" value={fmt(n("DDL"))} cap="CREATE, ALTER, DROP and the like" />
      <Tile label="Clients" value={new Set(rows.map((r) => r.client)).size} cap={[...new Set(rows.map((r) => r.client))].join(", ")} />
    </div>
  );
}

/** Queries per client (or role, user, action): writes, reads and DDL summed, most first; under each name its objects
 * and roles (or users). */
function ByClient({ rows }: { rows: ActivityRow[] }) {
  const [k, setK] = useState<"client" | "role" | "user" | "action">("client");
  const m = new Map<string, { n: Record<"WRITE" | "READ" | "DDL", number>; objs: Set<string>; via: Set<string> }>();
  rows.forEach((r) => { const x = m.get(r[k]) ?? { n: { WRITE: 0, READ: 0, DDL: 0 }, objs: new Set<string>(), via: new Set<string>() };
    x.n[r.action] += r.queries; x.objs.add(r.object); x.via.add(k === "role" ? r.user : `${r.role}`); if (k === "user" || k === "action") x.via.add(r.client); m.set(r[k], x); });
  const all = [...m.entries()].map(([key, x]) => ({ key, x, t: x.n.WRITE + x.n.READ + x.n.DDL })).sort((a, b) => b.t - a.t);
  const list = all.slice(0, 8), top = Math.max(1, ...all.map((l) => l.t));
  const label = (key: string) => k === "action" ? { WRITE: "DML · writes", READ: "Reads", DDL: "DDL" }[key as "WRITE"] : key;
  return (
    <Sec title={`Queries by ${k === "action" ? "DML / DDL / read" : k}`} sql="client" sub="Writes, reads and DDL summed per row · sorted by volume"
      right={<Seg label="Queries by" value={k} items={[["client", "Client"], ["role", "Role"], ["user", "User"], ["action", "DML / DDL / Read"]]} onPick={setK} />}>
      {list.map((l) => (
        <div key={l.key} className="ae-log-crow">
          <div className="ae-log-trunc"><b className="ae-mono">{label(l.key)}</b><div className="ae-muted ae-log-trunc">{plural(l.x.objs.size, "object")} · {[...l.x.via].join(", ")}</div></div>
          <span><Act n={l.x.n} w={(100 * l.t) / top} /></span>
          <b className="ae-log-num">{fmt(l.t)}</b>
        </div>
      ))}
      {all.length > list.length && <p className="ae-muted">Top {list.length} of {all.length}</p>}
      <Legend />
    </Sec>
  );
}

/** Statement kinds: queries per statement type, and on how many objects and user · role · client rows it ran. */
function Kinds({ rows }: { rows: ActivityRow[] }) {
  const m = new Map<string, { n: number; objs: Set<string>; combos: Set<string>; action: keyof typeof ACT }>();
  rows.forEach((r) => { const x = m.get(r.type) ?? { n: 0, objs: new Set(), combos: new Set(), action: r.action };
    x.n += r.queries; x.objs.add(r.object); x.combos.add(`${r.user}|${r.role}|${r.client}`); m.set(r.type, x); });
  const all = [...m.entries()].sort((a, b) => b[1].n - a[1].n), list = all.slice(0, 12);
  const top = Math.max(1, ...all.map(([, x]) => x.n));
  return (
    <Sec title="Statement kinds" sub="Queries per statement type" sql="kinds">
      {list.map(([t, x]) => (
        <div key={t} className="ae-log-krow">
          <span className="ae-mono ae-log-trunc"><i style={{ background: ACT[x.action] }} />{t}</span>
          <span className="ae-log-bar"><i style={{ width: `${(100 * x.n) / top}%`, background: ACT[x.action] }} /></span>
          <b className="ae-log-num">{fmt(x.n)}</b>
          <span className="ae-muted ae-log-num">{x.objs.size} obj · {plural(x.combos.size, "combo")}</span>
        </div>
      ))}
      {all.length > list.length && <p className="ae-muted">Top {list.length} of {all.length} statement types</p>}
      <Legend />
    </Sec>
  );
}

/** Queries in each cell of two dimensions (role x client by default; columns can be DML / Read / DDL, the statement,
 * or the last 30 days), with row and column totals. */
function Matrix({ d, rows }: { d: ActivityPage; rows: ActivityRow[] }) {
  const [rk, setRk] = useState<"role" | "client" | "user">("role");
  const [ck, setCk] = useState<"client" | "action" | "type" | "day">("client");
  const days = lastDays(d), at = new Map(days.map((x) => [x.day, x.i]));
  const rt = (a: string) => rows.filter((r) => r[rk] === a).reduce((n, r) => n + r.queries, 0);
  const rs = [...new Set(rows.map((r) => r[rk]))].sort((a, b) => rt(b) - rt(a));
  const ct = (b: string) => rows.filter((r) => r[ck as "client" | "action" | "type"] === b).reduce((n, r) => n + r.queries, 0);
  const cs = ck === "day" ? days.map((x) => x.day) : ck === "action" ? ACTS.filter((a) => ct(a)) : [...new Set(rows.map((r) => r[ck]))].sort((a, b) => ct(b) - ct(a));
  const value = (a: string, b: string) => ck === "day"
    ? rows.filter((r) => r[rk] === a).reduce((n, r) => n + r.daily[at.get(b)!], 0)
    : rows.filter((r) => r[rk] === a && r[ck] === b).reduce((n, r) => n + r.queries, 0);
  const name = { client: "client", action: "statement type", type: "statement", day: "day (last 30)" }[ck];
  return (
    <Sec title={`${LABEL[rk]} × ${name}`} sql="matrix" sub="Queries in each cell · row and column totals"
      right={<div className="ae-row"><span className="ae-muted">Rows</span><Seg label="Rows" value={rk} items={[["role", "Role"], ["client", "Client"], ["user", "User"]]} onPick={setRk} />
        <span className="ae-muted">Columns</span><Seg label="Columns" value={ck} items={[["client", "Client"], ["action", "Statement type"], ["type", "Statement"], ["day", "Last 30 days"]]} onPick={setCk} /></div>}>
      <Heat corner={LABEL[rk]} colName={name} rows={rs} cols={cs} value={value} color="var(--ae-e_write)" days={ck === "day"}
        colHead={(b) => ck === "action" ? <span className="ae-log-colh"><i style={{ background: ACT[b as keyof typeof ACT] }} />{{ WRITE: "DML", READ: "Read", DDL: "DDL" }[b as "WRITE"]}</span> : <span className="ae-mono">{b}</span>} />
    </Sec>
  );
}

type Dim = ActivityKey | "action" | "okind";
const DIM: Record<Dim, string> = { ...LABEL, action: "R / W / DDL", okind: "Object kind" };
const ACT_NAME = { WRITE: "DML · writes", READ: "Reads", DDL: "DDL" } as Record<string, string>;
type Row = ActivityRow & { okind?: string };

/** Activity rows summed per combination of dims ("F_ENGINEER · Snowsight · INSERT"), most queries first; day: only
 * that day's queries. A row's okind is its object's kind (table, view, stage, ...). */
export function combine(rows: Row[], dims: Dim[], day: number | null = null): ActivityBy[] {
  const out = new Map<string, ActivityBy>();
  for (const r of rows) {
    const q = day == null ? r.queries : r.daily[day];
    if (!q) continue;
    const key = dims.map((k) => k === "okind" ? r.okind ?? "–" : k === "action" ? ACT_NAME[r.action] : r[k]).join(" · ");
    const b = out.get(key) ?? { key, read: 0, write: 0, ddl: 0, last: "", daily: r.daily.map(() => 0) };
    b[r.action.toLowerCase() as "read" | "write" | "ddl"] += q;
    b.last = r.last > b.last ? r.last : b.last;
    r.daily.forEach((v, i) => { b.daily[i] += v; });
    out.set(key, b);
  }
  return [...out.values()].sort((x, y) => sum(y) - sum(x));
}

/** The busiest (or pinned) day spelled out: date, average, active days, its total and split. */
function DayPanel({ d, rows, pin, work }: { d: ActivityPage; rows: ActivityRow[]; pin: number | null; work: Work }) {
  const days = d.days ?? 60, total = rows.reduce((n, r) => n + r.queries, 0), avg = total / days;
  const daily = rows.reduce((t, r) => t.map((v, i) => v + r.daily[i]), Array(days).fill(0) as number[]);
  const day = pin ?? daily.indexOf(Math.max(...daily));
  const date = new Date(Date.parse(d.first!) + day * 864e5).toISOString().slice(0, 10);
  const on = (a: string) => rows.filter((r) => r.action === a).reduce((s, r) => s + r.daily[day], 0);
  return (
    <div className="ae-log-day">
      <div><span className="ae-log-tl">{pin == null ? "Busiest day" : "Selected day"}</span><b>{short(date)}</b><span className="ae-muted">{new Date(date + "T00:00:00Z").toLocaleDateString("en-GB", { weekday: "long", timeZone: "UTC" })}</span></div>
      <div><span className="ae-log-tl">Average a day</span><b>~{fmt(Math.round(avg))}</b></div>
      <div><span className="ae-log-tl">Active days</span><b>{daily.filter(Boolean).length} of {days}</b></div>
      <div><span className="ae-log-tl">That day</span><b>{fmt(daily[day])}</b><span className="ae-muted">{avg ? `${daily[day] >= avg ? "+" : ""}${Math.round((100 * (daily[day] - avg)) / avg)}% vs average` : ""}</span></div>
      <div><span className="ae-log-tl">DML</span><b>{fmt(on("WRITE"))}</b></div>
      <div><span className="ae-log-tl">Reads</span><b>{fmt(on("READ"))}</b></div>
      <div><span className="ae-log-tl">DDL</span><b>{fmt(on("DDL"))}</b></div>
      <div><span className="ae-log-tl">Off-hours</span><b>{fmt(rows.reduce((s, r) => s + offOf(r, work), 0))}</b><span className="ae-muted">in the window</span></div>
    </div>
  );
}

/** Queries by statement type: the DML / reads / DDL split, then per day by DML / reads / DDL with the busiest or the
 * picked day spelled out; then queries per day by user, role, client, statement, R / W / DDL or object kind. */
function ByType({ d, rows, work, brief = false }: { d: ActivityPage; rows: ActivityRow[]; work: Work; brief?: boolean }) {
  const [pin, setPin] = useState<number | null>(null);
  const days = d.days ?? 60;
  const total = rows.reduce((n, r) => n + r.queries, 0);
  const n = (a: string) => rows.filter((r) => r.action === a).reduce((s, r) => s + r.queries, 0);
  const types = (a: string) => [...new Set(rows.filter((r) => r.action === a).map((r) => r.type))].join(" · ") || "none";
  const daily = rows.reduce((t, r) => t.map((v, i) => v + r.daily[i]), Array(days).fill(0) as number[]);
  const lane = (label: string, color: string, f: (r: ActivityRow) => boolean) => ({ label, color, days: daily.map((_, i) => rows.some((r) => f(r) && r.daily[i] > 0)) });
  const lanes = [lane("A person changed a table's definition (DDL)", "var(--ae-bad_ink)", (r) => r.action === "DDL" && r.kind === "person"),
    lane("A person wrote data", "var(--ae-warn_ink)", (r) => r.action === "WRITE" && r.kind === "person"),
    lane("A service user from Snowsight, SnowSQL or the CLI", "var(--ae-accent)", (r) => r.kind === "service" && r.interactive)].filter((l) => l.days.some(Boolean));
  const acts = ACTS.filter((a) => n(a));
  const series = acts.map((a) => ({ key: ACT_NAME[a], values: rows.filter((r) => r.action === a).reduce((t, r) => t.map((v, i) => v + r.daily[i]), Array(days).fill(0) as number[]) }));
  return (
    <>
      <Sec title="Queries by statement type" sql="type_day" sub={`Per day · ${short(d.first!)} → ${short(d.last!)} · ${fmt(total)} queries · weekends marked under the bars · click a day to pin it`}>
        {!brief && <div className="ae-log-tiles">
          {([["WRITE", "DML · writes"], ["READ", "Reads"], ["DDL", "DDL"]] as const).map(([a, l]) => (
            <Tile key={a} label={<><i style={{ background: ACT[a] }} className="ae-log-dot" />{l}</>}
              value={<>{fmt(n(a))} <small className="ae-muted">{total ? ((100 * n(a)) / total).toFixed(1) : 0}%</small></>} cap={<span className="ae-mono">{types(a)}</span>} />))}
        </div>}
        {!brief && <span className="ae-log-act ae-log-share">{ACTS.map((a) => n(a) ? <i key={a} style={{ flex: n(a), background: ACT[a] }} /> : null)}</span>}
        <DayStack first={d.first!} label={d.name} series={series} colors={acts.map((a) => ACT[a])} pinned={pin} onPin={setPin} lanes={lanes} />
        <DayPanel d={d} rows={rows} pin={pin} work={work} />
      </Sec>
      {!brief && <ByDay d={d} rows={rows} />}
    </>
  );
}

/** Queries per day by user (role, client, statement, R / W / DDL, object kind, or any combination): the top 4 and
 * Other, as a chart or as a table with a row per day. */
function ByDay({ d, rows }: { d: ActivityPage; rows: ActivityRow[] }) {
  const dims: Dim[] = ["user", "role", "client", "type", "action", "okind"];
  const [ks, setKs] = useState<Dim[]>(["user"]);
  const [table, setTable] = useState(false);
  const [pin, setPin] = useState<number | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const days = d.days ?? 60;
  const all = combine(rows.map((r) => ({ ...r, okind: d.objects?.[r.object]?.kind ?? "–" })), ks);
  const name = ks.map((k) => (k === "action" ? DIM[k] : DIM[k].toLowerCase())).join(" + ");
  const toggle = (k: Dim) => { setFocus(null); setKs(ks.includes(k) ? (ks.length > 1 ? ks.filter((x) => x !== k) : ks) : dims.filter((x) => ks.includes(x) || x === k)); };
  const shown = all.slice(0, 4), rest = all.slice(4);
  const cols = [...shown, ...(rest.length ? [{ key: `Other (${rest.length})`, daily: Array.from({ length: days }, (_, i) => rest.reduce((s, b) => s + b.daily[i], 0)) }] : [])];
  type DayRow = { day: string; total: number } & Record<string, number | string>;
  const dayRows: DayRow[] = Array.from({ length: days }, (_, i) => ({
    day: new Date(Date.parse(d.first!) + i * 864e5).toISOString().slice(0, 10), total: cols.reduce((s, c) => s + c.daily[i], 0),
    ...Object.fromEntries(cols.map((c) => [c.key, c.daily[i]])) })).filter((r) => r.total).reverse();
  return (
    <Sec title={`Queries per day, by ${name}`} sql="by_day" sub={`Every day of the window · the top 4 and Other · pick one or more for combinations${table ? "" : " · click a day to pin it, a name to show only it"}`}
      right={<div className="ae-row"><div className="ae-seg2" role="group" aria-label="Per day by, pick one or more">{dims.map((k) => (
        <button key={k} type="button" aria-pressed={ks.includes(k)} className={ks.includes(k) ? "on" : ""} onClick={() => toggle(k)}>{DIM[k]}</button>))}</div>
        <button type="button" className={`ae-btn${table ? " ae-btn-primary" : ""}`} aria-pressed={table} onClick={() => setTable(!table)}>Table</button></div>}>
      {table ? (
        <DataTable rows={dayRows} csv={`${d.name}_per_day_by_${ks.join("_")}.csv`} sort={{ key: "day", dir: -1 }} filter={false} columns={[
          col<DayRow>("day", "Day", (r) => r.day, { render: (r) => <span className="ae-mono">{r.day}</span> }),
          ...cols.map((c) => col<DayRow>(c.key, c.key, (r) => Number(r[c.key]), { num: true, render: (r) => Number(r[c.key]) ? fmt(Number(r[c.key])) : <span className="ae-muted">·</span> })),
          col<DayRow>("total", "Total", (r) => r.total, { num: true, render: (r) => <b>{fmt(r.total)}</b> }),
        ]} />
      ) : (
        <DayStack first={d.first!} label={d.name} series={all.map((b) => ({ key: b.key, values: b.daily }))} top={4} pinned={pin} onPin={setPin} focus={focus} onFocus={setFocus} />
      )}
    </Sec>
  );
}

/** One row per user, role and client: statements, queries, off-hours and the days active in the window. */
function WhoUsed({ d, work, open }: { d: ActivityPage; work: Work; open: Open }) {
  const [sort, setSort] = useState<"volume" | "days" | "last">("volume");
  const [who, setWho] = useState<"all" | "people">("all");
  const [more, setMore] = useState(false);
  const rows = d.rows!, perObj = d.what !== "object"; // a table's own tab needs no object column
  const list = useMemo(() => {
    const m = new Map<string, { user: string; role: string; client: string; object: string; kind: string; types: Map<string, string>; n: Record<"WRITE" | "READ" | "DDL", number>; ins: number; upd: number; del: number; secs: number; wh: Set<string>; by: Set<string>; off: number; days: Set<number>; first: string; last: string }>();
    rows.forEach((r) => { const k = `${r.user}|${r.role}|${r.client}|${perObj ? r.object : ""}`;
      const x = m.get(k) ?? { user: r.user, role: r.role, client: r.client, object: perObj ? r.object : "", kind: r.kind, types: new Map(), n: { WRITE: 0, READ: 0, DDL: 0 }, ins: 0, upd: 0, del: 0, secs: 0, wh: new Set<string>(), by: new Set<string>(), off: 0, days: new Set<number>(), first: r.first_day, last: "" };
      x.types.set(r.type, r.action); x.n[r.action] += r.queries; x.off += offOf(r, work);
      x.ins += r.rows_inserted ?? 0; x.upd += r.rows_updated ?? 0; x.del += r.rows_deleted ?? 0; x.secs += r.seconds ?? 0;
      (r.warehouses ?? []).forEach((w) => x.wh.add(w)); (r.run_by ?? []).forEach((b) => x.by.add(b));
      r.daily.forEach((v, i) => { if (v) x.days.add(i); }); x.first = r.first_day < x.first ? r.first_day : x.first; x.last = r.last > x.last ? r.last : x.last; m.set(k, x); });
    return [...m.values()];
  }, [rows, work, perObj]);
  const tot = (x: (typeof list)[number]) => x.n.WRITE + x.n.READ + x.n.DDL;
  const changed = list.some((x) => x.ins + x.upd + x.del > 0);
  const shown = list.filter((x) => who === "all" || x.kind === "person")
    .sort((a, b) => sort === "volume" ? tot(b) - tot(a) : sort === "days" ? b.days.size - a.days.size : b.last.localeCompare(a.last));
  return (
    <Sec title={d.what === "app" ? "Who opened it" : d.what === "user" ? "What they did, and when last" : "Who did what, and when last"} sql="who" sub={rows.length < (d.total ?? 0) ? `From the ${rows.length} busiest of ${d.total} rows` : undefined}>
      <Fold label="Sort, people only" on={sort !== "volume" || who !== "all"}><div className="ae-row"><span className="ae-muted">Sort</span><Seg label="Sort" value={sort} items={[["volume", "Volume"], ["days", "Active days"], ["last", "Last seen"]]} onPick={setSort} />
        <Seg label="Who" value={who} items={[["all", "Everyone"], ["people", "People only"]]} onPick={setWho} /></div></Fold>
      <table className="ae-log-table ae-log-who">
        <thead><tr>{d.what !== "user" && <th>User</th>}{perObj && <th>Object</th>}{d.what !== "role" && <th>Role used</th>}<th>Client</th><th className="num">Reads</th><th className="num">Writes</th>{changed && <th className="num">Rows changed</th>}<th className="num">Definition changes</th><th className="num">Outside hours</th><th>Last</th></tr></thead>
        <tbody>{(more ? shown : shown.slice(0, 15)).map((x) => (
          <tr key={`${x.user}|${x.role}|${x.client}|${x.object}`} title={[[...x.types.keys()].join(", "), x.wh.size ? `warehouse ${[...x.wh].join(", ")}` : "", x.secs ? `${fmt(Math.round(x.secs))} s` : ""].filter(Boolean).join(" · ")}>
            {d.what !== "user" && <td><button type="button" className="ae-link ae-mono" onClick={() => open("user", x.user)}>{x.user}</button>{x.kind !== "person" && <span className="ae-muted"> {x.kind}</span>}</td>}
            {perObj && <td><button type="button" className="ae-link ae-mono" title={x.object} onClick={() => open("object", x.object)}>{x.object.split(".").slice(-2).join(".")}</button>{d.objects?.[x.object]?.sensitive && <> <span className="ae-tag ae-tag-warn">sensitive</span></>}</td>}
            {d.what !== "role" && <td><span className="ae-mono">{x.role}</span></td>}
            <td>{x.client}{x.by.size > 0 && <span className="ae-muted"> via {[...x.by].join(", ")}</span>}</td><td className="num">{fmt(x.n.READ)}</td><td className="num">{fmt(x.n.WRITE)}</td>
            {changed && <td className="num" title={`${fmt(x.ins)} inserted · ${fmt(x.upd)} updated · ${fmt(x.del)} deleted`}>{fmt(x.ins + x.upd)}{x.del > 0 && <b className="ae-bad"> −{fmt(x.del)}</b>}</td>}<td className="num">{fmt(x.n.DDL)}</td>
            <td className="num">{x.off ? <b className="ae-bad">{fmt(x.off)}</b> : 0}</td><td className="ae-muted">{x.last.slice(5, 16)}</td>
          </tr>
        ))}</tbody>
      </table>
      <p className="ae-muted ae-log-legend">
        {shown.length > 15 && <button type="button" className="ae-link" onClick={() => setMore(!more)}>{more ? "Show fewer" : `Show ${shown.length - 15} more`}</button>}</p>
    </Sec>
  );
}

const tail2 = (v: string) => v.split(".").slice(-2).join(".");
const UNKNOWN_ROLE = "(unknown role)"; // a query without a QUERY_HISTORY row (access.UNKNOWN_ROLE)

/** The readers of the period: direct and through-a-view queries from the first day index on (0: the whole window). */
function readersIn(r: Readers, from = 0) {
  const s = (v: number[]) => v.slice(from).reduce((a, x) => a + x, 0);
  return r.rows.map((x) => ({ ...x, dn: from ? s(x.daily) : x.direct, tn: from ? s(x.tdaily) : x.through })).filter((x) => x.dn + x.tn > 0);
}

/** "N read it (M through a view)": access.readers_head, for the period. */
function readersHead(r: Readers, from = 0) {
  const rows = readersIn(r, from);
  return `${rows.length} read it (${rows.filter((x) => x.tn > 0).length} through a view)`;
}

/** An object's readers, one row per user: read directly, through a view (marked with the view and the views between), or both. */
function ReadersCard({ r, from = 0, open }: { r: Readers; from?: number; open: Open }) {
  type R = ReturnType<typeof readersIn>[number];
  const rows = readersIn(r, from);
  if (!rows.length) return null;
  return (
    <Card help={HELP["activity.readers"]} title={readersHead(r, from)} sub="One row per user, most queries first: read directly, through a view the query named, or both. Through a view counts per view, so a query through two views counts twice; these reads are not in the query totals above">
      <DataTable rows={rows} csv="readers.csv" filter={rows.length > 10} limit={5} sort={{ key: "n", dir: -1 }} columns={[
        col<R>("user", "User", (x) => x.user, { render: (x) => <><button type="button" className="ae-link ae-mono" onClick={() => open("user", x.user)}>{x.user}</button>{x.kind !== "person" && <span className="ae-muted"> {x.kind}</span>}</> }),
        col<R>("marks", "How", (x) => x.marks.join(", "), { wrap: "wrap", render: (x) => <>
          {x.dn > 0 && <span className="ae-tag">direct</span>}
          {x.tn > 0 && x.via.slice(0, 2).map((v) => v.view
            ? <span key={v.view} className="ae-tag" title={[v.view, ...v.between].join(" > ")}>through <button type="button" className="ae-link ae-mono" onClick={() => open("object", v.view!)}>{tail2(v.view)}</button>{v.between.length > 0 && <span className="ae-muted"> +{v.between.length} between</span>}</span>
            : <span key="-" className="ae-tag" title="The query named no view: an owner's-rights procedure or task">through a procedure or task</span>)}
          {x.tn > 0 && x.via.length > 2 && <span className="ae-muted" title={x.via.map((v) => [v.view ?? "a procedure or task", ...v.between].join(" > ")).join("; ")}> +{x.via.length - 2} more views</span>}</> }),
        col<R>("roles", "Roles used", (x) => x.roles.join(", "), { wrap: "wrap", render: (x) => <span className="ae-mono">{x.roles.join(", ")}</span> }),
        col<R>("dn", "Direct reads", (x) => x.dn, { num: true }),
        col<R>("tn", "Through a view", (x) => x.tn, { num: true }),
        col<R>("n", "Queries", (x) => x.dn + x.tn, { num: true }),
        col<R>("last", "Last", (x) => x.last, { wrap: "nowrap", render: (x) => x.last.slice(5, 16) }),
      ]} />
    </Card>
  );
}

/** Reads through a view (BASE rows): the table under the view the query named, marked "through VW_X", never in the
 *  direct counts above it. from: the first day index of the period (the tab's period chips; 0 on the Activity page,
 *  which the server already cut). */
export function ThroughCard({ t, what, from = 0, open }: { t: Through; what: string; from?: number; open: Open }) {
  type R = Through["rows"][number] & { n: number };
  const rows: R[] = t.rows.map((r) => ({ ...r, n: from ? r.daily.slice(from).reduce((a, v) => a + v, 0) : r.queries })).filter((r) => r.n > 0);
  if (!rows.length) return null;
  const n = rows.reduce((a, r) => a + r.n, 0);
  const one = what === "object";
  return (
    <Card help={HELP[what === "all" ? "all.through" : "activity.through"]} title={one ? "Read through a view" : "Tables read through a view"}
      sub={`${fmt(n)} queries${t.n > t.rows.length ? ` · the busiest ${t.rows.length} of ${fmt(t.n)} rows` : ""} · not in the direct counts${one ? ", counted in its readers" : ""}: the query named the view, Snowflake recorded the table under it`}>
      <DataTable rows={rows} csv="read_through_view.csv" filter={rows.length > 10} sort={{ key: "n", dir: -1 }} columns={[
        ...(one ? [] : [col<R>("object", "Table", (r) => r.object, { wrap: "wrap", render: (r) => <button type="button" className="ae-link ae-mono" title={r.object} onClick={() => open("object", r.object)}>{tail2(r.object)}</button> })]),
        col<R>("via", "Through", (r) => r.via ?? "", { wrap: "wrap", render: (r) => r.via
          ? <span className="ae-tag">through <button type="button" className="ae-link ae-mono" title={r.via} onClick={() => open("object", r.via!)}>{tail2(r.via)}</button></span>
          : <span className="ae-muted" title="The query named no view: an owner's-rights procedure or task">no view named</span> }),
        ...(what === "user" ? [] : [col<R>("user", "User", (r) => r.user, { render: (r) => <button type="button" className="ae-link ae-mono" onClick={() => open("user", r.user)}>{r.user}</button> })]),
        ...(what === "role" ? [] : [col<R>("role", "Role used", (r) => r.role, { render: (r) => <span className="ae-mono">{r.role}</span> })]),
        col<R>("n", "Queries", (r) => r.n, { num: true }),
        col<R>("last", "Last", (r) => r.last, { wrap: "nowrap", render: (r) => r.last.slice(5, 16) }),
      ]} />
      {t.via.length > 1 && <p className="ae-muted">A query that names several views counts under the first by name: ACCESS_HISTORY does not say which view led to which table.</p>}
    </Card>
  );
}

/** An object's reads through views, one card per view the queries named: the chain view → views in between (from the
 * dependencies) → this object, and who read through it. from: the first day index of the period. */
function ThroughViews({ t, r, name, from, open }: { t: Through; r?: Readers | null; name: string; from: number; open: Open }) {
  const rows = t.rows.map((x) => ({ ...x, n: from ? x.daily.slice(from).reduce((a, v) => a + v, 0) : x.queries })).filter((x) => x.n > 0);
  const views = new Map<string, typeof rows>();
  for (const x of rows) views.set(x.via ?? "", [...(views.get(x.via ?? "") ?? []), x]);
  const between = (v: string) => r?.rows.flatMap((x) => x.via).find((y) => y.view === v)?.between ?? [];
  const list = [...views].sort((a, b) => b[1].reduce((n, x) => n + x.n, 0) - a[1].reduce((n, x) => n + x.n, 0));
  if (!list.length) return null;
  const total = rows.reduce((n, x) => n + x.n, 0);
  return (
    <>
      <p className="ae-answer">{fmt(total)} reads reached {own(name)} through {plural(list.length, "view")}. Snowflake records the view a query named and this object; the views in between come from the view definitions.</p>
      {list.map(([v, xs]) => (
        <Card key={v} help={HELP["activity.through"]} title={v ? <>Through <span className="ae-mono">{v}</span></> : "Through a procedure or task (no view named)"}
          right={<b>{fmt(xs.reduce((n, x) => n + x.n, 0))} reads · {plural(new Set(xs.map((x) => x.user)).size, "user")}</b>}>
          {v && <div className="ae-chain">
            <button type="button" className="ae-chain-box ae-link ae-mono" onClick={() => open("object", v)}>{tail2(v)}<small>named by the query</small></button>
            {between(v).map((b) => <Fragment key={b}><span aria-hidden>→</span><button type="button" className="ae-chain-box ae-chain-mid ae-link ae-mono" onClick={() => open("object", b)}>{tail2(b)}<small>in between, inferred</small></button></Fragment>)}
            <span aria-hidden>→</span><span className="ae-chain-box ae-chain-end ae-mono">{tail2(name)}</span>
          </div>}
          <DataTable rows={xs} csv={`through_${tail2(v || "procedure")}.csv`} filter={xs.length > 10} limit={10} sort={{ key: "n", dir: -1 }} columns={[
            col("user", "User", (x: (typeof xs)[number]) => x.user, { render: (x: (typeof xs)[number]) => <button type="button" className="ae-link ae-mono" onClick={() => open("user", x.user)}>{x.user}</button> }),
            col("role", "Role", (x: (typeof xs)[number]) => x.role, { wrap: "wrap" }),
            col("n", "Reads", (x: (typeof xs)[number]) => x.n, { num: true }),
            col("days", "Days", (x: (typeof xs)[number]) => x.days, { num: true }),
            col("last", "Last", (x: (typeof xs)[number]) => x.last, { wrap: "nowrap", render: (x: (typeof xs)[number]) => x.last.slice(5, 16) })]} />
        </Card>))}
      <p className="ae-muted ae-small">These reads are not in the query totals on Overview, which count queries that named this object. A query through two views counts once for each.</p>
    </>
  );
}

/** A view or table in the middle: no direct use, but views built on it were read. Inferred from the dependencies. */
function InferredCard({ x, open }: { x: Inferred; open: Open }) {
  type T = Inferred["tops"][number];
  return (
    <Card help={HELP["activity.inferred"]} title="Used through views built on it (inferred)"
      sub="Snowflake records the view a query named and the tables at the bottom, never the views in between. Guessed from the dependencies: not a recorded use.">
      {x.capped && <Banner tone="warn" title="Only the first objects above it" lines={["The walk up the dependencies stopped early: more views may be built on it."]} />}
      <DataTable rows={x.tops} csv="used_through_views.csv" filter={x.tops.length > 10} sort={{ key: "queries", dir: -1 }} columns={[
        col<T>("object", "Used through", (r) => r.object, { wrap: "wrap", render: (r) => <span className="ae-tag">through <button type="button" className="ae-link ae-mono" title={r.object} onClick={() => open("object", r.object)}>{tail2(r.object)}</button></span> }),
        col<T>("path", "Chain", (r) => r.path.join(" > "), { wrap: "wrap", render: (r) => <span className="ae-mono ae-muted">{r.path.map(tail2).join(" → ")}</span> }),
        col<T>("queries", "Queries on the view", (r) => r.queries, { num: true }),
        col<T>("users", "Users", (r) => r.users, { num: true }),
        col<T>("last", "Last", (r) => r.last, { wrap: "nowrap", render: (r) => r.last.slice(5, 16) }),
      ]} />
    </Card>
  );
}

function Plain({ d, rows, open }: { d: ActivityPage; rows: ActivityRow[]; open: Open }) {
  const cols = (["user", "role", "client", "object", "type"] as ActivityKey[]).filter((k) => !(k === "object" && d.what === "object"));
  return (
    <DataTable rows={rows} csv={`${d.name}_ddl.csv`} sort={{ key: "last", dir: -1 }} filter={false} columns={[
      ...cols.map((k) => col<ActivityRow>(k, LABEL[k], (r) => r[k], k === "user" || k === "role" || k === "object"
        ? { render: (r) => <button type="button" className="ae-link ae-mono" onClick={() => open(k, r[k])}>{r[k]}</button> } : {})),
      ...(rows.some((r) => r.ops?.length) ? [col<ActivityRow>("ops", "Operation", (r) => (r.ops ?? []).join(", "), { wrap: "nowrap" })] : []),
      ...(rows.some((r) => r.warehouses?.length) ? [col<ActivityRow>("wh", "Warehouse", (r) => (r.warehouses ?? []).join(", "), { wrap: "nowrap" })] : []),
      ...(rows.some((r) => r.run_by?.length) ? [col<ActivityRow>("run_by", "Run by", (r) => (r.run_by ?? []).join(", "), { wrap: "wrap" })] : []),
      col<ActivityRow>("queries", "Queries", (r) => r.queries, { num: true }),
      col<ActivityRow>("last", "Last", (r) => r.last),
    ]} />
  );
}

function Paths({ d }: { d: ActivityPage }) {
  const c = useApp();
  type G = NonNullable<ActivityPage["gone"]>[number];
  if (!d.graph && !d.gone!.length) return null;
  return (
    <>
      {d.graph && <GraphCard g={d.graph} refs={d.refs} param="afocus" />}
      {d.gone!.length > 0 && (
        <Sec help="nogrant" title="Used, but with no grant path now" sub="An admin role, or the grant was removed after the query: worth a look.">
          <DataTable rows={d.gone!} csv={`${d.name}_activity_no_path.csv`} rowTone={() => "warn"} filter={false} columns={[
            col<G>("user", "User", (r) => r.user, { render: (r) => <button type="button" className="ae-link ae-mono" onClick={() => c.nav("access", { user: r.user, show: "activity" })}>{r.user}</button> }),
            col<G>("role", "Role used", (r) => r.role),
            col<G>("object", "Table", (r) => r.object),
            col<G>("action", "Action", (r) => r.action),
          ]} />
        </Sec>
      )}
    </>
  );
}

/** What each user and role used sees of sensitive data: one column per sensitive or masked column. */
function Sensitive({ d }: { d: ActivityPage }) {
  type P = ActivitySensitive["people"][number] & { object: string };
  const people: P[] = d.sensitive!.flatMap((o) => o.people.map((p) => ({ ...p, object: o.object })));
  return (
    <>
      {d.sensitive!.filter((o) => o.people.length).map((o) => {
        const cols = [...new Set([...o.columns, ...Object.keys(o.masking)])].sort();
        return (
          <Sec key={o.object} help="sees" title={<>What each user and role used sees{d.what !== "object" && <> in <span className="ae-mono">{o.object}</span></>}</>}
            sub={`One column per sensitive or masked column, from the policy text for the role the query ran with · red: readable in clear · ${o.row_policies.length ? `row access policy ${o.row_policies.map((p) => p.split(".").pop()).join(", ")}` : "no row access policy"}`}>
            <DataTable rows={people.filter((p) => p.object === o.object)} csv={`${o.object}_seen.csv`} filter={false} rowTone={(r) => r.clear.length ? "bad" : null} columns={[
              col<P>("user", "User · role used", (r) => `${r.user} ${r.role}`, { render: (r) => <><span className="ae-mono">{r.user}</span><div className="ae-muted">{r.role}</div></> }),
              ...cols.map((c) => col<P>(c, `${c} · ${o.masking[c] ? o.masking[c].map((x) => x.split(".").pop()).join(", ") : "no policy"}`, (r) => r.clear.includes(c) ? "in clear" : r.masked.includes(c) ? "masked" : "–", {
                render: (r) => r.clear.includes(c) ? <b className="ae-bad">in clear</b> : r.masked.includes(c) ? <span className="ae-muted">masked</span> : <span className="ae-muted">–</span> })),
              col<P>("rows", "Rows", (r) => ROWS[r.rows]),
              col<P>("read", "Can read now", (r) => r.read ? "yes" : "no"),
            ]} />
          </Sec>
        );
      })}
      {d.mark && (
        <Sec help="mark" title="Mark this table as sensitive" sub={`It has no sensitive tag. Tag it with ${d.mark.tag} = '${d.mark.value}', or let Snowflake classify its columns.`}>
          <CodeOutput changes={[]} name={`${d.name}_mark_sensitive`} texts={{ sql: d.mark.sql, tf: d.mark.tf, ticket: d.mark.ticket }} />
        </Sec>
      )}
    </>
  );
}

/** Every query behind the tab, one by one: SQL to run in Snowflake (query ids, times, users, roles; no query text). */
function QuerySql({ d }: { d: ActivityPage }) {
  const [done, setDone] = useState("");
  return (
    <section className="ae-log-sql">
      <div className="ae-log-sqlh"><div><h3>Every query, one by one</h3><p>Run in Snowflake for the query ids and times behind these counts (no query text). The app never runs it.</p></div>
        <button type="button" className="ae-btn" onClick={() => copyText(d.query_sql ?? "").then((ok) => { setDone(ok ? "Copied" : "Select and copy"); setTimeout(() => setDone(""), 1500); })}>{done || "Copy"}</button></div>
      <pre tabIndex={0}>{d.query_sql}</pre>
    </section>
  );
}

function Checks({ d }: { d: ActivityPage }) {
  const c = useApp();
  return (
    <Sec id="ae-log-checks" help="checks" title="Checks on this tab" sub={plural(d.findings!.length, "finding")}>
      {d.findings!.length ? d.findings!.map((f, i) => (
        <div key={i} className={`ae-log-check ae-log-check-${f.severity.toLowerCase()}`}>
          <b>{f.severity} · #{f.num} {f.title}</b>
          <span>{f.grantee}: {f.detail}</span>
          <button type="button" className="ae-link" onClick={() => c.nav("rules", { rule: f.num })}>Open finding and fix →</button>
        </div>
      )) : <p className="ae-muted">No activity rule fires here.</p>}
    </Sec>
  );
}
