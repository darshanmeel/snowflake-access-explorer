// Screen 16, where sensitive data flows: people -> the role they were granted -> sensitive object. Box height and
// line width = people. A click follows one box (sel= in the URL; the server answers its links and people in follow);
// the default is the dormant or disabled people.
import { download, useApi } from "../api/client";
import type { FlowNode, FlowPage, FlowRole } from "../api/types";
import { Rows, Banner, Card, DataTable, Fold, NameList, StackBar, Tabs, Waiting } from "../components";
import { useCsv } from "../components/table";
import { apiParams, useApp } from "../ctx";
import { col, Head, Load } from "./common";
import { PagedTable } from "./paged";
import { PolicyNote } from "./Sensitive";
import { linkKey } from "./signoff";
import { HELP } from "./help";

const W = 190, COLX = [0, 330, 660], TOP = 28, GAP = 12, MIN = 44, NAMES = 5; // NAMES: a sample under the graph, the CSV has everyone
const TONE: Record<string, string> = { active: "var(--ae-accent)", risky: "var(--ae-warn_ink)", admin: "var(--ae-lvl_admin_bg)", service: "var(--ae-line_strong)" };
const few = (xs: string[]) => (xs.length > 5 ? `${xs.length} columns` : xs.join(", "));
const plural = (n: number, w: string, m = `${w}s`) => `${n} ${n === 1 ? w : m}`;

export function FlowPageView() {
  const c = useApp();
  const s = useApi<FlowPage>("flow", apiParams(c));
  return (
    <>
      <Head title="Where sensitive data flows" quiet sub="People → granted role → sensitive object." />
      <Load s={s}>{(d) => d.state !== "ok"
        ? <Banner tone="info" title="Nothing to show" lines={[d.state === "mine" ? "The flow needs the shared snapshot: it is about everyone." : "No object carries a sensitive tag."]} />
        : <Flow d={d} />}</Load>
    </>
  );
}

function sub(n: FlowNode, col: number, off: boolean): string {
  if (col === 0 || n.kind === "fold") return plural(n.count, "person", "people");
  if (col === 1) return n.kind === "admin" ? `${plural(n.count, "person", "people")} · through admin roles` : plural(n.count, "person", "people");
  if (off) return `${n.ns} · masking unknown`;
  if (n.unmasked?.length) return `${few(n.unmasked)} unmasked`;
  if (n.masked?.length) return `${few(n.masked)} masked`;
  return n.row_policies?.length ? `${n.ns} · rows by ${n.row_policies.map((p) => p.split(".").pop()).join(", ")}` : `${n.ns} · whole object`;
}

/** Tables first: on a big account the drawing has thousands of boxes and lines, so it opens only on a click. */
function Flow({ d }: { d: FlowPage }) {
  const c = useApp();
  const show = c.params.show === "graph" || c.params.show === "objects" ? c.params.show : "roles";
  return (
    <>
      <PolicyNote />
      <Tabs nav active={show} onChange={(k) => c.set({ show: k === "roles" ? null : k })} tabs={[
        { key: "roles", label: "Roles" }, { key: "objects", label: "Objects" }, { key: "graph", label: "Graph" }]} />
      {show === "objects" ? <Objects d={d} /> : show === "roles" ? <Roles d={d} /> : d.follow ? <Body d={d} /> : <Waiting />}
    </>
  );
}

type Obj = FlowNode;
type Role = FlowRole;

function Objects({ d }: { d: FlowPage }) {
  const c = useApp();
  const objs = d.objects.filter((n) => n.kind !== "fold");
  const off = c.meta.sources.policies === "UNAVAILABLE";
  const LABEL: Record<string, string> = { active: "Active people", risky: "Dormant or disabled", admin: "Admin", service: "Service" };
  return (
    <>
      <Card help={HELP["flow.people"]} title="People who reach sensitive data" sub="Each person once, in their main group; disabled and service users included (Sensitive data counts enabled persons only)">
        <StackBar parts={d.groups.map((g) => ({ key: g.id, label: LABEL[g.id] ?? g.label, value: g.count, cls: g.id === "risky" ? "medium" : g.id === "admin" ? "high" : "low" }))} />
      </Card>
      <Card help={HELP["flow.objects"]} title="Sensitive objects" sub="People who can read each one, the roles they come through, and what is masked">
        <DataTable csv="sensitive_objects.csv" rows={objs} rowTone={(r) => (r.unmasked?.length && !off ? "bad" : null)} onRowClick={(r) => c.nav("object", { name: r.id })}
          columns={[col("o", "Object", (r: Obj) => r.id, { wrap: "wrap" }), col("p", "People", (r: Obj) => r.count, { num: true }),
            col("r", "Through roles", (r: Obj) => r.roles ?? 0, { num: true }),
            col("u", "Unmasked columns", (r: Obj) => (off ? "unknown: policies not read" : (r.unmasked ?? []).join(", ")), { wrap: "wrap", render: (r: Obj) => (off ? "unknown: policies not read" : <Rows key={r.id} items={r.unmasked ?? []} bad />) }), col("m", "Masked columns", (r: Obj) => (r.masked ?? []).join(", "), { wrap: "wrap", render: (r: Obj) => <Rows key={r.id} items={r.masked ?? []} /> }),
            col("w", "Rows", (r: Obj) => (r.row_policies?.length ? `by ${r.row_policies.map((x) => x.split(".").pop()).join(", ")}` : "whole object"))]} />
      </Card>
    </>
  );
}

