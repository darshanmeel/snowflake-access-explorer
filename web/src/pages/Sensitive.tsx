import { useEffect, useState } from "react";
import { useApi } from "../api/client";
import type { SensitivePage, TagCover } from "../api/types";
import { Rows, Fold, Figs, Banner, Card, copyText, DataTable, EmptyState, ListToolbar, MiniBar, own, Tabs, Waiting, type BarPart } from "../components";
import { apiParams, useApp } from "../ctx";
import { Catalog } from "./Catalog";
import { col, Controls, Head, Load, NameLink, pathCol, Sel, Tog, unread } from "./common";
import { PagedTable } from "./paged";
import { HELP } from "./help";

type O = SensitivePage["objects"][number];
type R = SensitivePage["readers"][number];
type T = SensitivePage["row_list"][number];
const LINKED = ["catalog", "rows", "tags"]; // tabs other pages open with show=

/** The people who can read an object, each once (the server counts them): active, dormant / disabled / never logged
 * in, service users, only through an admin role. */
export function readerParts(n: O["readers"]): BarPart[] {
  return [{ key: "active", label: "Active", value: n.active, cls: "active" }, { key: "dormant", label: "Dormant or disabled", value: n.dormant, cls: "dormant" },
    { key: "service", label: "Service users", value: n.service, cls: "service" }, { key: "admin", label: "Through an admin role", value: n.admin, cls: "admin" }];
}

const readersOf = (o: O) => o.readers.active + o.readers.dormant + o.readers.service + o.readers.admin;

const WHY: Record<string, string> = {
  mine: "Sensitive data is not shown in My access: it needs the shared snapshot, which reads tags and policies for the whole account.",
  unavailable: "Tags and policies cannot be read with this role, so sensitive data cannot be found.",
  no_tags: "No sensitivity tags are in use, so no object is marked sensitive.",
  none_sensitive: "Tags are in use, but no object carries a sensitive one.",
};

