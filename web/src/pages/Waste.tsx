// Waste and savings: work spent on what nobody reads (warehouse seconds of writes, bytes of loads: no credits are
// read) and access nobody uses. Overview with the figures, each kind of waste in full on its own sub-tab; the tables
// page, sort and search on the server.
import { useApi } from "../api/client";
import type { WastePage, WasteRow } from "../api/types";
import { Card, DataTable, EmptyState, Figs, FilterChips, MiniBar, StackBar, Tabs } from "../components";
import { useApp } from "../ctx";
import { size } from "./Files";
import { col, Head, Load } from "./common";
import { HELP } from "./help";

const fmt = (n: number) => n.toLocaleString("en-US");
const plural = (n: number, w: string, ws = `${w}s`) => `${fmt(n)} ${n === 1 ? w : ws}`;
/** Warehouse time: 1,234 h, 5.2 h, 40 min. */
export const hours = (s: number) => (s >= 36000 ? `${fmt(Math.round(s / 3600))} h` : s >= 3600 ? `${(s / 3600).toFixed(1)} h` : `${Math.max(1, Math.round(s / 60))} min`);
const pct = (a: number, b: number) => (b ? `${Math.round((100 * a) / b)}%` : "0%");
const KIND: [string, string, string][] = [["create", "Create table as select", "high"], ["write", "Insert, merge, update", "medium"],
  ["refresh", "External table refresh", "low"], ["load", "Copy into", "lvl-read"], ["other", "Other writes", "lvl-own"]];
const SUBS = ["overview", "writes", "copies", "loads", "access"] as const;

export function WastePageView() {
  const c = useApp();
  const sub = SUBS.includes(c.params.wsub as (typeof SUBS)[number]) ? c.params.wsub! : "overview";
  const s = useApi<WastePage>("waste", { view: c.view, part: "overview" }); // figures only: each table asks for its rows
  return (
    <>
      <Head title="Waste and savings" quiet sub="Work spent on data nobody reads, and access nobody uses." />
      <Load s={s} wait="Working out what nobody reads">{(d) => !d.available
        ? <Card title="No activity to show"><EmptyState title="Waste and savings needs the activity read">{d.reason}</EmptyState></Card>
        : <>
          <Answer d={d} />
          <Tabs nav={2} active={sub} onChange={(k) => c.set({ wsub: k === "overview" ? null : k })} tabs={[
            { key: "overview", label: "Overview" },
            { key: "writes", label: "Writes nobody reads", count: d.writes.unread - d.writes.gone },
            { key: "copies", label: "Copies nobody reads", count: d.copies.unread },
            { key: "loads", label: "Loads nobody reads", count: d.loads.targets },
            { key: "access", label: "Access nobody uses", count: d.access.dormant + d.access.disabled + d.access.orphans + d.apps.unused.length },
          ]} />
          {sub === "overview" && <Overview d={d} />}
          {sub === "writes" && <Writes d={d} />}
          {sub === "copies" && <Rows d={d} part="copies" />}
          {sub === "loads" && <Rows d={d} part="loads" />}
          {sub === "access" && <Access d={d} />}
        </>}</Load>
    </>
  );
}

/** The answer first: the time and bytes spent on what nobody reads, in the window read. */
function Answer({ d }: { d: WastePage }) {
  const w = d.writes, kept = w.unread_seconds - w.gone_seconds;
  return (
    <>
      <p className="ae-answer">
        {hours(w.unread_seconds)} of warehouse time in {d.days} days went into {plural(w.unread, "table")} nobody read
        {w.seconds > 0 && <> ({pct(w.unread_seconds, w.seconds)} of all write time)</>}{d.loads.unread_bytes > 0 && <>, and {size(d.loads.unread_bytes)} were loaded into tables nobody read</>}.
      </p>
      <Figs items={[
        { key: "w", n: hours(kept), text: "on tables still there, never read", bad: kept > 0, note: `${plural(w.unread - w.gone, "table")}; ${hours(w.gone_seconds)} more on ${plural(w.gone, "table")} dropped since` },
        { key: "c", n: fmt(d.copies.unread), text: `of ${fmt(d.copies.targets)} copy targets never read`, bad: d.copies.unread > 0, note: d.copies.fan ? `${plural(d.copies.fan, "source")} copied to 3 or more of them` : undefined },
        { key: "l", n: size(d.loads.unread_bytes), text: "loaded into tables never read", note: `${pct(d.loads.unread_bytes, d.loads.bytes)} of ${size(d.loads.bytes)} loaded` },
        { key: "a", n: fmt(d.access.dormant + d.access.disabled), text: "inactive people still holding roles", bad: d.access.dormant + d.access.disabled > 0, note: `${plural(d.access.orphans, "role")} nobody holds` },
      ]} />
      <p className="ae-muted ae-small">Warehouse seconds per object written (a statement writing two tables counts twice), not credits. Never read: by nobody, directly, through a view or through anything built from it, in the {d.days} days of activity and {d.use_days} days of object use read.</p>
    </>
  );
}