function Roles({ d }: { d: FlowPage }) {
  const c = useApp();
  const all = d.groups.reduce((n, g) => n + g.count, 0), idle = d.groups.find((g) => g.id === "risky")?.count ?? 0;
  const first = d.roles_offset ? [] : [...d.roles_all].sort((x, y) => y.count - x.count).slice(0, 10), top = first.find((r) => r.kind !== "admin") ?? first[0];
  const most = Math.max(1, ...first.map((r) => r.count));
  return (
    <>
    {top && <p className="ae-answer"><span className="ae-mono">{top.id}</span> brings in {top.count.toLocaleString("en-US")} of the {all.toLocaleString("en-US")} readers</p>}
    {first.length > 0 && <Card help={HELP["flow.idle"]} title={(top?.idle ?? 0) > 0 ? `${top.idle!.toLocaleString("en-US")} of those ${top.count.toLocaleString("en-US")} are inactive` : `${idle.toLocaleString("en-US")} of the ${all.toLocaleString("en-US")} are inactive`}>
      <div className="ae-hbars">{first.map((r) => (
        <div key={r.id} className="ae-hbar ae-flowbar"><button type="button" className="ae-link ae-area-name ae-mono" title={r.id} disabled={r.kind === "admin"} onClick={() => c.nav("access", { role: r.id })}>{r.id}</button>
          <span className="ae-area-track" style={{ width: `${(100 * r.count) / most}%` }}>{(r.idle ?? 0) > 0 && <span style={{ flex: r.idle, background: "#C0001A" }} />}{r.count > (r.idle ?? 0) && <span style={{ flex: r.count - (r.idle ?? 0), background: r.kind === "admin" ? "var(--ae-lvl_admin_bg)" : "var(--ae-accent)" }} />}</span>
          <span className="ae-flowbar-n">{plural(r.count, "person", "people")}{(r.idle ?? 0) > 0 && <b className="ae-bad">, {r.idle} inactive</b>} → {plural(r.objects, "object")}</span></div>))}</div>
      {d.roles_total > first.length && <p className="ae-muted">The {first.length} with the most people of {d.roles_total.toLocaleString("en-US")}; a person can come in through several.</p>}
    </Card>}
    <div className="ae-bar-legend"><span><span className="ae-dot2" style={{ background: "#C0001A" }} />Inactive</span><span><span className="ae-dot2" style={{ background: "var(--ae-accent)" }} />Active or service</span><span><span className="ae-dot2 ae-lvl-admin" />Admin</span></div>
    <Fold label="All of them as a table"><Card help={HELP["flow.roles"]} title={`Roles that lead there · ${d.roles_total}`} sub="Every role people were granted that reaches sensitive data, the people holding it and the sensitive objects it reaches; most people first">
      <PagedTable path="flow" at="e_offset" total={d.roles_total} offset={d.roles_offset} pick={(x: FlowPage) => x.roles_all} csv="sensitive_roles.csv"
        rows={d.roles_all} onRowClick={(r: Role) => r.kind !== "admin" && c.nav("access", { role: r.id })}
        columns={[col("r", "Role", (r: Role) => r.id, { wrap: "wrap" }), col("k", "Kind", (r: Role) => r.kind),
          col("p", "People", (r: Role) => r.count, { num: true }), col("o", "Sensitive objects", (r: Role) => r.objects, { num: true })]} />
    </Card></Fold>
    </>
  );
}