export function SensitivePageView() {
  const c = useApp();
  const s = useApi<SensitivePage>("sensitive", apiParams(c));
  const [part, setPart] = useState(LINKED.includes(c.params.show ?? "") ? c.params.show! : c.params.part ?? "objects"); // the old tables first
  const pol = unread(c.meta, "policies", true), polOff = c.meta.sources.policies === "UNAVAILABLE"; // off: masked is unknown
  return (
    <>
      <Head title="Sensitive data" quiet sub="Objects carrying a sensitive tag, and who can read them." />
      <Load s={s}>{(d) => {
        if (d.state !== "ok") return <><Banner tone="info" title="Nothing to show" lines={[WHY[d.state] ?? d.state]} /><TagGap d={d} />
          {d.coverage.length > 0 && <TagTable d={d} />}{d.row_total > 0 && <RowTables d={d} />}</>;
        const k = d.kpis;
        const first = { o_offset: null, r_offset: null }; // a new filter starts on page 1
        return (
          <>
            {part === "rows" ? <p className="ae-answer">{d.row_total.toLocaleString("en-US")} {d.row_total === 1 ? "table shows" : "tables show"} some roles fewer rows</p>
              : <><SensAnswer d={d} polOff={polOff} />
            <Figs items={[
              { key: "r", n: k.readers.toLocaleString("en-US"), text: "can read at least one", note: (k.by ? [`${k.by.active.toLocaleString("en-US")} active`, k.by.risky && `${k.by.risky.toLocaleString("en-US")} inactive`, k.by.admin && `${k.by.admin.toLocaleString("en-US")} admins`, k.by.service && `${k.by.service.toLocaleString("en-US")} service`]
                : [`${k.people.toLocaleString("en-US")} people`, k.disabled && `${k.disabled.toLocaleString("en-US")} disabled`, k.service && `${k.service.toLocaleString("en-US")} service`, k.admin && `${k.admin.toLocaleString("en-US")} admins`]).filter(Boolean).join(", ") },
              ...(k.did != null ? [{ key: "d", n: k.did.toLocaleString("en-US"), text: "did read one", bad: (k.did_idle ?? 0) > 0,
                note: k.did_idle ? `${k.did_idle.toLocaleString("en-US")} of them inactive now` : "in the activity and object use read", go: () => setPart("readers") }] : []),
              { key: "u", n: polOff ? "not read" : k.unmasked.toLocaleString("en-US"), text: "columns not masked", bad: !polOff && k.unmasked > 0, note: polOff ? undefined : [...new Set(d.objects.flatMap((o) => o.columns.filter((x) => !x.masked).map((x) => x.column)))].slice(0, 4).join(", ") || undefined },
              { key: "o", n: k.objects.toLocaleString("en-US"), text: k.objects === 1 ? "sensitive object" : "sensitive objects", note: `${k.columns.toLocaleString("en-US")} columns tagged, ${k.whole.toLocaleString("en-US")} whole objects` },
            ]} /></>}
            {d.filters.people && <p className="ae-muted">Counts are every reader; People only filters the tables.</p>}
            <PolicyNote />
            {["objects", "catalog", "tags"].includes(part) && <TagGap d={d} onOpen={part === "tags" ? undefined : () => { setPart("tags"); c.set({ show: "tags" }); }} />}
            <Tabs nav active={part} onChange={(k) => { setPart(k); c.set({ show: LINKED.includes(k) ? k : null }); }} tabs={[
              { key: "objects", label: "Objects", count: d.objects_total },
              { key: "readers", label: "Who can read them", count: d.readers_total },
              { key: "catalog", label: "Catalog", count: d.catalog_total },
              ...(d.row_total || pol ? [{ key: "rows", label: "Row rules", count: d.row_total }] : []),
              { key: "tags", label: "Tags", count: d.coverage.length },
            ]} />
            {part === "tags" && <TagTable d={d} />}
            {part === "catalog" && (d.catalog ? <Catalog rows={d.catalog} /> : <Waiting />)}
            {part === "rows" && (d.row_total || !pol ? <RowTables d={d} /> : <EmptyState title="Not read">{pol.title}: tables with row policies are not known.</EmptyState>)}
            {part === "objects" && <Card help={HELP["sens.objects"]} title={!polOff && d.objects[0]?.cols.length && !d.objects[0].masked[0] ? `${d.objects[0].name || own(d.objects[0].object)} has no protection at all` : "Least protected first"}>
              <PagedTable path="sensitive" at="o_offset" total={d.objects_total} offset={d.objects_offset} pick={(x: SensitivePage) => x.objects}
                csv="sensitive_objects.csv" rows={d.objects}
                columns={[
                  col("o", "Object", (r: O) => r.object, { render: (r: O) => <><NameLink id={r.object} refs={d.refs} label={r.object} /><span className="ae-muted ae-osub"> {r.type.toLowerCase()}</span></>, wrap: "wrap" }),
                  col("c", "Protected", (r: O) => (r.cols.length ? `${r.masked[0]} of ${r.masked[1]} columns` : "whole object"), { wrap: "wrap",
                    render: (r: O) => <>{polOff && r.cols.length ? <span className="ae-muted">unknown</span> : r.cols.length ? <span className={r.masked[0] < r.masked[1] ? "ae-bad" : undefined}>{r.masked[0]} of {r.masked[1]} {r.masked[1] === 1 ? "column" : "columns"}</span> : "whole object"}
                      {r.row_policies.length > 0 && <span className="ae-muted" title={r.row_policies.join(", ")}>, rows limited by {r.row_policies.map((x) => x.split(".").pop()).join(", ")}</span>}<span className="ae-muted ae-osub" title={r.tags.map((t) => t.label).join(", ")}> {r.tags.map((t) => t.label.split("=").pop()).join(", ")}</span></> }),
                  col("p", "Who can read", readersOf, { wrap: "wrap", render: (r: O) => <>{readersOf(r).toLocaleString("en-US")}{r.readers.admin > 0 && <span className="ae-muted">, {r.readers.admin.toLocaleString("en-US")} as admin</span>}{r.readers.dormant > 0 && <span className="ae-bad">, {r.readers.dormant.toLocaleString("en-US")} inactive</span>}</> }),
                  col("cl", "See in clear", (r: O) => r.clear ?? "unknown", { wrap: "wrap", render: (r: O) => { const open = r.columns.filter((x) => !x.masked).map((x) => x.column); return <>{open.length > 0 && <Rows items={open} bad />}<span className={open.length ? "ae-bad" : undefined}>{r.clear ?? "unknown"}{typeof r.clear === "number" && open.length > 0 ? (r.clear === 1 ? " person sees them" : " people see them") : ""}</span></>; } }),
                ]} />
            </Card>}
            {part === "readers" && <Card help={HELP["sens.readers"]} title="Who can read them" sub="One row per user: what they can read, what they did read, the shortest path" scroll>
              <PagedTable path="sensitive" at="r_offset" total={d.readers_total} offset={d.readers_offset} pick={(x: SensitivePage) => x.readers}
                csv="sensitive_readers.csv" rows={d.readers} rowTone={(r: R) => (r.via_admin ? "bad" : r.status !== "active" ? "warn" : null)}
                columns={[
                  col("u", "User", (r: R) => r.user, { render: (r: R) => <NameLink id={r.user} refs={d.refs} /> }),
                  col("t", "Type", (r: R) => r.type), col("s", "Status", (r: R) => r.status), col("l", "Last login", (r: R) => r.last_login_text),
                  col("ob", "Can read", (r: R) => r.objects ?? "through an admin role", { num: true }),
                  col("dr", "Did read", (r: R) => r.read_last ?? "", { wrap: "nowrap", help: "When they last read a sensitive object, and how many they read (activity and object use)",
                    render: (r: R) => r.read_last ? <span className={r.status !== "active" ? "ae-bad" : ""}>{r.read_last.slice(0, 10)} · {r.read_objects} {r.read_objects === 1 ? "object" : "objects"}</span> : <span className="ae-muted">never</span> }),
                  col("ro", "Via roles", (r: R) => r.roles.join(", "), { wrap: "truncate" }),
                  pathCol<R>(d.refs),
                ]} />
            </Card>}
            {!["rows", "tags"].includes(part) && <Fold label="Filter" on={!!d.filters.tag || !!d.filters.db || d.filters.people}>
            <Controls>
              <Sel label="Tag" value={d.filters.tag} onPick={(v) => c.set({ tag: v, ...first })} options={[["", "All tags"], ...d.filters.tags.map((t): [string, string] => [t, t])]} />
              <Sel label="Database" value={d.filters.db} onPick={(v) => c.set({ db: v, ...first })} options={[["", "All databases"], ...d.filters.dbs.map((t): [string, string] => [t, t])]} />
              <Tog label="People only" on={d.filters.people} onPick={(v) => c.set({ people: v ? "1" : null, ...first })} />
            </Controls>
            </Fold>}
          </>
        );
      }}</Load>
    </>
  );
}

