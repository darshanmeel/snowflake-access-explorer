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
/** Warehouse time: 1,234 h, 5.2 h, 40 min, 4.5 min, 14 s, 0 s. */
export const hours = (s: number) => (s >= 36000 ? `${fmt(Math.round(s / 3600))} h` : s >= 3600 ? `${(s / 3600).toFixed(1)} h`
  : s >= 600 ? `${Math.round(s / 60)} min` : s >= 60 ? `${(s / 60).toFixed(1)} min` : `${Math.round(s)} s`);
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
            { key: "copies", label: "Copies nobody reads", count: d.copies.unread - d.copies.gone },
            { key: "loads", label: "Loads nobody reads", count: d.loads.targets },
            { key: "access", label: "Access nobody uses", count: d.access.inactive + d.access.orphans + d.apps.unused.length }, // distinct items: the sensitive readers are among the inactive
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
  const c = useApp();
  const w = d.writes, kept = w.unread_seconds - w.gone_seconds;
  return (
    <>
      <ul className="ae-points ae-points-lede">
        <li><b>{hours(w.unread_seconds)}</b> of warehouse time in {d.days} days on {plural(w.unread, "table")} nobody read{w.seconds > 0 && <> ({pct(w.unread_seconds, w.seconds)} of all write time)</>}</li>
        {d.loads.unread_bytes > 0 && <li><b>{size(d.loads.unread_bytes)}</b> loaded into tables nobody read</li>}
      </ul>
      <Figs items={[
        { key: "w", n: hours(kept), text: "on tables still there, never read", bad: kept >= 3600, go: () => c.set({ wsub: "writes" }),
          note: plural(w.unread - w.gone, "table") + (w.gone ? ` · +${hours(w.gone_seconds)} on ${fmt(w.gone)} dropped` : "") },
        { key: "c", n: fmt(d.copies.unread - d.copies.gone), text: "copy targets never read, still there", bad: d.copies.unread > d.copies.gone,
          go: () => c.set({ wsub: "copies" }), note: [`of ${fmt(d.copies.targets)}`, d.copies.gone && `+${fmt(d.copies.gone)} dropped (low)`,
            d.copies.fan && `${fmt(d.copies.fan)} sources → 3+ copies`].filter(Boolean).join(" · ") },
        { key: "l", n: size(d.loads.unread_bytes), text: "loaded into tables never read", go: () => c.set({ wsub: "loads" }), note: `${pct(d.loads.unread_bytes, d.loads.bytes)} of ${size(d.loads.bytes)} loaded` },
        { key: "a", n: fmt(d.access.inactive), text: "inactive people still holding roles", bad: d.access.inactive > 0, go: () => c.set({ wsub: "access" }), note: `${plural(d.access.orphans, "role")} nobody holds` },
      ]} />
      <ul className="ae-points ae-muted ae-small">
        <li>Warehouse seconds per table written, not credits (a statement writing two tables counts twice)</li>
        <li>Never read: not directly, through a view or through anything built from it ({d.days} days of activity, {d.use_days} of object use)</li>
      </ul>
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
        <StackBar label="Write time on tables nobody read, by kind of statement" parts={KIND.filter(([key]) => (w.kinds[key] ?? 0) > 0).map(([key, label, cls]) => ({ key, label, cls, value: w.kinds[key], text: hours(w.kinds[key]) }))} />
        <h4 className="ae-log-h4">By warehouse</h4>
        {top(w.warehouses, w.unread_seconds, w.warehouses_total, "warehouses")}
        <h4 className="ae-log-h4">By procedure, task or user</h4>
        {top(w.runs, w.unread_seconds, w.runs_total, "procedures, tasks or users")}
        {w.people > 0 && <ul className="ae-points ae-muted"><li>{plural(w.people, "table")} written by people by hand</li></ul>}
      </Card>
      <Card help={HELP["waste.copies"]} title="Copies and loads nobody reads"
        right={<button type="button" className="ae-link" onClick={() => c.set({ wsub: "copies" })}>Every copy</button>}>
        <StackBar label="Copy targets" parts={[
          { key: "u", label: "Never read, still there", value: d.copies.unread - d.copies.gone, cls: "high", text: fmt(d.copies.unread - d.copies.gone) },
          { key: "g", label: "Never read, dropped since", value: d.copies.gone, cls: "medium", text: fmt(d.copies.gone) },
          { key: "r", label: "Read", value: d.copies.targets - d.copies.unread, cls: "low", text: fmt(d.copies.targets - d.copies.unread) }]} />
        <ul className="ae-points">
          <li><b>{fmt(d.copies.unread - d.copies.gone)}</b> never read, still there</li>
          {d.copies.gone > 0 && <li><b>{fmt(d.copies.gone)}</b> dropped since: only their copy time was spent</li>}
          <li>From {plural(d.copies.sources, "source")}</li>
        </ul>
        <StackBar label="Bytes loaded" parts={[{ key: "u", label: "Into tables never read", value: d.loads.unread_bytes, cls: "high", text: size(d.loads.unread_bytes) }, { key: "r", label: "Into tables read", value: d.loads.bytes - d.loads.unread_bytes, cls: "low", text: size(d.loads.bytes - d.loads.unread_bytes) }]} />
        <ul className="ae-points">
          <li><b>{size(d.loads.unread_bytes)}</b> into {plural(d.loads.targets, "table")} nobody read · <button type="button" className="ae-link" onClick={() => c.set({ wsub: "loads" })}>Every load</button></li>
        </ul>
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
      {line(d.access.inactive, "Inactive people holding roles (dormant or disabled)", () => c.nav("rules", { part: "stale" }), true)}
      {line(d.access.stale_sensitive, "of them, can read sensitive data", () => c.nav("rules", { rule: "7", sev: "all" }), true)}
      {line(d.access.orphans, "Roles nobody holds", () => c.nav("rules", { rule: "13", sev: "all" }))}
      {line(d.apps.unused.length, `Streamlit apps nobody opened (of ${fmt(d.apps.total)})`, () => c.nav("objuse", { tab: "all", type: "STREAMLIT" }))}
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
  const c = useApp();
  const gone = c.params.gone === "1";
  return part === "copies"
    ? <Card help={HELP["waste.copies"]} title={gone ? "Copy targets never read, dropped since" : "Copy targets never read"}
      sub={gone ? "Dropped: nothing left to remove, only the copy time was spent" : "The tables copied into them, most copies first"}
      right={<FilterChips label="Tables" value={gone ? "gone" : "kept"} onPick={(k) => c.set({ gone: k === "gone" ? "1" : null })}
        items={[{ key: "kept", label: `Still there (${fmt(d.copies.unread - d.copies.gone)})` }, { key: "gone", label: `Dropped since (${fmt(d.copies.gone)})` }]} />}>
      <Table part="copies" gone={gone} /></Card>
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
    <DataTable key={`${part}|${gone}`} columns={cols} rows={[]} csv={`waste_${part}${gone ? "_dropped" : ""}.csv`}
      empty={part === "writes" ? (gone ? "No table nobody read was dropped since." : "Every table written and still there was read.") : part === "copies" ? (gone ? "No copy target nobody read was dropped since." : "Every copy target still there was read.") : "Every load went into a table someone read."}
      sort={{ key: part === "loads" ? "bytes" : part === "writes" ? "seconds" : "queries", dir: -1 }}
      server={{ path: "waste", params: { view: c.view, part, gone: gone ? "1" : null } }} />
  );
}
