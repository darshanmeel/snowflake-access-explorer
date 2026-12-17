// Column lineage and Table lineage: one or more tables or views as a table-level diagram (ACCESS_HISTORY and
// OBJECT_DEPENDENCIES, server.collineage_page). Column lineage also ticks up to 10 columns: each a numbered colour, its
// dots on every table it flows through, and its hops as a table with the whole path. Table lineage is the same page
// without the columns.
import { useEffect, useMemo, useState } from "react";
import { get, useApi } from "../api/client";
import type { ColHopRow, ColLineagePage, LinObject, Loop, Graph as G, ListItem, Page } from "../api/types";
import { ActiveTag, PatternTag, bridge, levelsOf, withinLevels, Card, DataTable, EmptyState, Fold, foldLanes, Graph, keepPath, LineageLegend, LineModeLegend, LineModePick, nameMatch, paint, SERIES, type LineMode, type NameMode } from "../components";
import { useApp } from "../ctx";
import { col, Load, Pick, PickFirst, Tog } from "./common";
import { runWords } from "../components/Graph";
import { HELP } from "./help";
import { BeforeDrop, PathCell2, UsedOnly } from "./Object";

const list = (v: string | undefined) => (v ?? "").split(",").filter(Boolean);
const short = (id: string) => id.split(".").slice(-2).join(".");
const dot = (k: number) => <span className="ae-dot" style={{ background: SERIES[(k - 1) % SERIES.length] }}>{k}</span>;
type Hop = ColHopRow & { k: number; pick: string };

export const TableLineagePageView = () => <Lineages tables />;
export const ColLineagePageView = () => <Lineages />;

function Lineages({ tables = false }: { tables?: boolean }) {
  const c = useApp();
  const page: Page = tables ? "tablelineage" : "collineage";
  const names = list(c.params.names ?? c.params.name);
  const s = useApi<ColLineagePage>(names.length ? "collineage" : null, { view: c.view, names: names.join(","), cols: tables ? undefined : c.params.cols, between: c.params.between, tables: tables ? "1" : undefined, act: c.params.act, runs: c.params.runs });
  const add = (v: string) => !names.includes(v) && c.nav(page, { names: [...names, v].join(","), ...(c.params.cols && !tables ? { cols: c.params.cols } : {}) });
  // a column picked from the search: its table added (up to 5) and the column ticked (up to 10)
  const addCols = (ids: string[]) => {
    const ts = [...names], cs = list(c.params.cols);
    for (const id of ids) {
      const t = id.slice(0, id.lastIndexOf("."));
      if (!ts.includes(t)) { if (ts.length >= 5) continue; ts.push(t); }
      if (!cs.includes(id) && cs.length < 10) cs.push(id);
    }
    c.nav("collineage", { names: ts.join(","), ...(cs.length ? { cols: cs.join(",") } : {}) });
  };
  const [bulk, setBulk] = useState("");
  const [scope, setScope] = useState(""); // the column search: only this database, schema or table
  const tickAll = () => bulk.trim() && get<{ items: ListItem[] }>("list", { what: "columns", q: bulk.trim(), limit: "10", view: c.view, scope: scope || undefined }).then((r) => addCols(r.items.map((i) => i.id)));
  return (
    <>
      <div className="ae-headrow">
        <div className="ae-h1 ae-h1-pick">{tables ? "Table lineage" : "Column lineage"}
          {!names.length && <Pick label="Table or view" value="" width={340} what="objects" params={{ lineage: "1" }} onPick={add} />}
        </div>
      </div>
      {!tables && <Fold label="Find a column in any table" on={!names.length}>
        <div className="ae-colfind">
          <Pick label="Only in a database, schema or table" value={scope} width={300} what="databases,objects" onPick={(v) => setScope(v)} />
          {scope && <button type="button" className="ae-chip ae-chip-plain" onClick={() => setScope("")} aria-label="Clear the scope">{scope} ×</button>}
          {scope.split(".").length === 3 && !names.includes(scope) && names.length < 5 && <button type="button" className="ae-btn" onClick={() => add(scope)}>+ Add this table</button>}
          <Pick label="A column: its name, or table and name (it adds its table and ticks it)" value="" width={380} what="columns" params={{ scope: scope || undefined }} onPick={(v) => addCols([v])} />
          <label className="ae-field"><span>Tick every column named (up to 10)</span>
            <span className="ae-inline"><input className="ae-input" type="search" placeholder="e.g. email" value={bulk} onChange={(e) => setBulk(e.target.value)} onKeyDown={(e) => e.key === "Enter" && tickAll()} />
              <button type="button" className="ae-btn" disabled={!bulk.trim()} onClick={() => void tickAll()}>Tick them</button></span></label>
        </div>
      </Fold>}
      {!names.length ? <PickFirst what="a table or view" of="lineage" onPick={add} /> : <Load s={s}>{(d) => <Body d={d} tables={tables} page={page} />}</Load>}
    </>
  );
}