/** Masking that hangs on tags SENSITIVE_TAGS does not count: those columns are protected, but this app does not see
 * them as sensitive (no row here, no rule 6), so the masked share above reads too low. */
function TagGap({ d, onOpen }: { d: SensitivePage; onOpen?: () => void }) {
  const miss = [...new Set(d.coverage.filter((t) => t.drives && !t.listed).map((t) => t.name))]; // one name in many schemas: once
  if (!d.suggest || !miss.length || !d.gap) return null;
  const cols = d.gap;
  return <Banner tone="warn" title={`${cols.toLocaleString("en-US")} masked ${cols === 1 ? "column" : "columns"} not counted as sensitive`}
    lines={[`Counted: ${d.using.join(", ") || "no tag"} (SENSITIVE_TAGS)`,
      `Not counted, but masks hang on: ${miss.slice(0, 3).join(", ")}${miss.length > 3 ? ` +${miss.length - 3}` : ""}`]}>
    <span className="ae-row">
      <button type="button" className="ae-btn ae-btn-s" title={`SENSITIVE_TAGS=${d.suggest}`} onClick={() => copyText(`SENSITIVE_TAGS=${d.suggest}`)}>Copy the SENSITIVE_TAGS line for .env</button>
      {onOpen && <button type="button" className="ae-link" onClick={onOpen}>See every tag</button>}
    </span></Banner>;
}

/** Every column tag: columns carrying it, the masked share as a bar, and whether it counts as sensitive. */
function TagTable({ d }: { d: SensitivePage }) {
  const most = Math.max(1, ...d.coverage.map((t) => t.columns));
  const n = (x: number) => x.toLocaleString("en-US");
  return (
    <Card help={HELP["sens.tags"]} title="Tags on columns" sub={`Counted as sensitive: the tags ${d.using.join(", ") || "none"} (SENSITIVE_TAGS); other tags give other results. Masked: a masking policy on the column or on a tag it carries`}>
      <DataTable rows={d.coverage} csv="tag_coverage.csv" filter={d.coverage.length > 10} limit={20} sort={{ key: "c", dir: -1 }} columns={[
        col("t", "Tag", (t: TagCover) => t.tag, { render: (t: TagCover) => <span className="ae-mono" title={t.tag}>{t.name}</span> }),
        col("v", "Values", (t: TagCover) => t.values, { num: true }),
        col("c", "Columns", (t: TagCover) => t.columns, { render: (t: TagCover) => <MiniBar of={most} text={`${n(t.masked)} of ${n(t.columns)} masked`}
          parts={[{ key: "m", label: "Masked", value: t.masked, cls: "keep" }, { key: "o", label: "Not masked", value: t.columns - t.masked, cls: "lose" }]} /> }),
        col("o", "Objects", (t: TagCover) => t.objects, { num: true }),
        col("s", "Counted as sensitive", (t: TagCover) => t.sensitive, { wrap: "wrap",
          render: (t: TagCover) => t.sensitive ? <>{n(t.sensitive)} {t.sensitive === 1 ? "column" : "columns"}{t.sensitive < t.columns && <span className="ae-muted"> (some values)</span>}</>
            : <span className={t.drives ? "ae-bad" : "ae-muted"}>{t.listed ? "no value listed" : "not listed"}</span> }),
        col("p", "Masking on the tag", (t: TagCover) => (t.drives ? "yes" : ""), { render: (t: TagCover) => t.drives ? "yes" : <span className="ae-muted">no</span> }),
      ]} />
    </Card>
  );
}

