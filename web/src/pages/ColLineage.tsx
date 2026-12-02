// Column lineage: one or more tables or views, up to 10 ticked columns followed to their first source and last use
// (ACCESS_HISTORY, server.collineage_page). The diagram is a box per table; a ticked column is a numbered colour, its
// dots on every table it flows through. Nothing ticked: the tables' lineage. The rows as a table under it.
import { useMemo, useState } from "react";
import { get, useApi } from "../api/client";
import type { ColHopRow, ColLineagePage, Graph as G, ListItem } from "../api/types";
import { bridge, Card, DataTable, EmptyState, foldLanes, Graph, keepPath, LineageLegend, LineModeLegend, LineModePick, nameMatch, paint, SERIES, type LineMode, type NameMode } from "../components";
import { useApp } from "../ctx";
import { col, Load, Pick, PickFirst } from "./common";
import { HELP } from "./help";
import { BeforeDrop, UsedOnly } from "./Object";

const list = (v: string | undefined) => (v ?? "").split(",").filter(Boolean);
const short = (id: string) => id.split(".").slice(-2).join(".");

export function ColLineagePageView() {
  const c = useApp();
  const names = list(c.params.names ?? c.params.name);
  const s = useApi<ColLineagePage>(names.length ? "collineage" : null, { view: c.view, names: names.join(","), cols: c.params.cols });
  const add = (v: string) => !names.includes(v) && c.nav("collineage", { names: [...names, v].join(","), ...(c.params.cols ? { cols: c.params.cols } : {}) });
  // a column picked from the search: its table added (up to 5) and the column ticked (up to 10)
  const addCols = (ids: string[]) => {
    const ts = [...names], cs = (c.params.cols ?? "").split(",").filter(Boolean);
    for (const id of ids) {
      const t = id.slice(0, id.lastIndexOf("."));
      if (!ts.includes(t)) { if (ts.length >= 5) continue; ts.push(t); }
      if (!cs.includes(id) && cs.length < 10) cs.push(id);
    }
    c.nav("collineage", { names: ts.join(","), ...(cs.length ? { cols: cs.join(",") } : {}) });
  };
  const [bulk, setBulk] = useState("");
  const tickAll = () => bulk.trim() && get<{ items: ListItem[] }>("list", { what: "columns", q: bulk.trim(), limit: "10", view: c.view }).then((r) => addCols(r.items.map((i) => i.id)));
  return (
    <>
      <div className="ae-headrow">
        <div className="ae-h1 ae-h1-pick">Column lineage{names.length < 5 && <Pick label={names.length ? "Add a table or view" : "Table or view"} value="" width={340} what="objects" params={{ lineage: "1" }} onPick={add} />}</div>
      </div>
      <div className="ae-colfind">
        <Pick label="Or find a column (any table)" value="" width={360} what="columns" onPick={(v) => addCols([v])} />
        <label className="ae-field"><span>Tick every column named (up to 10)</span>
          <span className="ae-inline"><input className="ae-input" type="search" placeholder="e.g. email" value={bulk} onChange={(e) => setBulk(e.target.value)} onKeyDown={(e) => e.key === "Enter" && tickAll()} />
            <button type="button" className="ae-btn" disabled={!bulk.trim()} onClick={() => void tickAll()}>Tick them</button></span></label>
      </div>
      {!names.length ? <PickFirst what="a table or view" /> : <Load s={s}>{(d) => <Body d={d} />}</Load>}
    </>
  );
}

