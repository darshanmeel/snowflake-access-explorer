// Object activity: every table, view, warehouse and Streamlit app by its last use (ACCESS_HISTORY, QUERY_HISTORY):
// what is not used, tables read but never written and the reverse. Counts and the chart come with the page; the
// table pages, sorts and searches on the server.
import { useApi } from "../api/client";
import type { ObjUsePage, ObjUseRow } from "../api/types";
import { Fold, StackBar, Figs, AgeBars, Card, DataTable, EmptyState, FilterChips, Tabs } from "../components";
import { useApp } from "../ctx";
import { col, Controls, Load, Pick, Sel } from "./common";
import { HELP } from "./help";

const TABS = ["unused", "read_only", "write_only", "all"] as const;
const plural = (n: number, w: string) => `${n.toLocaleString("en-US")} ${w}${n === 1 ? "" : "s"}`;

export function ObjectUsePageView() {
  const c = useApp();
  const p = { view: c.view, tab: c.params.tab, days: c.params.days, type: c.params.type, scope: c.params.scope, each: c.params.each };
  const s = useApi<ObjUsePage>("objuse", { ...p, limit: "0" }); // counts only: the table asks for its rows
  return (
    <>
      <div className="ae-headrow"><h2 className="ae-sr">Used or not</h2></div>
      <Load s={s} wait="Reading the last use of every object">{(d) => <Body d={d} />}</Load>
    </>
  );
}

function Body({ d }: { d: ObjUsePage }) {
  const c = useApp();
  const tab = d.tab;
  const known = d.types.some((t) => t.buckets.nodata < t.total);
  if (!known) return (
    <Card title="No activity to show">
      <EmptyState title="Object activity needs ACCESS_HISTORY">{d.reason ?? d.notes.join(" ")}</EmptyState>
      <p className="ae-note">{d.enable}</p>
    </Card>
  );
  const types = [["", "Any type"], ...d.types.map((t) => [t.type, t.type.toLowerCase()])] as [string, string][];
  return (
    <>
      <p className="ae-answer">
        {d.tabs.unused.toLocaleString("en-US")} of {d.tabs.all.toLocaleString("en-US")} objects were not used in {d.days} days{d.unused_new > 0 && <> ({d.unused_new.toLocaleString("en-US")} of them new or changed)</>}
      </p>
      <Figs items={(() => {
        const t = (k: string) => d.types.reduce((x, y) => x + (y.buckets[k as keyof typeof y.buckets] ?? 0), 0);
        return [
          { key: "none", n: t("none").toLocaleString("en-US"), text: "never used in this data", bad: t("none") > 0 },
          { key: "180", n: t("180").toLocaleString("en-US"), text: "last used 91 to 180 days ago" },
          { key: "nodata", n: t("nodata").toLocaleString("en-US"), text: "no activity data", note: "cannot say" },
        ];
      })()} />
      {!d.available && d.reason && <p className="ae-warn-word">{d.reason}</p>}
      {d.notes.map((n) => <p key={n} className="ae-muted">Not read: {n}</p>)}
      <Fold label="Period, type, database" on={d.days !== 90 || !!d.type || !!d.scope}>
      <Controls>
        <FilterChips label="Days" value={String(d.days)} onPick={(k) => c.set({ days: k === "90" ? null : k })}
          items={d.periods.map((x) => ({ key: String(x), label: `${x} days` }))} />
        <Sel label="Type" value={d.type} options={types} onPick={(v) => c.set({ type: v || null })} />
        <Pick label="Database or schema" value={d.scope} what="databases,objects" params={{ type: "SCHEMA" }} onPick={(v) => c.set({ scope: v })} />
        {d.scope && <button type="button" className="ae-chip ae-chip-plain" onClick={() => c.set({ scope: null })} aria-label="Clear database or schema">Clear ×</button>}
      </Controls>
      </Fold>
      <Tabs nav active={tab} onChange={(k) => c.set({ tab: k === "unused" ? null : k })} tabs={[
        { key: "unused", label: "Not used", count: d.tabs.unused },
        { key: "read_only", label: "Read, never written", count: d.tabs.read_only },
        { key: "write_only", label: "Written, never read", count: d.tabs.write_only },
        { key: "all", label: "All objects", count: d.tabs.all },
      ]} />
      {tab === "unused" && (
        <Card help={HELP["objuse.when"]} title="When they were last used">
          <StackBar parts={[["30", "Used in 30 days", "lvl-own"], ["90", "31 to 90 days", "lvl-read"], ["180", "91 to 180 days", "medium"], ["none", "Never used", "high"], ["nodata", "No data", "low"]].map(([key, label, cls]) => ({ key, label, cls,
            value: d.types.reduce((x, y) => x + (y.buckets[key as keyof typeof y.buckets] ?? 0), 0) }))} />
        </Card>)}
      {tab === "unused" && d.places.length > 0 && <Places d={d} />}
      {tab === "unused" && <Fold label="Per type" on={!!d.type}>
        <Card help={HELP["objuse.types"]} title="Last use per type" sub="A type picks the table below.">
          <AgeBars types={d.types} onPick={(t) => c.set({ type: t === d.type ? null : t })} />
        </Card></Fold>}
      <Card help={HELP["objuse.table"]} title={TITLE[tab](d.days)} sub={tab === "unused" && d.rolled ? `${SUB[tab]} ${d.rolled.toLocaleString("en-US")} more are in the unused schemas and databases above.` : SUB[tab]}
        right={tab === "unused" && (d.rolled > 0 || d.each) ? <button type="button" className="ae-btn" aria-pressed={d.each} onClick={() => c.set({ each: d.each ? null : "1" })}>{d.each ? "Roll up unused schemas" : "List every object"}</button> : undefined}>
        <Table d={d} />
        <p className="ae-muted ae-foot">{`History: data ${d.history.data} days · warehouses ${d.history.warehouse} days · apps ${d.history.app} days.`}</p>
        <details className="ae-muted ae-small">
          <summary>How use is counted</summary>
          Tables and views: ACCESS_HISTORY, reads through a view count as reads{d.base_read ? "" : " (this snapshot has direct reads only)"}.
          {" "}Warehouses: queries run, QUERY_HISTORY. Streamlit apps: queries for their viewers.
          {" "}A warehouse or app not used in its history counts as no activity data, and is left out of a longer window: older use is unknown.
          {" "}Procedures, functions and tasks have no use in the snapshot: "no activity data", never "not used".
          {d.source === "demo values" && " These are demo values."}
        </details>
      </Card>
    </>
  );
}