function Body({ d, tables, page }: { d: ColLineagePage; tables: boolean; page: Page }) {
  const c = useApp();
  const ticked = tables ? [] : list(c.params.cols);
  const [only, setOnly] = useState<number | null>(null); // one ticked column's path only
  const [all, setAll] = useState(false);
  const [types, setTypes] = useState<string[]>([]); // object types to show, none: every type
  const [db, setDb] = useState("");
  const [sc, setSc] = useState(""); // DB.SCHEMA
  const [mode, setMode] = useState<boolean | null>(null); // apart picked tables: a graph each (true) or one; null: the default
  const [lines, setLines] = useState<LineMode>(""); // colour lines by kind, last run or how often
  const [pat, setPat] = useState("");
  const [patMode, setPatMode] = useState<NameMode>("contains");
  const [hide, setHide] = useState(false);
  const [adding, setAdding] = useState(false); // the Picked bar's table picker is open
  const [common, setCommon] = useState(false);
  const [onlyCols, setOnlyCols] = useState(true); // columns ticked: only the tables they flow through (default), else the whole lineage
  const [draft, setDraft] = useState<string[] | null>(null); // ticks not shown yet: the graph reloads only on Show
  useEffect(() => setDraft(null), [c.params.cols]);
  const [levels, setLevels] = useState<number | null | undefined>(undefined); // steps each way; null: all; undefined: the default // columns ticked: only the tables they flow through, else the whole lineage // only what 2 or more picked tables share, and the lines joining it to them
  const setCols = (xs: string[]) => { setOnly(null); c.set({ cols: xs.length ? xs.join(",") : null }); };
  const drop = (o: string) => c.set({ names: d.names.filter((x) => x !== o).join(",") || null, cols: ticked.filter((x) => !x.startsWith(o + ".")).join(",") || null });
  const ty = (n: { type: string | null }) => (n.type ?? "unknown").toLowerCase();
  const scopeOf = (id: string) => id.split(".").slice(0, 2).join(".");
  const base = d.picks.length && !onlyCols && d.whole ? d.whole : d.graph;
  const most = levelsOf(base);
  const lv = levels === undefined ? (d.picks.length ? null : 1) : levels; // ticked columns: their whole path; else 1 level
  const objs = useMemo(() => (base?.nodes ?? []).filter((n) => n.kind === "object" && !n.pick), [base]);
  const typeN = useMemo(() => {
    const m = new Map<string, number>();
    for (const n of objs) m.set(ty(n), (m.get(ty(n)) ?? 0) + 1);
    return [...m].sort((a, b) => b[1] - a[1]);
  }, [objs]);
  const dbs = [...new Set(objs.map((n) => n.id.split(".")[0]))].sort();
  const scs = [...new Set(objs.filter((n) => !db || n.id.split(".")[0] === db).map((n) => scopeOf(n.id)))].sort();
  const filtered = !!(types.length || pat.trim() || db || sc);
  const [shown, path] = useMemo<[G | null, Set<string> | undefined]>(() => {
    let g = base;
    if (!g) return [g, undefined];
    g = withinLevels(g, lv);
    if (only != null) {
      const nodes = g.nodes.filter((n) => n.dots?.includes(only));
      const ids = new Set(nodes.map((n) => n.id));
      g = { ...g, nodes, edges: g.edges.filter((e) => ids.has(e.source) && ids.has(e.target) && e.ks?.includes(only)) };
    }
    if (common) g = sharedOnly(g);
    if (!filtered) return [g, undefined];
    const { keep, path: p } = keepPath(g, new Set(g.nodes.filter((n) => n.pick).map((n) => n.id)), (n) => (!types.length || types.includes(ty(n)))
      && nameMatch(n.id, pat, patMode) && (!db || n.id.split(".")[0] === db) && (!sc || scopeOf(n.id) === sc));
    if (hide) return [bridge(g, new Set([...keep].filter((x) => !p.has(x)))), undefined];
    return [{ ...g, nodes: g.nodes.filter((n) => keep.has(n.id)), edges: g.edges.filter((e) => keep.has(e.source) && keep.has(e.target)) }, p];
  }, [d.graph, only, types, pat, patMode, hide, db, sc, filtered, common, base, lv]);
  const anyShared = [d.graph, ...d.graphs.map((x) => x.graph)].some((x) => x?.nodes.some((n) => n.shared));
  const folded = useMemo(() => (shown ? foldLanes(shown) : null), [shown]);
  if (d.reason && !d.tables.length) return <EmptyState title="No lineage">{d.reason}</EmptyState>;
  const g = all ? shown : folded;
  const apart = d.graphs.length > 1 && (mode ?? d.apart);
  const boxes = !!folded && !!shown && folded.nodes.length < shown.nodes.length;
  const one = new Set(d.picks.map((p) => p.id.slice(0, p.id.lastIndexOf(".")))).size === 1; // every ticked column from one table
  const colName = (id: string) => (one ? id.split(".").pop()! : short(id));
  // a ticked column no write filled from another: computed in the load (a key, a constant, a CASE), or a view's column
  const noSrc = new Set(d.picks.filter((p) => !d.rows.some((r) => r.k === p.k && r.way === "in")).map((p) => p.k));
  const isView = (id: string) => /VIEW$/.test(d.tables.find((t) => id.startsWith(t.name + "."))?.type ?? "");
  const obj = (n: string) => <button type="button" className="ae-link ae-mono ae-wrap" onClick={() => c.nav(page, { names: n })}>{n}</button>;
  const open = (params: Record<string, string>) => c.nav(page, tables ? { names: params.names } : params);
  return (
    <>
      {d.reason && <p className="ae-warn-word">Column lineage not read: {d.reason}</p>}
      <BeforeDrop sql={d.check_sql} many={d.names.length > 1} log={d.log_sql} />
      <section className="ae-relbar" aria-label="The picked tables and how they depend on each other">
        <b>Picked · {d.names.length}</b>
        {d.names.map((n) => <span key={n} className="ae-pickchip ae-mono" title={n}>{short(n)}{d.names.length > 1 && <button type="button" className="ae-link" aria-label={`Remove ${n}`} onClick={() => drop(n)}>×</button>}</span>)}
        {d.names.length < d.max_tables && (adding
          ? <Pick label={`Add a table or view (${d.names.length} of ${d.max_tables})`} value="" width={340} what="objects" params={{ lineage: "1" }}
              onPick={(v) => { setAdding(false); if (!d.names.includes(v)) c.nav(page, { names: [...d.names, v].join(","), ...(ticked.length ? { cols: ticked.join(",") } : {}) }); }} />
          : <button type="button" className="ae-btn" onClick={() => setAdding(true)}>+ Add a table or view</button>)}
        {d.names.length > 1 && (d.relations.length ? d.relations.map((r) => <span key={`${r.src}>${r.dst}`} className="ae-mono">{short(r.src)} → {short(r.dst)} <span className="ae-muted">({r.steps === 1 ? "direct" : `through ${r.steps - 1} object${r.steps > 2 ? "s" : ""}`})</span></span>)
          : <span className="ae-muted">None feeds another: {d.common.length ? `their lineages share ${d.common.length} object${d.common.length > 1 ? "s" : ""}` : "their lineages do not meet"}.</span>)}
        {d.between && <button type="button" className="ae-btn" aria-pressed={d.between.shown} onClick={() => c.set({ between: d.between!.shown ? "0" : "1" })}>{d.between.shown ? `Fold the ${d.between.n} between` : `Show the ${d.between.n} between`}</button>}
      </section>
      {!tables && <Fold key={d.names.join(",")} label={`Columns to follow · ${ticked.length} of ${d.max_cols} ticked`}
        on={d.names.some((n) => !ticked.some((x) => x.startsWith(n + ".")))}>
        <div className="ae-coltables">
          {d.tables.map((t) => <Columns key={t.name} t={t} ticked={draft ?? ticked} max={d.max_cols} setCols={setDraft} />)}
        </div>
        <div className="ae-coltools">
          <button type="button" className="ae-btn ae-btn-primary" disabled={!draft || draft.join(",") === ticked.join(",")} onClick={() => draft && setCols(draft)}>
            Show these columns{draft ? ` (${draft.length})` : ""}</button>
          {draft && draft.join(",") !== ticked.join(",") && <><button type="button" className="ae-btn" onClick={() => setDraft(null)}>Undo changes</button>
            <span className="ae-muted ae-small">Tick as many as you need, then show them: the graph reloads once.</span></>}
        </div>
      </Fold>}
      {d.graphs.length > 1 && <Card title={`Shared by the picked tables: ${d.common.length}`}
        sub="They are not on each other's chain, so each can have its own graph; these objects are in both lineages, at a level from each."
        right={<span className="ae-inline">{apart && anyShared && <ShowPick common={common} setCommon={setCommon} />}<button type="button" className="ae-btn" aria-pressed={!apart} onClick={() => setMode(!apart)}>{apart ? "Show as one graph" : "A graph each"}</button></span>}>
        {d.common.length ? <DataTable csv="shared_lineage.csv" rows={d.common} limit={15} columns={[
          col("o", "Object", (x: ColLineagePage["common"][number]) => x.object, { wrap: "wrap", render: (x: ColLineagePage["common"][number]) => obj(x.object) }),
          col("t", "Type", (x: ColLineagePage["common"][number]) => (x.type ?? "").toLowerCase(), { wrap: "nowrap" }),
          col("f", "Last load", (x: ColLineagePage["common"][number]) => x.fresh?.last ?? (x.fresh?.age === "files" ? "reads files" : "none seen"), { wrap: "nowrap" }),
          ...d.graphs.map((p, i) => col(`l${i}`, `Level from ${short(p.name)}`, (x: ColLineagePage["common"][number]) => {
            const v = x.levels[i]?.level;
            return v == null ? "" : v > 0 ? `+${v}` : String(v);
          }, { wrap: "nowrap" }))]} /> : <p className="ae-muted">Nothing in common: their lineages do not meet.</p>}
      </Card>}
      {apart && d.graphs.map((p) => <Card key={p.name} title={`Lineage of ${p.name}`} sub={`${p.graph.nodes.length} objects`}>
        <Graph graph={foldLanes(common ? sharedOnly(p.graph) : p.graph)} theme={c.theme} legend={false} onNodeClick={(n) => n.action?.kind === "page" && open(n.action.params as Record<string, string>)} />
        <LineageLegend graph={p.graph} theme={c.theme} />
      </Card>)}
      {!apart && (g ? <Card help={HELP["collineage.graph"]} title={d.picks.length ? (only != null ? `Column ${only}: where it comes from and where it goes` : "Where the ticked columns come from and go") : tables ? "Lineage of the picked tables" : "Table lineage of the picked tables"}
        sub={`last ${d.days} days${g === folded && boxes ? " · crowded levels in schema boxes" : ""}${d.picks.length ? " · a numbered dot per ticked column, on every table it flows through" : tables ? "" : " · tick columns above to follow them"}`}
        right={(boxes || all) ? <button type="button" className="ae-btn" aria-pressed={all} onClick={() => setAll(!all)}>{all ? "Schema boxes" : "Open all"}</button> : undefined}>
        {d.picks.length > 0 && <div className="ae-colpicks" role="group" aria-label="Ticked columns: click one to show only its path">
          {d.picks.map((p) => (
            <button key={p.id} type="button" className={`ae-colpick${only === p.k ? " on" : ""}`} aria-pressed={only === p.k} onClick={() => setOnly(only === p.k ? null : p.k)} title={`${p.id}: click to show only its path`}>
              {dot(p.k)}<span className="ae-mono">{colName(p.id)}</span>{p.mark === "sensitive" && <span className="ae-otag ae-sens-tag">S</span>}{p.mark === "maybe" && <span className="ae-otag ae-maybe-tag">M</span>}
              {noSrc.has(p.k) && <span className="ae-muted ae-small" title={isView(p.id) ? "A view's column: ACCESS_HISTORY does not record which base column it comes from; its base tables are drawn at table level" : "No write filled it from another column in the window: computed in the load (a key, a constant, a CASE), or loaded from outside"}>· no source seen</span>}
            </button>))}
          {only != null && <button type="button" className="ae-link" onClick={() => setOnly(null)}>every ticked column</button>}
        </div>}
        {noSrc.size > 0 && <p className="ae-muted ae-small">"No source seen": no write filled the column from another one in the last {d.days} days. Usually it is computed in the load (a generated key, a constant, a CASE), or it is a view's column, whose base column ACCESS_HISTORY does not record; a view's base tables are drawn at table level, without numbers.</p>}
        <Fold label={`Filters and display${filtered ? " · filtered" : ""}`} on={filtered || types.length > 0}>
        <div className="ae-colfind">
          {d.picks.length > 0 && d.whole && <label className="ae-field"><span>Tables</span><select className="ae-input" value={onlyCols ? "cols" : ""} onChange={(e) => setOnlyCols(e.target.value === "cols")}>
            <option value="">every table in their lineage</option><option value="cols">only where the ticked columns go</option></select></label>}
          {most > 1 && <LevelPick value={lv} most={most} onPick={setLevels} />}
          {anyShared && <ShowPick common={common} setCommon={setCommon} />}
          <LineModePick value={lines} onPick={setLines} />
          <ReadPick value={d.act ?? ""} onPick={(v) => c.set({ act: v || null }, { stay: true })} />
          <Tog label="Show procedures and tasks as boxes" on={!!d.runs} onPick={(v) => c.set({ runs: v ? "1" : null }, { stay: true })}
            help="A copy a procedure or task ran goes source → procedure or task → target, in a Run by lane" />
          <label className="ae-field"><span>Database</span><select className="ae-input" value={db} onChange={(e) => { setDb(e.target.value); setSc(""); }}>
            <option value="">Any database</option>{dbs.map((x) => <option key={x} value={x}>{x}</option>)}</select></label>
          <label className="ae-field"><span>Schema</span><select className="ae-input" value={sc} onChange={(e) => setSc(e.target.value)}>
            <option value="">Any schema</option>{scs.map((x) => <option key={x} value={x}>{x}</option>)}</select></label>
          <label className="ae-field"><span>Name (comma-separated)</span>
            <span className="ae-inline"><input className="ae-input" type="search" placeholder="e.g. stg_, tmp_" value={pat} onChange={(e) => setPat(e.target.value)} />
              <select className="ae-input" aria-label="How a name matches" value={patMode} onChange={(e) => setPatMode(e.target.value as NameMode)}>
                <option value="contains">contains</option><option value="starts">starts with</option><option value="ends">ends with</option><option value="regex">regex</option></select></span></label>
          {filtered && <label className="ae-field"><span>Others</span><select className="ae-input" value={hide ? "hide" : "fade"} onChange={(e) => setHide(e.target.value === "hide")}>
            <option value="fade">fade them</option><option value="hide">hide them, bridge the gaps</option></select></label>}
          {filtered && <button type="button" className="ae-chip ae-chip-plain" onClick={() => { setTypes([]); setPat(""); setDb(""); setSc(""); }}>Clear ×</button>}
        </div>
        {typeN.length > 1 && <fieldset className="ae-checks"><legend>Object types (none ticked: every type)</legend>
          {typeN.map(([k, n]) => <label key={k}><input type="checkbox" checked={types.includes(k)} onChange={() => setTypes(types.includes(k) ? types.filter((x) => x !== k) : [...types, k])} />{k} <span className="ae-muted">{n}</span></label>)}
          {types.length > 0 && <button type="button" className="ae-link" onClick={() => setTypes([])}>untick all</button>}
        </fieldset>}
        </Fold>
        {d.act && <p className="ae-muted ae-small">Faded: {d.act === "active" ? "not read" : "read"} in the last 6 months. They stay so the chains stay whole; the objects table below lists only the matches.</p>}
        <Graph graph={paint(g, lines)} theme={c.theme} legend={false} fade={path} onNodeClick={(n) => n.action?.kind === "page" && (n.kind === "fold" ? c.set({ between: "1" }) : open(n.action.params as Record<string, string>))} />
        <LevelNote value={lv} most={most} onAll={() => setLevels(null)} />
        <LoopNote loops={d.loops ?? []} />
        <LineModeLegend mode={lines} theme={c.theme} />
        <LineageLegend graph={g} theme={c.theme} />
        <p className="ae-muted ae-small">A box is a table or view; click one to add it to the picked tables.{d.picks.length ? " A line in one colour carries one ticked column; several colours side by side, several columns." : ""}</p>
        <UsedOnly days={d.days} columns={d.picks.length > 0} />
      </Card> : <EmptyState title={d.picks.length ? "No hop for the ticked columns" : "No lineage for these tables"}>Nothing was copied or read through a view in the last {d.days} days.</EmptyState>)}
      {!apart && <Loops loops={d.loops ?? []} />}
      {!apart && g && tables && (d.objects?.length ?? 0) > 0 && <Card title={`Objects in the lineage · ${d.objects!.length}`}
        sub={`Each object once, at its fewest steps from a picked table; the path runs the way the data flows${d.act ? ` · only those ${d.act === "active" ? "" : "not "}read in the last 6 months` : ""}`}>
        <DataTable csv="lineage_objects.csv" rows={d.objects!} limit={25} columns={[
          col("o", "Object", (r: LinObject) => r.object, { wrap: "wrap", render: (r: LinObject) => obj(r.object) }),
          col("t", "Type", (r: LinObject) => (r.type ?? "").toLowerCase(), { wrap: "nowrap" }),
          col("w", "Way", (r: LinObject) => r.way, { wrap: "nowrap", render: (r: LinObject) => <span className={r.way === "upstream" ? "ae-way-up" : "ae-way-down"}>{r.way === "upstream" ? "← upstream" : "downstream →"}</span> }),
          col("s", "Steps", (r: LinObject) => r.steps, { wrap: "nowrap" }),
          col("h", "How (last hop)", (r: LinObject) => r.how + (r.loop ? " · in a loop" : ""), { wrap: "nowrap",
            render: (r: LinObject) => <>{r.how}{r.loop && <span className="ae-loop" title="It is part of a cycle: it feeds something that feeds it back"> ↺ in a loop</span>}</> }),
          col("l", "Last load", (r: LinObject) => r.last ?? (r.fresh?.age === "files" ? "reads files" : "none seen"), { wrap: "nowrap",
            render: (r: LinObject) => <span title={r.fresh?.age}>{r.last ?? (r.fresh?.age === "files" ? "reads files" : "none seen")}{r.fresh && r.last ? <span className="ae-muted"> · {r.fresh.age}</span> : null}</span> }),
          col("f", "Loaded", (r: LinObject) => r.freq ?? "", { wrap: "nowrap" }),
          col("a", "Read in 6 months", (r: LinObject) => r.active?.text ?? "", { wrap: "nowrap", render: (r: LinObject) => r.active ? <ActiveTag a={r.active} /> : null }),
          col("pt", "Files or writes", (r: LinObject) => r.pattern?.text ?? "", { wrap: "nowrap", render: (r: LinObject) => r.pattern ? <PatternTag p={r.pattern} /> : null }),
          col("rb", "Run by", (r: LinObject) => (r.runs ?? []).join("; ") || (r.link ? r.link.toLowerCase().replace("_", " ") : ""), { wrap: "wrap",
            render: (r: LinObject) => r.runs?.length ? <span title={r.runs.join("\n")}>{runWords(r.runs)}</span> : r.link ? <span className="ae-muted">{LINK_WORD[r.link]}</span> : null }),
          col("p", "Path", (r: LinObject) => r.path.join(" > "), { wrap: "wrap", render: (r: LinObject) => <PathCell2 path={r.path} /> }),
        ]} />
      </Card>}
      {!tables && d.rows.length > 0 && <Hops rows={d.rows.filter((r) => only == null || r.k === only)} colName={colName} page={page} />}
    </>
  );
}

