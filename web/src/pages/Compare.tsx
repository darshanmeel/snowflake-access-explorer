// Screen 9: Compare two people or roles. One differences view: only A / only B / both reach (different or the same),
// differences first, and the changes that make B match A or remove A's extras (text only, What if to simulate).
import { useApi } from "../api/client";
import type { CompareRow, CompareSide, ComparePage } from "../api/types";
import { AccessPill, Banner, Card, CodeOutput, EmptyState, FilterChips, Overlap, Pager, Tabs, type Change } from "../components";
import { apiParams, useApp, useOpen } from "../ctx";
import { Load, Pick, PickFirst, Sel } from "./common";
import { whatIfOf } from "./screens";
import { subjects } from "./See";
import { whatIf } from "./Whatif";
import { HELP } from "./help";

const PILL: Record<string, string> = { only_a: "Only A", only_b: "Only B", different: "Different", same: "Same" };

export function ComparePageView() {
  const c = useApp();
  const none = c.view !== "mine" && !c.params.a;  // shared: nobody picked yet
  const s = useApi<ComparePage>(none ? null : "compare", { ...apiParams(c), plan: null, tab: null });
  const d = s.data;
  const what = subjects(c.view === "mine");
  return (
    <>
      <div className="ae-h1 ae-h1-pick ae-cmp-head">
        Compare
        <span className="ae-cmp-a"><Pick label="A · the one to copy" value={d?.a.id ?? c.params.a ?? ""} what={what} onPick={(v) => c.set({ a: v })} width={200} /></span>
        with
        <span className="ae-cmp-b"><Pick label="B · the one to change" value={d?.b.id ?? c.params.b ?? ""} what={what} onPick={(v) => c.set({ b: v })} width={200} /></span>
        on
        <Sel label="Scope" value={d?.scope ?? "sensitive"} onPick={(v) => c.set({ scope: v })}
          options={[["sensitive", "sensitive data"], ["all", "everything"], ["db", "one database"]]} />
        {d && <button type="button" className="ae-btn ae-cmp-swap" title="Swap A and B" onClick={() => c.set({ a: d.b.id, b: d.a.id, plan: null, f: null, c_offset: null })}>⇄ Swap</button>}
        {d?.scope === "db" && <Pick label="Database" value={d.db} what="databases" onPick={(v) => c.set({ db: v })} width={200} />}
      </div>
      {none ? <PickFirst what="who to compare (A)" /> : <Load s={s}>{(x) => <Body d={x} />}</Load>}
    </>
  );
}

/** The answer first: what B lacks of A, and the reverse. */
export function compareLine(n: ComparePage["counts"], a: string, b: string): string {
  if (!n.only_a && !n.only_b && !n.different) return `${a} and ${b} reach the same ${n.same.toLocaleString("en-US")} object${n.same === 1 ? "" : "s"} with the same access`;
  const objs = (x: number) => `${x.toLocaleString("en-US")} object${x === 1 ? "" : "s"}`;
  const diff = n.different ? `, with different access on ${objs(n.different)}` : "";
  if (!n.only_a) return `${b} reaches all that ${a} does${n.only_b ? `, and ${objs(n.only_b)} more` : ""}${diff}`;
  if (!n.only_b) return `${a} reaches all that ${b} does, and ${objs(n.only_a)} more${diff}`;
  return `${a} alone reaches ${objs(n.only_a)}, ${b} alone ${n.only_b.toLocaleString("en-US")}${diff}`;
}