function Overview({ d }: { d: WastePage }) {
  const c = useApp();
  const w = d.writes;
  const top = (xs: { name: string; seconds: number }[], total: number, more: number, what: string) => (
    <ul className="ae-linelist">
      {xs.map((x) => <li key={x.name}><span className="ae-mono" title={x.name}>{x.name}</span><MiniBar of={w.unread_seconds} parts={[{ key: "s", label: "Seconds", value: x.seconds, cls: "high" }]} text={`${hours(x.seconds)} · ${pct(x.seconds, total)}`} /></li>)}
      {more > xs.length && <li className="ae-muted">+{fmt(more - xs.length)} more {what}</li>}
    </ul>
  );
  return (
    <div className="ae-two">
      <Card help={HELP["waste.writes"]} title="Writes nobody reads" sub={`${plural(w.unread, "table")} of ${fmt(w.written)} written, ${pct(w.unread_seconds, w.seconds)} of write time`}
        right={<button type="button" className="ae-link" onClick={() => c.set({ wsub: "writes" })}>Every table</button>}>
        <StackBar label="Write time on tables nobody read, by kind of statement" parts={KIND.map(([key, label, cls]) => ({ key, label: `${label} (${hours(w.kinds[key] ?? 0)})`, cls, value: Math.round(w.kinds[key] ?? 0) }))} />
        <h4 className="ae-log-h4">By warehouse</h4>
        {top(w.warehouses, w.unread_seconds, w.warehouses_total, "warehouses")}
        <h4 className="ae-log-h4">By procedure, task or user</h4>
        {top(w.runs, w.unread_seconds, w.runs_total, "")}
        {w.people > 0 && <p className="ae-muted">{plural(w.people, "table")} of them written by people by hand.</p>}
      </Card>
      <Card help={HELP["waste.copies"]} title="Copies and loads nobody reads"
        right={<button type="button" className="ae-link" onClick={() => c.set({ wsub: "copies" })}>Every copy</button>}>
        <StackBar label="Copy targets" parts={[{ key: "u", label: "Never read", value: d.copies.unread, cls: "high" }, { key: "r", label: "Read", value: d.copies.targets - d.copies.unread, cls: "low" }]} />
        <p>{plural(d.copies.unread, "copy target")} of {fmt(d.copies.targets)} never read{d.copies.gone > 0 && <>, {fmt(d.copies.gone)} of them dropped since</>}; they come from {plural(d.copies.sources, "source")}.</p>
        <StackBar label="Bytes loaded" parts={[{ key: "u", label: `Into tables never read (${size(d.loads.unread_bytes)})`, value: d.loads.unread_bytes, cls: "high" }, { key: "r", label: `Into tables read (${size(d.loads.bytes - d.loads.unread_bytes)})`, value: d.loads.bytes - d.loads.unread_bytes, cls: "low" }]} />
        <p>{size(d.loads.unread_bytes)} loaded into {plural(d.loads.targets, "table")} nobody read. <button type="button" className="ae-link" onClick={() => c.set({ wsub: "loads" })}>Every load</button></p>
      </Card>
      <Access d={d} />
    </div>
  );
}