/** Last use per database and schema, most days unused first; the ones with nothing used are marked. */
function Places({ d }: { d: ObjUsePage }) {
  const c = useApp();
  type P = ObjUsePage["places"][number];
  const dbs = d.places.filter((x) => x.unused && x.kind === "database").length;
  const scs = d.places.filter((x) => x.unused && x.kind === "schema").length;
  const ago = (n: number | null) => (n === null ? "never in this data" : n === 0 ? "today" : n === 1 ? "yesterday" : `${n} days ago`);
  return (
    <Card help={HELP["objuse.places"]} title="Last use per database and schema"
      sub={`Most days unused first · nothing used in ${d.days} days: ${plural(dbs, "database")}, ${plural(scs, "schema")}`}>
      <DataTable rows={d.places} limit={10} csv={`last_use_places_${d.days}d.csv`} columns={[
        col("n", "Database or schema", (x: P) => x.name, { wrap: "wrap", render: (x: P) => <>
          <button type="button" className="ae-link ae-mono" title="Show its objects" onClick={() => c.set({ scope: x.name, each: "1" })}>{x.name}</button>
          {x.unused && <span className="ae-otag ae-otag-warn" style={{ marginLeft: 6 }}>not used</span>}</> }),
        col("k", "Kind", (x: P) => x.kind, { wrap: "nowrap" }),
        col("o", "Objects", (x: P) => x.objects, { num: true }),
        col("u", `Used in ${d.days} days`, (x: P) => x.used, { num: true }),
        col("l", "Last used", (x: P) => ago(x.last), { wrap: "nowrap" })]} />
    </Card>
  );
}

const TITLE: Record<(typeof TABS)[number], (days: number) => string> = {
  unused: (n) => `Not used in the last ${n} days`, read_only: (n) => `Tables read, never written in ${n} days`,
  write_only: (n) => `Tables written, never read in ${n} days`, all: (n) => `Every object, use in the last ${n} days`,
};
const SUB: Record<(typeof TABS)[number], string> = {
  unused: "Never used first, then the longest unused.",
  read_only: "Read, no inserts, updates or merges.",
  write_only: "Loaded, but nobody read it.",
  all: "Every object, by name.",
};
const SORT: Record<(typeof TABS)[number], { key: string; dir: 1 | -1 }> = {
  unused: { key: "days", dir: -1 }, read_only: { key: "read_q", dir: -1 }, write_only: { key: "write_q", dir: -1 }, all: { key: "object", dir: 1 },
};

function Table({ d }: { d: ObjUsePage }) {
  const c = useApp();
  const day = (v: string | null) => (v ? v.slice(0, 10) : "–");
  const cols = [
    col<ObjUseRow>("object", "Object", (r) => r.object, { wrap: "wrap",
      render: (r) => <span>
        <button type="button" className="ae-link ae-mono" onClick={() => c.nav("object", { name: r.object })}>{r.object}</button>
        {r.new && <span className="ae-otag ae-otag-warn" title="DDL on it in the activity window: created or changed recently"> new or changed</span>}
        {r.sensitive && <span className="ae-sens-word"> · sensitive</span>}
      </span>,
    }),
    col<ObjUseRow>("type", "Type", (r) => r.type.toLowerCase()),
    col<ObjUseRow>("last_read", "Last read", (r) => day(r.last_read), { help: "Warehouses: last query run; apps: last opened" }),
    col<ObjUseRow>("last_write", "Last written", (r) => day(r.last_write)),
    col<ObjUseRow>("days", "Days unused", (r) => r.days_since ?? (r.bucket !== "nodata" ? "never" : r.history ? `none in ${r.history}` : "no data"), { num: true }),
    col<ObjUseRow>("read_q", "Read queries", (r) => r.read_q, { num: true, help: `In the last ${d.days} days; warehouses: queries run` }),
    col<ObjUseRow>("write_q", "Write queries", (r) => r.write_q, { num: true }),
    col<ObjUseRow>("readers", "Readers", (r) => r.readers, { num: true, help: "Distinct users in the window" }),
    
  ];
  return (
    <DataTable key={`${d.tab}|${d.days}`} columns={cols} rows={[]} sort={SORT[d.tab]} csv={`object_activity_${d.tab}_${d.days}d.csv`}
      empty={d.tab === "unused" ? "Everything here was used in this window." : "Nothing here: change the filters."}
      server={{ path: "objuse", params: { view: c.view, tab: d.tab, days: String(d.days), type: d.type || null, scope: d.scope || null, each: d.each ? "1" : null } }} />
  );
}
