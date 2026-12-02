// Column lineage: one table or view's columns as a diagram, each followed to its first source and its last use
// (ACCESS_HISTORY, server.collineage_page), with the same rows as a table under it.
import { useMemo, useState } from "react";
import { useApi } from "../api/client";
import type { ColLineagePage, ColHopRow } from "../api/types";
import { Card, DataTable, EmptyState, foldLanes, Graph, LineageLegend } from "../components";
import { useApp } from "../ctx";
import { col, Load, Pick, PickFirst, Sel } from "./common";
import { HELP } from "./help";
import { UsedOnly } from "./Object";

export function ColLineagePageView() {
  const c = useApp();
  const name = c.params.name ?? "";
  const s = useApi<ColLineagePage>(name ? "collineage" : null, { view: c.view, name, col: c.params.col });
  return (
    <>
      <div className="ae-headrow">
        <div className="ae-h1 ae-h1-pick">Column lineage of
          <Pick label="Table or view" value={name} width={360} what="objects" onPick={(v) => c.nav("collineage", { name: v })} />
          {s.data && s.data.columns.length > 0 && <Sel label="Column" value={c.params.col ?? ""} onPick={(v) => c.set({ col: v || null })}
            options={[["", "Every column"], ...s.data.columns.map((x): [string, string] => [x, x])]} />}
        </div>
      </div>
      {!name ? <PickFirst what="a table or view" /> : <Load s={s}>{(d) => <Body d={d} />}</Load>}
    </>
  );
}

function Body({ d }: { d: ColLineagePage }) {
  const c = useApp();
  const [all, setAll] = useState(false);
  const folded = useMemo(() => (d.graph ? foldLanes(d.graph, undefined, "column") : null), [d.graph]);
  if (d.reason && !d.rows.length) return <EmptyState title="No column lineage">{d.reason}</EmptyState>;
  if (!d.graph) return <><EmptyState title="No column lineage for it">No column of it was copied, or read through a view, in the last {d.days} days.</EmptyState><UsedOnly days={d.days} columns /></>;
  const g = all ? d.graph : folded!;
  const boxes = folded!.nodes.length < d.graph.nodes.length;
  const obj = (n: string, k: string | null) => <><button type="button" className="ae-link ae-mono ae-wrap" onClick={() => c.nav("collineage", { name: n, ...(k ? { col: k } : {}) })}>{n}</button>{k && <span className="ae-mono">.{k}</span>}</>;
  return (
    <>
      <Card help={HELP["collineage.graph"]} title={d.col ? `${d.col}: where it comes from and where it goes` : "Every column with a hop"}
        sub={`${d.graph.nodes.length} columns · last ${d.days} days${boxes && !all ? " · crowded levels folded per object" : ""}`}
        right={(boxes || all) ? <button type="button" className="ae-btn" aria-pressed={all} onClick={() => setAll(!all)}>{all ? "Fold per object" : "Open all"}</button> : undefined}>
        <Graph graph={g} theme={c.theme} legend={false} onNodeClick={(n) => n.action?.kind === "page" && c.nav("collineage", n.action.params)} />
        <LineageLegend graph={g} theme={c.theme} />
        <p className="ae-muted ae-small">Blue line: a write copied the column. Dashed: a query read it through the view. A box is a column (DB.SCHEMA.TABLE.COLUMN), or the view that reads it.</p>
        <UsedOnly days={d.days} columns />
      </Card>
      <Card title="The same, as a table">
        <DataTable csv={`${d.name.split(".").pop()}_column_lineage.csv`} rows={d.rows} limit={25} columns={[
          col("s", "Column here", (r: ColHopRow) => r.start ?? "(read through it)", { wrap: "nowrap" }),
          col("w", "Way", (r: ColHopRow) => (r.way === "in" ? "source" : "use"), { wrap: "nowrap" }),
          col("n", "Step", (r: ColHopRow) => r.level, { wrap: "nowrap" }),
          col("c", "Column", (r: ColHopRow) => `${r.at}.${r.column ?? ""}`, { wrap: "wrap", render: (r: ColHopRow) => obj(r.at, r.column) }),
          col("d", "", (r: ColHopRow) => (r.way === "in" ? "from" : "to"), { wrap: "nowrap" }),
          col("o", "Other column", (r: ColHopRow) => `${r.other}.${r.other_column ?? ""}`, { wrap: "wrap", render: (r: ColHopRow) =>
            !r.other_column ? <>{obj(r.other, null)} <span className="ae-muted">reads it</span></> : obj(r.other, r.other_column) }),
          col("h", "How", (r: ColHopRow) => (r.how === "COPY" ? "copied by a write" : "read through a view"), { wrap: "nowrap" }),
          col("l", "Last", (r: ColHopRow) => r.last, { wrap: "nowrap" })]} />
      </Card>
    </>
  );
}