/** Access nobody uses: rule counts and apps, each a link to where it is acted on. */
function Access({ d }: { d: WastePage }) {
  const c = useApp();
  const line = (n: number, text: string, go: () => void, bad = false) => (
    <button type="button" className="ae-linerow" onClick={go}><span>{text}</span><b className={bad && n ? "ae-tone-bad" : ""}>{fmt(n)}</b></button>);
  return (
    <Card help={HELP["waste.access"]} title="Access nobody uses"><div className="ae-linerows">
      {line(d.access.stale_sensitive, "Inactive people who can read sensitive data", () => c.nav("rules", { rule: "7", sev: "all" }), true)}
      {line(d.access.dormant, "Dormant people holding roles", () => c.nav("rules", { rule: "16", sev: "all" }), true)}
      {line(d.access.disabled, "Disabled users holding roles", () => c.nav("rules", { rule: "8", sev: "all" }))}
      {line(d.access.orphans, "Roles nobody holds", () => c.nav("rules", { rule: "13", sev: "all" }))}
      {line(d.apps.unused.length, `Streamlit apps nobody opened (of ${fmt(d.apps.total)})`, () => c.nav("objuse", { type: "STREAMLIT" }))}
      </div>
      <div className="ae-how-links">
        <button type="button" className="ae-link" onClick={() => c.nav("usage")}>Grants to trim</button>
        <button type="button" className="ae-link" onClick={() => c.nav("objuse")}>Unused objects</button>
      </div>
    </Card>
  );
}

function Writes({ d }: { d: WastePage }) {
  const c = useApp();
  const gone = c.params.gone === "1";
  return (
    <Card help={HELP["waste.writes"]} title={gone ? "Tables written, never read, dropped since" : "Tables written, never read"}
      sub="Most warehouse time first" right={<FilterChips label="Tables" value={gone ? "gone" : "kept"} onPick={(k) => c.set({ gone: k === "gone" ? "1" : null })}
        items={[{ key: "kept", label: `Still there (${fmt(d.writes.unread - d.writes.gone)})` }, { key: "gone", label: `Dropped since (${fmt(d.writes.gone)})` }]} />}>
      <Table part="writes" gone={gone} />
    </Card>
  );
}

function Rows({ d, part }: { d: WastePage; part: "copies" | "loads" }) {
  return part === "copies"
    ? <Card help={HELP["waste.copies"]} title="Copy targets never read" sub={`${plural(d.copies.unread, "table")}; the tables copied into them`}><Table part="copies" /></Card>
    : <Card help={HELP["waste.loads"]} title="Loads into tables never read" sub="Most bytes first"><Table part="loads" /></Card>;
}

function Table({ part, gone }: { part: "writes" | "copies" | "loads"; gone?: boolean }) {
  const c = useApp();
  const obj = col<WasteRow>("object", "Table", (r) => r.object, { wrap: "wrap", render: (r) => r.gone
    ? <span className="ae-mono" title="No longer in the inventory">{r.object}</span>
    : <button type="button" className="ae-link ae-mono" onClick={() => c.nav("object", { name: r.object })}>{r.object}</button> });
  const list = (xs?: string[]) => (xs ?? []).slice(0, 3).join(", ") + ((xs?.length ?? 0) > 3 ? ` +${xs!.length - 3}` : "");
  const cols = part === "writes" ? [obj,
    col<WasteRow>("seconds", "Warehouse time", (r) => r.seconds ?? 0, { num: true, render: (r) => hours(r.seconds ?? 0) }),
    col<WasteRow>("queries", "Writes", (r) => r.queries ?? 0, { num: true }),
    col<WasteRow>("runs", "Written by", (r) => list(r.runs), { wrap: "wrap" }),
    col<WasteRow>("last", "Last written", (r) => (r.last ?? "").slice(0, 10))]
    : part === "copies" ? [obj,
      col<WasteRow>("sources", "Copied from", (r) => list(r.sources), { wrap: "wrap" }),
      col<WasteRow>("queries", "Copies", (r) => r.queries ?? 0, { num: true }),
      col<WasteRow>("last", "Last copy", (r) => (r.last ?? "").slice(0, 10))]
      : [obj, col<WasteRow>("bytes", "Loaded", (r) => r.bytes ?? 0, { num: true, render: (r) => size(r.bytes ?? 0) })];
  return (
    <DataTable key={`${part}|${gone}`} columns={cols} rows={[]} csv={`waste_${part}.csv`} empty="Nothing here: everything written was read."
      sort={{ key: part === "loads" ? "bytes" : part === "writes" ? "seconds" : "queries", dir: -1 }}
      server={{ path: "waste", params: { view: c.view, part, gone: gone ? "1" : null } }} />
  );
}
