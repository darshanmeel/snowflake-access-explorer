// Loads to look at: loads and writes off their usual pattern in the last days (access.load_alerts), failures first.
// Home names the first few; the Activity log lists them all. Each opens the object's Files and loads.
import { useApi } from "../api/client";
import type { HomePage, LoadAlert, LoadsPage } from "../api/types";
import { Card, DataTable, EmptyState, PatternTag } from "../components";
import { useApp } from "../ctx";
import { col, Load } from "./common";
import { HELP } from "./help";

const fmt = (n: number) => n.toLocaleString("en-US");
const FLAG: [keyof LoadAlert["flags"], string][] = [["failed", "failed"], ["missed", "missed"], ["late", "late"], ["shifted", "early"], ["volume", "odd volume"]];
const flags = (r: LoadAlert) => FLAG.filter(([k]) => r.flags[k]).map(([k, w]) => `${w} ${r.flags[k]}d`).join(" · ");

/** One load chain, one row: a pipe, its stage and the table it fills break the same way (the same pattern text and
 * days off), so they are one incident; the chain lists its members, the table first. */
export function chains(rows: LoadAlert[]): (LoadAlert & { also: string[] })[] {
  const by = new Map<string, LoadAlert[]>();
  for (const r of rows) {
    const k = `${r.state}|${r.text.split(" · ").slice(1).join(" · ")}|${JSON.stringify(r.flags)}`;
    by.set(k, [...(by.get(k) ?? []), r]);
  }
  const rank = (r: LoadAlert) => (r.kind.includes("TABLE") ? 0 : r.kind === "PIPE" ? 1 : 2);
  return [...by.values()].map((xs) => { const ys = [...xs].sort((a, b) => rank(a) - rank(b)); return { ...ys[0], also: ys.slice(1).map((x) => x.object) }; });
}

function useOpen() {
  const c = useApp();
  return (o: string) => c.nav("object", { name: o, show: "activity", asub: "files" });
}

export function HomeLoads({ l }: { l: NonNullable<HomePage["loads"]> }) {
  const c = useApp();
  const open = useOpen();
  return (
    <Card help={HELP["home.loads"]} title={<>Loads to look at <b className={`ae-hc-n${l.failed ? " ae-tone-bad" : l.total ? " ae-tone-warn" : ""}`}>{fmt(l.total)}</b></>}
      sub={`Off their usual pattern in the last ${l.days} days`}
      right={l.total > l.top.length && <button type="button" className="ae-link" onClick={() => c.nav("activity", { asub: "loads" })}>All {fmt(l.total)} →</button>}>
      {!l.total ? <p className="ae-muted">Every load and write ran as usual.</p> : <>
        <ul className="ae-points">
          <li className={l.failed ? "ae-bad" : ""}><b>{fmt(l.failed)}</b> failing</li>
          <li><b>{fmt(l.missed)}</b> missed a day</li>
          {l.other > 0 && <li><b>{fmt(l.other)}</b> late, early or odd volume</li>}
        </ul>
        <ul className="ae-linelist">
          {chains(l.top).map((r) => <li key={r.object}><span><button type="button" className="ae-link ae-mono" title={r.object} onClick={() => open(r.object)}>{r.object.split(".").slice(-2).join(".")}</button>
            {r.also.length > 0 && <span className="ae-muted ae-small" title={r.also.join(", ")}> + its {r.also.length === 1 ? "feed" : `${r.also.length} feeds`}</span>}</span>
            <PatternTag p={{ state: r.state, label: r.label, text: `${r.label}: ${r.text}` }} /></li>)}
        </ul>
      </>}
    </Card>
  );
}

type Chain = LoadAlert & { also: string[] };

export function LoadsList() {
  const c = useApp();
  const open = useOpen();
  const s = useApi<LoadsPage>("activity", { view: c.view, part: "loads" });
  return (
    <Load s={s} wait="Checking every load against its usual pattern">{(d) => !d.rows.length
      ? <Card><EmptyState title="Nothing to look at" art="clear">{d.available ? `Every load and write ran as usual in the last ${d.days} days.` : d.reason}</EmptyState></Card>
      : <Card help={HELP["all.loads"]} title={`${fmt(chains(d.rows).length)} loads off their usual pattern (${fmt(d.rows.length)} objects)`} sub={`Last ${d.days} days · failures first, then missed days`}>
        <DataTable csv="loads_to_look_at.csv" rows={chains(d.rows)} filter limit={50} columns={[
          col("object", "Object", (r: Chain) => [r.object, ...r.also].join(" "), { wrap: "wrap", render: (r: Chain) => <><button type="button" className="ae-link ae-mono" onClick={() => open(r.object)}>{r.object}</button>
            {r.also.length > 0 && <div className="ae-muted ae-small">same break: {r.also.map((x) => <button key={x} type="button" className="ae-link ae-mono" onClick={() => open(x)}>{x.split(".").pop()} </button>)}</div>}</> }),
          col("kind", "Type", (r: LoadAlert) => r.kind.toLowerCase()),
          col("flags", "What is off", (r: LoadAlert) => flags(r), { render: (r: LoadAlert) => <span className={r.state === "bad" ? "ae-bad" : ""}>{flags(r)}</span> }),
          col("usual", "Usually", (r: LoadAlert) => r.text.split(" · ").slice(0, 2).join(" · "), { wrap: "wrap", render: (r: LoadAlert) => <span title={`${r.label}: ${r.text}`}>{r.label}: {r.text.split(" · ").slice(0, 2).join(" · ")}</span> }),
          col("last", "Last load", (r: LoadAlert) => r.last ?? "", { wrap: "nowrap", render: (r: LoadAlert) => r.last?.slice(0, 16) ?? "–" }),
        ]} />
      </Card>}</Load>
  );
}