function Body({ d }: { d: ColLineagePage }) {
  const c = useApp();
  const ticked = list(c.params.cols);
  const [only, setOnly] = useState<number | null>(null); // one ticked column's path only
  const [all, setAll] = useState(false);
  const [types, setTypes] = useState<string[]>([]); // object types to show, none: every type
  const [mode, setMode] = useState<boolean | null>(null); // apart picked tables: a graph each (true) or one; null: the default
  const [lines, setLines] = useState<LineMode>(""); // colour lines by kind, last run or how often
  const [pat, setPat] = useState("");
  const [patMode, setPatMode] = useState<NameMode>("contains");
  const [hide, setHide] = useState(false);
  const setCols = (xs: string[]) => { setOnly(null); c.set({ cols: xs.length ? xs.join(",") : null }); };
  const drop = (o: string) => c.set({ names: d.names.filter((x) => x !== o).join(",") || null, cols: ticked.filter((x) => !x.startsWith(o + ".")).join(",") || null });
  const ty = (n: { type: string | null }) => (n.type ?? "unknown").toLowerCase();
  const typeN = useMemo(() => {
    const m = new Map<string, number>();
    for (const n of d.graph?.nodes ?? []) if (!n.pick) m.set(ty(n), (m.get(ty(n)) ?? 0) + 1);
    return [...m].sort((a, b) => b[1] - a[1]);
  }, [d.graph]);
  const [shown, path] = useMemo<[G | null, Set<string> | undefined]>(() => {
    let g = d.graph;
    if (!g) return [g, undefined];
    if (only != null) {
      const nodes = g.nodes.filter((n) => n.dots?.includes(only));
      const ids = new Set(nodes.map((n) => n.id));
      g = { ...g, nodes, edges: g.edges.filter((e) => ids.has(e.source) && ids.has(e.target) && e.ks?.includes(only)) };
    }
    if (!types.length && !pat.trim()) return [g, undefined];
    const { keep, path: p } = keepPath(g, new Set(g.nodes.filter((n) => n.pick).map((n) => n.id)),
      (n) => (!types.length || types.includes(ty(n))) && nameMatch(n.id, pat, patMode));
    if (hide) return [bridge(g, new Set([...keep].filter((x) => !p.has(x)))), undefined];
    return [{ ...g, nodes: g.nodes.filter((n) => keep.has(n.id)), edges: g.edges.filter((e) => keep.has(e.source) && keep.has(e.target)) }, p];
  }, [d.graph, only, types, pat, patMode, hide]);
  const folded = useMemo(() => (shown ? foldLanes(shown) : null), [shown]);
  if (d.reason && !d.tables.length) return <EmptyState title="No column lineage">{d.reason}</EmptyState>;
  const g = all ? shown : folded;
  const apart = d.graphs.length > 1 && (mode ?? d.apart);
  const boxes = !!folded && !!shown && folded.nodes.length < shown.nodes.length;
  const obj = (n: string, k: string | null) => <><button type="button" className="ae-link ae-mono ae-wrap" onClick={() => c.nav("collineage", { names: n })}>{n}</button>{k && <span className="ae-mono">.{k}</span>}</>;
  const dot = (k: number) => <span className="ae-dot" style={{ background: SERIES[(k - 1) % SERIES.length] }}>{k}</span>;
  return (
    <>
      {d.reason && <p className="ae-warn-word">Column lineage not read: {d.reason}</p>}
      <BeforeDrop sql={d.check_sql} many={d.names.length > 1} log={d.log_sql} />
      <div className="ae-coltables">
        {d.tables.map((t) => <Columns key={t.name} t={t} ticked={ticked} max={d.max_cols} setCols={setCols} onDrop={d.names.length > 1 ? () => drop(t.name) : undefined} />)}
      </div>
      {d.picks.length > 0 && <div className="ae-colpicks" role="group" aria-label="Ticked columns: click one to show only its path">
        {d.picks.map((p) => (
          <button key={p.id} type="button" className={`ae-colpick${only === p.k ? " on" : ""}`} aria-pressed={only === p.k} onClick={() => setOnly(only === p.k ? null : p.k)} title={p.id}>
            {dot(p.k)}<span className="ae-mono">{short(p.id)}</span>{p.mark === "sensitive" && <span className="ae-otag ae-sens-tag">Sensitive</span>}{p.mark === "maybe" && <span className="ae-otag ae-maybe-tag">Maybe sensitive</span>}
          </button>))}
        {only != null && <button type="button" className="ae-link" onClick={() => setOnly(null)}>show every ticked column</button>}
      </div>}
      {d.names.length > 1 && <section className="ae-relbar" aria-label="How the picked tables depend on each other">
        <b>Picked · {d.names.length}</b>
        {d.relations.length ? d.relations.map((r) => <span key={`${r.src}>${r.dst}`} className="ae-mono">{short(r.src)} → {short(r.dst)} <span className="ae-muted">({r.steps === 1 ? "direct" : `through ${r.steps - 1} object${r.steps > 2 ? "s" : ""}`})</span></span>)
          : <span className="ae-muted">None of them feeds another: {d.common.length ? `their lineages share ${d.common.length} object${d.common.length > 1 ? "s" : ""}` : "their lineages do not meet"}.</span>}
        {d.between && <button type="button" className="ae-btn" aria-pressed={d.between.shown} onClick={() => c.set({ between: d.between!.shown ? "0" : "1" })}>{d.between.shown ? `Fold the ${d.between.n} between` : `Show the ${d.between.n} between`}</button>}
      </section>}
      {d.graphs.length > 1 && <Card title={`Shared by the picked tables: ${d.common.length}`}
        sub="They are not on each other's chain, so each has its own graph below; these objects are in both lineages, at a level from each."
        right={<button type="button" className="ae-btn" aria-pressed={!apart} onClick={() => setMode(!apart)}>{apart ? "Show as one graph" : "A graph each"}</button>}>
        {d.common.length ? <DataTable csv="shared_lineage.csv" rows={d.common} limit={15} columns={[
          col("o", "Object", (x: ColLineagePage["common"][number]) => x.object, { wrap: "wrap", render: (x: ColLineagePage["common"][number]) => obj(x.object, null) }),
          col("t", "Type", (x: ColLineagePage["common"][number]) => (x.type ?? "").toLowerCase(), { wrap: "nowrap" }),
          col("f", "Last load", (x: ColLineagePage["common"][number]) => x.fresh?.last ?? "none seen", { wrap: "nowrap" }),
          ...d.graphs.map((p, i) => col(`l${i}`, `Level from ${short(p.name)}`, (x: ColLineagePage["common"][number]) => {
            const v = x.levels[i]?.level;
            return v == null ? "" : v > 0 ? `+${v}` : String(v);
          }, { wrap: "nowrap" }))]} /> : <p className="ae-muted">Nothing in common: their lineages do not meet.</p>}
      </Card>}
      {apart && d.graphs.map((p) => <Card key={p.name} title={`Lineage of ${p.name}`} sub={`${p.graph.nodes.length} objects`}>
        <Graph graph={foldLanes(p.graph)} theme={c.theme} legend={false} onNodeClick={(n) => n.action?.kind === "page" && c.nav("collineage", n.action.params)} />
        <LineageLegend graph={p.graph} theme={c.theme} />
      </Card>)}
      {!apart && (g ? <Card help={HELP["collineage.graph"]} title={d.picks.length ? (only != null ? `Column ${only}: where it comes from and where it goes` : "Where the ticked columns come from and go") : "Table lineage of the picked tables"}
        sub={`${g === folded && boxes ? "crowded levels in schema boxes · " : ""}last ${d.days} days · ${d.picks.length ? "a number per ticked column, on every table it flows through" : "tick columns above to follow them"}`}
        right={(boxes || all) ? <button type="button" className="ae-btn" aria-pressed={all} onClick={() => setAll(!all)}>{all ? "Schema boxes" : "Open all"}</button> : undefined}>
        {typeN.length > 1 && <fieldset className="ae-checks"><legend>Object types (none ticked: every type)</legend>
          {typeN.map(([k, n]) => <label key={k}><input type="checkbox" checked={types.includes(k)} onChange={() => setTypes(types.includes(k) ? types.filter((x) => x !== k) : [...types, k])} />{k} <span className="ae-muted">{n}</span></label>)}
          {types.length > 0 && <button type="button" className="ae-link" onClick={() => setTypes([])}>untick all</button>}
        </fieldset>}
        <div className="ae-colfind">
          <LineModePick value={lines} onPick={setLines} />
          <label className="ae-field"><span>Name (comma-separated)</span>
            <span className="ae-inline"><input className="ae-input" type="search" placeholder="e.g. stg_, tmp_" value={pat} onChange={(e) => setPat(e.target.value)} />
              <select className="ae-input" aria-label="How a name matches" value={patMode} onChange={(e) => setPatMode(e.target.value as NameMode)}>
                <option value="contains">contains</option><option value="starts">starts with</option><option value="ends">ends with</option><option value="regex">regex</option></select></span></label>
          {(types.length > 0 || pat.trim()) && <label className="ae-field"><span>Others</span><select className="ae-input" value={hide ? "hide" : "fade"} onChange={(e) => setHide(e.target.value === "hide")}>
            <option value="fade">fade them</option><option value="hide">hide them, bridge the gaps</option></select></label>}
        </div>
        <Graph graph={paint(g, lines)} theme={c.theme} legend={false} fade={path} onNodeClick={(n) => n.action?.kind === "page" && (n.kind === "fold" ? c.set({ between: "1" }) : c.nav("collineage", n.action.params))} />
        <LineModeLegend mode={lines} theme={c.theme} />
        <LineageLegend graph={g} theme={c.theme} />
        <p className="ae-muted ae-small">A box is a table or view; click one to add it to the picked tables. A line in one colour carries one ticked column; grey lines carry several.</p>
        <UsedOnly days={d.days} columns={d.picks.length > 0} />
      </Card> : <EmptyState title={d.picks.length ? "No hop for the ticked columns" : "No lineage for these tables"}>Nothing was copied or read through a view in the last {d.days} days.</EmptyState>)}
      {d.rows.length > 0 && <Card title="The ticked columns, hop by hop">
        <DataTable csv="column_lineage.csv" rows={d.rows.filter((r) => only == null || r.k === only)} limit={25} columns={[
          col("k", "#", (r: ColHopRow & { k: number }) => r.k, { wrap: "nowrap", render: (r: ColHopRow & { k: number }) => dot(r.k) }),
          col("p", "Ticked column", (r: ColHopRow & { pick: string }) => short(r.pick), { wrap: "nowrap" }),
          col("w", "Way", (r: ColHopRow) => (r.way === "in" ? "source" : "use"), { wrap: "nowrap" }),
          col("n", "Step", (r: ColHopRow) => r.level, { wrap: "nowrap" }),
          col("c", "Column", (r: ColHopRow) => `${r.at}.${r.column ?? ""}`, { wrap: "wrap", render: (r: ColHopRow) => obj(r.at, r.column) }),
          col("d", "", (r: ColHopRow) => (r.way === "in" ? "from" : "to"), { wrap: "nowrap" }),
          col("o", "Other column", (r: ColHopRow) => `${r.other}.${r.other_column ?? ""}`, { wrap: "wrap", render: (r: ColHopRow) =>
            !r.other_column ? <>{obj(r.other, null)} <span className="ae-muted">reads it</span></> : obj(r.other, r.other_column) }),
          col("h", "How", (r: ColHopRow) => (r.how === "COPY" ? "copied by a write" : "read through a view"), { wrap: "nowrap" }),
          col("l", "Last", (r: ColHopRow) => r.last, { wrap: "nowrap" })]} />
      </Card>}
    </>
  );
}