function Body({ d }: { d: FlowPage }) {
  const c = useApp();
  const f = d.follow!, sel = f.sel, lit = f.lit && new Set(f.lit);
  const cols = [d.groups, d.roles, d.objects];
  const most = Math.max(...cols.map((xs) => xs.reduce((s, n) => s + n.count, 0)));
  const unit = Math.min(9, 520 / Math.max(most, 1)); // the tallest column about 520 px however many people
  const pos = new Map<string, { x: number; y: number; h: number; col: number; n: FlowNode }>();
  const ys = cols.map((xs, i) => xs.reduce((y, n) => { const h = Math.max(MIN, n.count * unit); pos.set(n.id, { x: COLX[i], y, h, col: i, n }); return y + h + GAP; }, TOP));
  const gh = Math.max(...ys) + 8, gw = COLX[2] + W;
  const picked = sel ? pos.get(sel) : undefined;
  const off = c.meta.sources.policies === "UNAVAILABLE", csvOn = useCsv();
  const open = (n: FlowNode, col: number) => (col === 2 ? c.nav("object", { name: n.id }) : c.nav("access", { role: n.id }));
  return (
    <Card>
      <div className="ae-flow-head">
        <b>{f.headline}</b>
        <button type="button" className="ae-btn" disabled={!sel} onClick={() => c.set({ sel: "none" })}>Show everyone</button>
      </div>
      <div className="ae-flow-wrap">
        <div className="ae-flow" style={{ width: gw, height: gh }}>
          {["People", "Through role", "Sensitive object"].map((t, i) => <span key={t} className="ae-flow-col" style={{ left: COLX[i] }}>{t}</span>)}
          <svg width={gw} height={gh} viewBox={`0 0 ${gw} ${gh}`} aria-hidden className="ae-flow-svg">
            {d.links.map((l) => {
              const a = pos.get(l.source), b = pos.get(l.target);
              if (!a || !b) return null;
              const k = linkKey(l.source, l.target), n = sel ? f.width[k] ?? 0 : l.count;
              const x1 = a.x + W, y1 = a.y + a.h / 2, x2 = b.x, y2 = b.y + b.h / 2, mx = (x1 + x2) / 2;
              const tone = TONE[a.col === 0 ? l.source : f.tone[k] ?? "active"] ?? TONE.active;
              return <path key={k} d={`M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`} fill="none" stroke={tone}
                strokeWidth={Math.max(1.5, Math.min((n || l.count) * unit, 40))} opacity={n ? 0.5 : 0.07}><title>{`${l.source} → ${l.target}: ${plural(n || l.count, "person", "people")}`}</title></path>;
            })}
          </svg>
          {[...pos.values()].map(({ x, y, h, col, n }) => {
            const kind = col === 0 ? `ae-fn-${n.id}` : col === 1 ? (n.kind === "admin" ? "ae-fn-admin" : "ae-fn-role") : "ae-fn-obj";
            const dim = lit && !lit.has(n.id);
            return (
              <button key={n.id} type="button" aria-pressed={sel === n.id} className={`ae-fnode ${kind}${sel === n.id ? " on" : ""}${dim ? " dim" : ""}`}
                style={{ left: x, top: y, width: W, height: h }} title={`${n.id}\n${plural(n.count, "person", "people")}`} onClick={() => c.set({ sel: sel === n.id ? "none" : n.id })}>
                <span className="ae-fnode-l">{n.label}</span>
                <span className={`ae-fnode-s${col === 2 && n.unmasked?.length && !off ? " bad" : ""}`}>{sub(n, col, off)}</span>
              </button>
            );
          })}
        </div>
      </div>
      <div className="ae-bar-legend ae-flow-legend">
        {([["active", "Active people"], ["risky", "Dormant or disabled"], ["admin", "Admin"], ["service", "Service"]] as const).map(([k, l]) => (
          <span key={k}><span className="ae-flow-key" style={{ background: TONE[k] }} />{l}</span>))}
        <span className="ae-bad">Red text = columns with no masking</span>
        <span className="ae-muted">Click a box to follow it</span>
      </div>
      {picked && (
        <div className="ae-flow-detail">
          <div><b className="ae-mono">{picked.n.label}</b> <span className="ae-muted">{plural(f.count, "person", "people")}, disabled and service users included</span></div>
          <NameList items={f.users.slice(0, NAMES)} total={f.count} onOpen={(u) => c.nav("access", { user: u })} />
          <div className="ae-row0">
            {picked.n.kind === "fold" && <button type="button" className="ae-btn" onClick={() => c.set({ show: null })}>List them in the tables</button>}
            {((picked.col === 2 && picked.n.kind !== "fold") || (picked.col === 1 && picked.n.kind !== "admin" && picked.n.kind !== "fold")) &&
              <button type="button" className="ae-btn" onClick={() => open(picked.n, picked.col)}>{picked.col === 2 ? "Who can read it" : "Open the role"}</button>}
            <button type="button" className="ae-btn" onClick={() => c.nav("review", { show: "grid", ...(picked.n.id === "risky" ? { stale: "1" } : {}) })}>Review these people</button>
            {csvOn && <button type="button" className="ae-btn" onClick={() => download("flow.csv", { ...apiParams(c), sel: picked.n.id }, "sensitive_flow_people.csv")}>CSV of all {plural(f.count, "person", "people")}</button>}
          </div>
        </div>
      )}
    </Card>
  );
}