/** The ticked columns hop by hop: one row per hop, with the whole chain from where the data starts to where it ends. */
function Hops({ rows, colName, page }: { rows: Hop[]; colName: (id: string) => string; page: Page }) {
  const c = useApp();
  const chip = (id: string, here: boolean) => {
    const field = /\.\$\d+$/.test(id);
    return <button type="button" className={`ae-pchip${here ? " ae-pchip-functional" : ""}`} title={field ? `${id}: a field of the staged file (its position)` : id}
      onClick={() => c.nav(page, { names: id.slice(0, id.lastIndexOf(".")) })}>{short(id)}</button>;
  };
  return (
    <Card title="The ticked columns, hop by hop"
      sub="One row per hop of a ticked column: step 1 is next to it, step 2 one further, and so on. The path is the whole chain, where the data starts first; the ticked column is highlighted. $1, $2: fields of a staged file, by position.">
      <DataTable csv="column_lineage.csv" rows={rows} limit={25} columns={[
        col("k", "#", (r: Hop) => r.k, { wrap: "nowrap", render: (r: Hop) => dot(r.k) }),
        col("p", "Ticked column", (r: Hop) => colName(r.pick), { wrap: "nowrap", render: (r: Hop) => <span className="ae-mono">{colName(r.pick)}</span> }),
        col("w", "Way", (r: Hop) => (r.way === "in" ? "comes from" : "goes to"), { wrap: "nowrap", render: (r: Hop) =>
          <span className={r.way === "in" ? "ae-way-up" : "ae-way-down"}>{r.way === "in" ? "← comes from" : "→ goes to"}</span> }),
        col("n", "Steps", (r: Hop) => r.level, { wrap: "nowrap" }),
        col("t", "Path (data flows left to right)", (r: Hop) => (r.path ?? []).join(" > "), { wrap: "wrap", render: (r: Hop) => (
          <span className="ae-pathchips">{(r.path ?? []).map((x, i) => <span key={x + i}>{i > 0 && <span className="ae-sep" aria-hidden>›</span>}{chip(x, x === r.pick)}</span>)}
            {r.how === "READ" && <span className="ae-muted ae-small"> (the view reads it)</span>}</span>) }),
        col("h", "How", (r: Hop) => (r.how === "COPY" ? "copied by a write" : r.how === "DEFINED" ? "view built on it (column not recorded)" : "read through a view"), { wrap: "nowrap" }),
        col("l", "Last", (r: Hop) => r.last, { wrap: "nowrap" })]} />
    </Card>
  );
}