function Body({ d }: { d: ComparePage }) {
  const c = useApp();
  const n = d.counts;
  // `tab`, not `show`: redirect() strips show on compare (old links)
  const plans = d.equal_match.length + d.trim.length, any = plans + d.extras.length; // no Plan tab with nothing to plan
  const tab = any && (c.params.tab === "plan" || planOf(c.params.plan)) ? "plan" : "diff"; // an old ?plan= link opens the Plan tab
  return (
    <>
      <p className="ae-answer">{compareLine(n, d.a.name, d.b.name)}</p>
      {d.scope === "sensitive" && !d.sensitive && <Banner tone="info" title="No sensitive objects known" lines={["Pick everything or one database as the scope."]} />}
      <Tabs nav active={tab} onChange={(k) => c.set(k === "plan" ? { tab: "plan" } : { tab: null, plan: null })} tabs={[
        { key: "diff", label: "Differences", count: n.only_a + n.only_b + n.different },
        ...(any ? [{ key: "plan", label: "Make them equal" }] : [])]} />
      {tab === "plan" ? <><Plans d={d} /><PlanText d={d} /></> : <>
        <div className="ae-cmp-sum">
          <Overlap a={d.a.name} b={d.b.name} onlyA={n.only_a} onlyB={n.only_b} different={n.different} same={n.same} />
          <ul className="ae-cmp-read">
            <li><b>{n.only_a.toLocaleString("en-US")}</b> only <span className="ae-cmp-a ae-mono">{d.a.name}</span> reaches</li>
            <li><b>{n.only_b.toLocaleString("en-US")}</b> only <span className="ae-cmp-b ae-mono">{d.b.name}</span> reaches</li>
            <li><b>{n.different.toLocaleString("en-US")}</b> both reach, with different access</li>
            <li><b>{n.same.toLocaleString("en-US")}</b> the same</li>
            {plans > 0 && <li><button type="button" className="ae-btn" onClick={() => c.set({ tab: "plan", plan: "equal" })}>Make B equal to A →</button></li>}
          </ul>
        </div>
        <Diffs d={d} /></>}
    </>
  );
}

const planOf = (p: string | undefined) => (p === "match" || p === "extras" || p === "equal" ? p : null);
const changesOf = (d: ComparePage, plan: "match" | "extras" | "equal") =>
  plan === "match" ? d.match : plan === "extras" ? d.extras : [...d.equal_match, ...d.trim];

/** The two plans, right under the answer; one with nothing to do is not offered. */
function Plans({ d }: { d: ComparePage }) {
  const c = useApp();
  const plan = planOf(c.params.plan);
  const pick = (k: "match" | "extras" | "equal") => c.set({ plan: plan === k ? null : k });
  const cuts = plan === "extras" ? d.extras : plan === "equal" ? d.trim : [];
  return (
    <div className="ae-actions">
      {d.equal_match.length + d.trim.length > 0 && <button type="button" className={`ae-btn${plan === "equal" ? " ae-btn-primary" : ""}`} title="Grants what only A has and revokes what only B has" onClick={() => pick("equal")}>Make B equal to A ({d.equal_match.length + d.trim.length})</button>}
      {d.match.length > 0 && <button type="button" className={`ae-btn${plan === "match" ? " ae-btn-primary" : ""}`} title="Only grants: B keeps what it has" onClick={() => pick("match")}>Give B what A has ({d.match.length})</button>}
      {d.extras.length > 0 && <button type="button" className={`ae-btn${plan === "extras" ? " ae-btn-primary" : ""}`} onClick={() => pick("extras")}>Remove what only A has ({d.extras.length})</button>}
      {cuts.length > 0 && <button type="button" className="ae-btn" onClick={() => whatIf(c, whatIfOf(cuts))}>Simulate the revokes on What if</button>}
    </div>
  );
}

function PlanText({ d }: { d: ComparePage }) {
  const c = useApp();
  const plan = planOf(c.params.plan);
  if (!plan) return null;
  return (
    <Card help={HELP["compare.plan"]} title={plan === "equal" ? `Make ${d.b.name} equal to ${d.a.name}` : plan === "match" ? `Give ${d.b.name} what only ${d.a.name} has` : `Take away what only ${d.a.name} has`}
      sub={plan === "equal" ? "Grants, then revokes. Simulate the revokes first."
        : plan === "match" ? "Grants only; B keeps what it has."
        : "Revokes only. Simulate them first."}>
      <CodeOutput changes={changesOf(d, plan) as Change[]} name={`compare_${plan}`} note={{ reason: `Compare ${d.a.name} with ${d.b.name} (${d.scope === "db" ? d.db : d.scope})` }} />
    </Card>
  );
}