/** One picked table: its columns with a hop (and sensitive ones), to tick; ticking adds DB.SCHEMA.TABLE.COLUMN to cols. */
function Columns({ t, ticked, max, setCols, onDrop }: { t: ColLineagePage["tables"][number]; ticked: string[]; max: number; setCols: (xs: string[]) => void; onDrop?: () => void }) {
  const [f, setF] = useState("");
  const id = (c: string) => `${t.name}.${c}`;
  const hop = t.columns.filter((c) => c.up || c.down);
  const shown = t.columns.filter((c) => !f || c.name.toLowerCase().includes(f.toLowerCase()));
  const full = ticked.length >= max;
  const flip = (c: string) => setCols(ticked.includes(id(c)) ? ticked.filter((x) => x !== id(c)) : full ? ticked : [...ticked, id(c)]);
  return (
    <section className="ae-coltable">
      <header>
        <span className="ae-mono ae-wrap"><b>{t.name}</b></span>
        <span className="ae-muted ae-small">{(t.type ?? "").toLowerCase()} · {t.columns.length} columns, {hop.length} with lineage{t.fresh?.last ? ` · last load ${t.fresh.last}` : ""}</span>
        {onDrop && <button type="button" className="ae-link" onClick={onDrop} aria-label={`Remove ${t.name}`}>remove</button>}
      </header>
      {t.columns.length > 8 && <input className="ae-input" type="search" placeholder="filter its columns" value={f} onChange={(e) => setF(e.target.value)} aria-label={`Filter the columns of ${t.name}`} />}
      <div className="ae-checks ae-colchecks">
        {shown.map((c) => {
          const on = ticked.includes(id(c.name));
          const k = ticked.indexOf(id(c.name)) + 1;
          return (
            <label key={c.name} title={`${c.up} hop(s) in, ${c.down} out`} className={!c.up && !c.down ? "ae-muted" : undefined}>
              <input type="checkbox" checked={on} disabled={!on && full} onChange={() => flip(c.name)} />
              {on && <span className="ae-dot" style={{ background: SERIES[(k - 1) % SERIES.length] }}>{k}</span>}
              <span className="ae-mono">{c.name}</span>
              <span className="ae-muted ae-small">↑{c.up} ↓{c.down}</span>
              {c.mark === "sensitive" && <span className="ae-otag ae-sens-tag">Sensitive</span>}
              {c.mark === "maybe" && <span className="ae-otag ae-maybe-tag">Maybe</span>}
            </label>);
        })}
        {!t.columns.length && <span className="ae-muted">No column of it has a hop in this data.</span>}
      </div>
      <div className="ae-coltools">
        <button type="button" className="ae-btn" disabled={!hop.length || full} onClick={() => setCols([...ticked, ...hop.map((c) => id(c.name)).filter((x) => !ticked.includes(x))].slice(0, max))}>Tick all with lineage</button>
        <button type="button" className="ae-btn" disabled={!ticked.some((x) => x.startsWith(t.name + "."))} onClick={() => setCols(ticked.filter((x) => !x.startsWith(t.name + ".")))}>Untick all</button>
        <span className="ae-muted ae-small">{ticked.length} of {max} ticked (all tables)</span>
      </div>
    </section>
  );
}