/** A warning when the masking and row policies were not read, or only in part: masked / not masked is then unknown
 * (Sensitive data, Catalog, Flow). */
export function PolicyNote() {
  const c = useApp();
  const n = unread(c.meta, "policies", true);
  return n && <Banner tone="warn" title={c.meta.sources.policies === "UNAVAILABLE" ? "Policies not read: masked and unmasked are unknown" : n.title}
    lines={[n.meaning, ...(n.fix ? [`Fix: ${n.fix}`] : [])].filter(Boolean)} />;
}

/** The answer first: how many sensitive objects, how exposed, and who reads them; each part opens where it is acted on. */
function SensAnswer({ d, polOff }: { d: SensitivePage; polOff: boolean }) {
  const c = useApp();
  const k = d.kpis;
  const n = (x: number, w: string, ws = `${w}s`) => `${x.toLocaleString("en-US")} ${x === 1 ? w : ws}`;
  return (
    <p className="ae-answer">
      {n(k.objects, "sensitive object")}{polOff ? "" : <>, {n(k.unmasked, "column")} nobody masks</>}
      {k.stale_total > 0 && <>; <button type="button" className="ae-link" onClick={() => c.nav("rules", { part: "stale" })}>{n(k.stale_total, "inactive person", "inactive people")} can still read them</button></>}
    </p>
  );
}

/** Every table with a row access policy, sensitive or not, with which roles the policy text lets see every row or
 * some rows: one page at t_offset=, t_q= searches. */
function RowTables({ d }: { d: SensitivePage }) {
  const c = useApp();
  const [q, setQ] = useState(c.params.t_q ?? "");
  useEffect(() => {
    const t = setTimeout(() => { if (q !== (c.params.t_q ?? "")) c.set({ t_q: q || null, t_offset: null }); }, 300);
    return () => clearTimeout(t);
  }, [q]); // eslint-disable-line react-hooks/exhaustive-deps
  const roles = (xs: string[]) => (xs.length > 3 ? `${xs.slice(0, 3).join(", ")} +${xs.length - 3} more` : xs.join(", "));
  return (
    <Card help={HELP["sens.rows"]} title="Row policies">
      <Fold label="Search" on={!!q}><ListToolbar search={q} onSearch={setQ} /></Fold>
      <PagedTable path="sensitive" at="t_offset" total={d.row_total} offset={d.row_offset} pick={(x: SensitivePage) => x.row_list}
        csv="row_policy_tables.csv" rows={d.row_list}
        columns={[col("o", "Table", (r: T) => r.object, { render: (r: T) => <><NameLink id={r.object} refs={d.refs} label={own(r.object)} />{r.sensitive && <span className="ae-sens-dot" title="sensitive" />}</>, wrap: "wrap" }),
          col("p", "Policy", (r: T) => r.policies.join(", "), { render: (r: T) => r.policies.map((x) => <div key={x} className="ae-mono" title={x}>{x.split(".").pop()}</div>), wrap: "wrap" }),
          col("a", "Every row", (r: T) => (r.known ? roles(r.all_rows) || "no role" : "unknown"), { wrap: "wrap", help: "Roles the policy text lets see every row",
            render: (r: T) => (r.known ? roles(r.all_rows) || <span className="ae-muted">no role</span> : <span className="ae-muted" title="The policy uses a mapping table, a function or other logic">unknown: open the table</span>) }),
          col("f", "Some rows", (r: T) => (r.known ? roles(r.some_rows) : "unknown"), { wrap: "wrap", help: "Roles the policy text lets see rows matching a condition; other readers see none",
            render: (r: T) => (r.known ? roles(r.some_rows) || <span className="ae-muted">none</span> : <span className="ae-muted">unknown</span>) }),
          col("r", "Read by", (r: T) => r.readers, { num: true })]} />
      {!d.row_list.length && q && <p className="ae-muted">No table or policy matches “{q}”.</p>}
    </Card>
  );
}