/** One picked table: its columns with a hop (and sensitive ones), to tick; ticking adds DB.SCHEMA.TABLE.COLUMN to cols. */
function Columns({ t, ticked, max, setCols }: { t: ColLineagePage["tables"][number]; ticked: string[]; max: number; setCols: (xs: string[]) => void }) {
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
        <span className="ae-muted ae-small">{(t.type ?? "").toLowerCase()} · {t.columns.length} columns, {hop.length} with lineage{t.fresh?.last ? ` · last load ${t.fresh.last}` : t.fresh?.age === "files" ? " · reads files" : ""}</span>
      </header>
      {t.columns.length > 8 && <input className="ae-input" type="search" placeholder="filter its columns" value={f} onChange={(e) => setF(e.target.value)} aria-label={`Filter the columns of ${t.name}`} />}
      <div className="ae-checks ae-colchecks">
        {shown.map((c) => {
          const on = ticked.includes(id(c.name));
          const k = ticked.indexOf(id(c.name)) + 1;
          return (
            <label key={c.name} title={`${c.up} hop(s) in, ${c.down} out`} className={!c.up && !c.down ? "ae-muted" : undefined}>
              <input type="checkbox" checked={on} disabled={!on && full} onChange={() => flip(c.name)} />
              {on && dot(k)}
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
      </div>
    </section>
  );
}

/** Only the boxes 2 or more picked tables share, the picked ones, and what lies on the lines joining them. */
function sharedOnly(g: G): G {
  const { keep } = keepPath(g, new Set(g.nodes.filter((n) => n.pick).map((n) => n.id)), (n) => (n.shared ?? 0) >= 2);
  return { ...g, nodes: g.nodes.filter((n) => keep.has(n.id)), edges: g.edges.filter((e) => keep.has(e.source) && keep.has(e.target)) };
}

const LINK_WORD = { STAGE_LOCATION: "reads the stage's files", PIPE_SOURCE: "pipe on the stage", PIPE_TARGET: "loaded by a pipe" } as const;

/** Read in the last 6 months (USE_DAYS): every object, only those read, only those not read. The server applies it. */
export function ReadPick({ value, onPick }: { value: string; onPick: (v: string) => void }) {
  return <label className="ae-field"><span>Read in 6 months</span><select className="ae-input" value={value} onChange={(e) => onPick(e.target.value)}>
    <option value="">any</option><option value="active">read (active)</option><option value="inactive">not read (inactive)</option></select></label>;
}

function ShowPick({ common, setCommon }: { common: boolean; setCommon: (v: boolean) => void }) {
  return <label className="ae-field"><span>Show</span><select className="ae-input" value={common ? "shared" : ""} onChange={(e) => setCommon(e.target.value === "shared")}>
    <option value="">everything</option><option value="shared">only what they share</option></select></label>;
}

/** Steps each way from the picked objects: 1, 2, 3 or every level. */
export function LevelPick({ value, most, onPick }: { value: number | null; most: number; onPick: (v: number | null) => void }) {
  return <label className="ae-field"><span>Levels each way</span><select className="ae-input" value={value ?? "all"} onChange={(e) => onPick(e.target.value === "all" ? null : Number(e.target.value))}>
    {[1, 2, 3].filter((n) => n < most).map((n) => <option key={n} value={n}>{n}</option>)}<option value="all">all ({most})</option></select></label>;
}

/** Under a lineage graph cut by Levels each way: how many levels show, and a click for every level. */
export function LevelNote({ value, most, onAll }: { value: number | null; most: number; onAll: () => void }) {
  if (value == null || value >= most) return null;
  return <p className="ae-muted ae-small">Showing {value} of {most} levels each way: objects further away are hidden.{" "}
    <button type="button" className="ae-link" onClick={onAll}>Show all {most} levels</button></p>;
}

/** Under a lineage graph: one line saying loops exist; the Loops section below lists them. */
export function LoopNote({ loops }: { loops: Loop[] }) {
  if (!loops.length) return null;
  return <p className="ae-small"><span className="ae-loop">↺ {loops.length} {loops.length === 1 ? "line closes" : "lines close"} a loop</span>
    <span className="ae-muted"> (marked ↺ on the graph): see Loops below.</span></p>;
}

/** The lines that close a cycle, each with the whole loop, in their own section. The walks stop at them. */
export function Loops({ loops }: { loops: Loop[] }) {
  const s = (n: string) => n.split(".").slice(-2).join(".");
  if (!loops.length) return null;
  return <Card help={HELP["collineage.loops"]} title={`Loops · ${loops.length}`} sub="Data comes back to an object it came from. Each walk stops at the closing line, so nothing repeats forever">
    <DataTable csv="lineage_loops.csv" rows={loops} limit={10} columns={[
      col("l", "Closing line", (x: Loop) => `${x.src} > ${x.dst}`, { wrap: "wrap", render: (x: Loop) => <span className="ae-mono">{s(x.src)} → {s(x.dst)}</span> }),
      col("h", "How", (x: Loop) => x.how, { wrap: "nowrap" }),
      col("t", "Last", (x: Loop) => x.last ?? "", { wrap: "nowrap" }),
      col("n", "Objects in the loop", (x: Loop) => x.path.length - 1, { wrap: "nowrap" }),
      col("p", "The loop", (x: Loop) => x.path.join(" > "), { wrap: "wrap", render: (x: Loop) => <PathCell2 path={x.path} /> }),
    ]} />
  </Card>;
}