/** One side of a row: its level, or its privileges when the object has no level (task, procedure, warehouse); B also
 * says what differs from A (+ it has, − it lacks), so a "Different" row shows its difference. */
function SideCell({ x, who, other }: { x: CompareSide | null; who: "a" | "b"; other?: CompareSide | null }) {
  if (!x) return <span className="ae-cmp-cell ae-muted">No access</span>;
  const more = other ? x.privileges.filter((p) => !other.privileges.includes(p)) : [];
  const less = other ? other.privileges.filter((p) => !x.privileges.includes(p)) : [];
  return (
    <span className={`ae-cmp-cell ae-cmp-cell-${who}`} title={x.privileges.join(", ")}>
      <AccessPill level={x.level} privileges={x.level ? undefined : x.privileges} />
      {(more.length > 0 || less.length > 0) && <span className="ae-small">{more.map((p) => <span key={p} className="ae-cmp-plus"> +{p}</span>)}{less.map((p) => <span key={p} className="ae-cmp-minus"> −{p}</span>)}</span>}
      {x.sees && <span className="ae-cmp-sees">{x.sees}</span>}
    </span>
  );
}

function Diffs({ d }: { d: ComparePage }) {
  const c = useApp();
  const o = useOpen(d.refs);
  const same = c.params.same === "1";
  const f = c.params.f === "only_a" || c.params.f === "only_b" || c.params.f === "both" ? c.params.f : "";
  const n = d.counts;
  const rows = d.rows; // filtered and paged on the server
  const size = 50; // the server's PAGE
  return (
    <>
      <Card help={HELP["compare.diff"]} title={`${(n.only_a + n.only_b + n.different).toLocaleString("en-US")} differ, ${n.same.toLocaleString("en-US")} ${n.same === 1 ? "is" : "are"} the same`}>
        <FilterChips label="Show" value={f} onPick={(k) => c.set({ f: k || null, c_offset: null })} items={[
          { key: "", label: "All differences", count: n.only_a + n.only_b + n.different },
          { key: "only_a", label: "Only A", count: n.only_a }, { key: "only_b", label: "Only B", count: n.only_b },
          { key: "both", label: "Both", count: n.different + n.same }]} />
        {!d.any ? <EmptyState title="Nothing in scope" art="search">Neither reaches an object here.</EmptyState>
          : !rows.length ? <p className="ae-muted">{f ? "No objects match this filter." : "No differences: both reach the same objects with the same access."}</p> : (
          <div className="ae-cmp" role="table">
            <div className="ae-cmp-row ae-cmp-row-h" role="row"><span>Object</span><span>Difference</span><span className="ae-cmp-a">A · {d.a.name}</span><span className="ae-cmp-b">B · {d.b.name}</span></div>
            {rows.map((r: CompareRow) => (
              <div key={r.object} role="row" className={`ae-cmp-row${r.diff === "same" ? " ae-cmp-same" : ""}`}>
                <span><button type="button" className="ae-link ae-mono" onClick={() => o.open(r.object)}>{r.name || r.object}</button>
                  <span className="ae-muted ae-osub">{r.type.toLowerCase()}{r.schema ? ` · ${r.database}.${r.schema}` : r.database && r.database !== r.object ? ` · ${r.database}` : ""}</span></span>
                <span><span className={`ae-cmp-pill ae-cmp-${r.diff}`}>{PILL[r.diff]}</span></span>
                <SideCell x={r.a} who="a" />
                <SideCell x={r.b} who="b" other={r.a} />
              </div>
            ))}
          </div>
        )}
        {d.rows_total > size && <Pager at={Math.floor(d.offset / size)} size={size} total={d.rows_total} onPage={(n) => c.set({ c_offset: n ? String(n * size) : null })} />}
        {!f && d.counts.same > 0 && <button type="button" className="ae-btn ae-mt" onClick={() => c.set({ same: same ? null : "1", c_offset: null })}>{same ? `Hide the ${d.counts.same} that are the same` : `Show the ${d.counts.same} that are the same`}</button>}
      </Card>
    </>
  );
}
