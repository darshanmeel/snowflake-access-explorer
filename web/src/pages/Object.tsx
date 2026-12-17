// Screen 2: who has access to a table (or any object), or to the admin roles (preset=admin). Overview (the object page's
// summary and graph) first; People by level, by path and users × privileges; Columns; Activity; History.
import { LevelNote, LevelPick, LoopNote, Loops, ReadPick } from "./ColLineage";
import { Fragment, useContext, useEffect, useMemo, useState } from "react";
import { download as saveCsv, useApi } from "../api/client";
import type { FileLink, Fresh, GraphNode, Lineage, LineageNode, ListItem, MatrixRow, MaybeFrom, SensMark, ObjectPage, RulesPage, WhoEntry, WhoPage, WhoPerson, WhoRole, WhoState } from "../api/types";
import { ActiveTag, PatternTag, SqlCtx, bridge, levelsOf, withinLevels, copyText, LineModeLegend, LineModePick, nameMatch, paint, type LineMode, type NameMode, Rows, Fold, Banner, Card, Chips, DataTable, EmptyState, Figs, FilterChips, foldLanes, Graph, GroupedGrantees, LineageLegend, KindChips, KpiRow, ListToolbar, MiniBar, NameList, own, PathChips, Tabs, Toggle, useCsv } from "../components";
import { apiParams, AppCtx, useApp, useOpen } from "../ctx";
import { FRESH, TOKENS } from "../components/theme";
import { BuiltinNote, col, Controls, CutBanner, GraphCard, Head, Load, NameLink, PathCell, pathCol, Pick, PickFirst, Risks, Sel, StateTag, Tog } from "./common";
import { ActivityTab, UseLine } from "./Activity";
import { ChangeFeed } from "./Changes";
import { remember } from "./Home";
import { PagedTable } from "./paged";
import { AdminTable } from "./Rules";
import { changeOfPath, WhatIfButton } from "./Whatif";
import { byLevel, NOTE, ORDER, sameLabel, stepsOf, TITLE } from "./who";
import { doOf, usedHow } from "./verdict";
import { HELP } from "./help";
import { runWords } from "../components/Graph";

const STATES: [WhoState, string][] = [["active", "Active"], ["dormant", "Dormant"], ["disabled", "Disabled"], ["service", "Service"]];
const STATUS: Record<string, string> = { active: "Active", dormant: "Dormant", never: "Never logged in", disabled: "Disabled" };
const ini = (n: string) => { const w = n.match(/[A-Z]+|[0-9]+/g) ?? [n]; return w[0][0] + (w[1] ? (/\d/.test(w[1]) ? w[1].slice(-1) : w[1][0]) : ""); };
// the header band says which part of the object is open
const HEAD: Record<string, string> = { columns: "Columns of", lineage: "Lineage of", activity: "Activity on", history: "Changes to" };
const tagWord = (t: string) => (t.includes("SEMANTIC_CATEGORY") ? "" : t.split("=").pop());
const off = (x: WhoPerson) => x.status !== "active";
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;
const ago = (x: WhoPerson) => x.login.split(" · ").pop();

/** Distinct objects in a lineage tree (an object reached by two routes counts once, as on Table lineage), plus the folded ones. */
const lineageCount = (n: LineageNode): number => {
  const seen = new Set<string>();
  const walk = (x: LineageNode): number => x.children.reduce((t, y) => { seen.add(y.name); return t + walk(y); }, x.more);
  const more = walk(n);
  return seen.size + more;
};

export function ObjectPageView() {
  const c = useApp();
  const admin = c.params.preset === "admin";
  // a big object sends the first people matching the search (wq), plus the person picked (as, sel)
  const none = !admin && !c.params.name && c.view === "shared"; // nothing picked yet
  const s = useApi<WhoPage>(none ? null : "who", { view: c.view, builtin: c.params.builtin, ...(admin ? { preset: "admin" } : { name: c.params.name ?? "" }),
    q: c.params.wq, st: c.params.st, as: c.params.as, sel: c.params.sel, kinds: c.params.kinds, act: c.params.act, runs: c.params.runs });
  const id = s.data?.object.id ?? c.params.name ?? "";
  const types = useApi<{ items: ListItem[] }>("list", { what: "types", view: c.view, builtin: c.params.builtin });
  const type = c.params.type || undefined; // narrows the Object search only
  return (
    <>
      <div className="ae-headrow">
        <div className="ae-h1 ae-h1-pick">
          {admin ? "Who holds an admin role" : <>{HEAD[c.params.show ?? ""] ?? "Who has access to"}
            <Pick label="Object" value={id} width={360} what="objects" params={{ type }}
              onPick={(v) => c.nav("object", { name: v, ...(type && { type }), ...(c.params.builtin && { builtin: c.params.builtin }), ...(c.params.as && { as: c.params.as }), ...(c.params.show && { show: c.params.show }) })} />
            {s.data?.object.type && <span className="ae-otag" title="Type of the picked object">{s.data.object.type.toLowerCase()}</span>}
            <Sel label="Type" value={c.params.type ?? ""} onPick={(v) => c.set({ type: v || null })}
              options={[["", "any type"], ...(types.data?.items ?? []).map((i): [string, string] => [i.id, i.id.toLowerCase()])]} /></>}
        </div>
      </div>
      {none ? <PickFirst what="a table, view or other object" of="objects" onPick={(v) => c.nav("object", { name: v })} /> : <Load s={s}>{(d) => <Who d={d} />}</Load>}
    </>
  );
}

function Who({ d }: { d: WhoPage }) {
  const c = useApp();
  const csvOn = useCsv();
  const o = d.object, admin = o.preset === "admin";
  useEffect(() => { if (o.id) remember({ page: "object", id: o.id, label: o.id }); }, [o.id]);
  const [all, setAll] = useState(false);
  const sh = c.params.show, pp = c.params.part;
  const cols = !admin && (d.columns.length > 0 || o.sensitive);
  // every table-like object: the tab says why when nothing is linked, and its </> holds Snowflake's GET_LINEAGE text
  const ln = d.lineage;
  const lin = !!ln && (ln.up.children.length > 0 || ln.down.children.length > 0 || /TABLE|VIEW|STREAM|STAGE/.test(o.type));
  // old links: show=who is People by level; part=users|who (People) and sens|sees (Columns) without a show
  const show = sh === "who" || sh === "people" ? "people" : sh === "columns" && cols ? "columns"
    : (sh === "history" || sh === "activity") && !admin ? sh : sh === "lineage" && lin ? sh
    : !sh && cols && (pp === "sens" || pp === "sees") ? "columns" : !sh && !admin && (pp === "who" || pp === "users") ? "people" : "detail"; // the graph first
  const part = show === "people" ? (!admin && (pp === "who" || pp === "users") ? pp : "level") : show === "columns" ? (pp === "sees" ? "sees" : "sens") : "summary";
  const save = () => saveCsv("who.csv", { view: c.view, builtin: c.params.builtin, ...(admin ? { preset: "admin" } : { name: o.id }) }, `${o.id ?? "admin_roles"}_who.csv`);
  const tags = [
    <span key="type" className="ae-otag">{o.type.toLowerCase()}</span>,
    o.load && <button key="load" type="button" className="ae-otag-btn" title={`${o.load.text}: open Files and loads`}
      onClick={() => c.set({ show: "activity", asub: "files", part: null, lsub: null })}><PatternTag p={o.load} /></button>,
    o.owners.length > 0 ? <span key="own" className="ae-otag">Owner {o.owners.join(", ")}</span>
      : o.owner_note && <span key="own" className="ae-otag ae-otag-warn">{o.owner_note[0].toUpperCase() + o.owner_note.slice(1)}</span>,
    o.columns > 0 && <span key="sens" className="ae-otag ae-sens-tag">Sensitive · {plural(o.columns, "column")}</span>,
    o.sensitive && !o.columns && <span key="sens" className="ae-otag ae-sens-tag">Sensitive</span>,
    ...o.tags.map((t) => <span key={`t${t}`} className="ae-otag">{t}</span>),
    o.masking.length > 0 && <span key="mask" className="ae-otag" title={o.masking.join(", ")}>{o.masking.length} masking polic{o.masking.length === 1 ? "y" : "ies"}</span>,
    ...o.row_policies.map((p) => <span key={`r${p}`} className="ae-otag">Row policy {p.split(".").pop()}</span>),
    d.active && d.active.state !== "unknown" && <ActiveTag key="act" a={d.active} full />,
    d.files?.pill && <button key="pat" type="button" className="ae-otag-btn" title={`${d.files.pill.text}: open its files under Activity`} onClick={() => c.set({ show: "activity", part: null })}><PatternTag p={d.files.pill} /></button>,
    d.runs && d.runs.length > 0 && <button key="runs" type="button" className="ae-otag" title="The tables it reads and writes, under Activity" onClick={() => c.set({ show: "activity", part: null })}>Runs on {plural(new Set(d.runs.map((r) => r.object)).size, "table")}</button>,
  ].filter(Boolean);
  const audit = c.view === "shared" && !admin && /TABLE$|^STAGE$/.test(o.type);
  const bare = d.columns.filter((x) => !x.policies.length).length;
  const lvl2 = (tabs: { key: string; label: string; count?: number }[], first: string) => // counts only the who page knows: none that come later
    <Tabs nav={2} active={part} onChange={(k) => c.set({ show, part: k === first ? null : k })} tabs={tabs} />;
  return (
    <>
      <BuiltinNote b={d.builtin} />
      {d.app && <AppNote app={d.app} />}
      <div className="ae-objhead">
        <div>
          {o.database && <div className="ae-muted ae-crumb">{[o.database, o.schema].filter(Boolean).join(" › ")} ›</div>}
          {!admin && <div className="ae-mono ae-objname">{o.name}</div>}
          <div className="ae-objtags">
            {tags.length > 3 ? <>{all ? tags : tags.slice(0, 3)}<button type="button" className="ae-otag" onClick={() => setAll(!all)}>{all ? "show less" : `+${tags.length - 3} more`}</button></> : tags}
          </div>
        </div>
        <div className="ae-inline">
          {audit && <AuditButton />}
          {csvOn && show !== "lineage" && <button type="button" className="ae-btn" onClick={save}>Export CSV</button>}
        </div>
      </div>
      {(show === "people" || show === "detail") && <Risks list={d.risks} />}
      <Tabs nav active={show} onChange={(k) => c.set({ show: k === "detail" ? null : k, part: null, lsub: null, asub: null })} tabs={[
        { key: "detail", label: admin ? "Admin holders table" : "Graph & trace" },
        { key: "people", label: "Who", count: d.counts.people },
        ...(cols ? [{ key: "columns", label: "Columns" }] : []),
        ...(lin ? [{ key: "lineage", label: "Lineage" }] : []),
        ...(admin ? [] : [{ key: "activity", label: "Activity" }, { key: "history", label: "History" }]),
      ]} />
      {show === "detail" && (admin ? <AdminDetail /> : <><Detail id={o.id ?? ""} part="summary" /><List d={d} only="trace" /><Answer d={d} /></>)}
      {show === "people" && <>
        {!admin && lvl2([{ key: "level", label: "Who and how" }, { key: "who", label: "By path" }, { key: "users", label: "Users × privileges" }], "level")}
        {part === "level" ? <><List d={d} only="trace" />{!admin && <Answer d={d} />}<List d={d} only="table" /><For d={d} /><UsedNoGrant d={d} /></> : <Detail id={o.id ?? ""} part={part} />}
      </>}
      {show === "columns" && <>
        {d.columns.length > 0 && <p className="ae-answer">{bare} of {plural(d.columns.length, "sensitive column")} {bare === 1 ? "has" : "have"} no mask</p>}
        {!d.columns.length && o.sensitive && <p className="ae-answer">The whole object is tagged sensitive, not single columns</p>}
        {d.by_role && lvl2([{ key: "sens", label: "Per column" }, { key: "sees", label: "By role" }], "sens")}
        <Detail id={o.id ?? ""} part={part} />
        {part === "sens" && d.columns.length > 0 && <Fold label="How many see each column"><ColumnsCard d={d} /></Fold>}
      </>}
      {show === "detail" && ln && <ExposedNote ln={ln} />}
      {show === "lineage" && ln && <>
        <Tabs nav={2} active={c.params.lsub === "full" ? "full" : "overview"} onChange={(k) => c.set({ lsub: k === "overview" ? null : k }, { stay: true })}
          tabs={[{ key: "overview", label: "Overview" }, { key: "full", label: "Full lineage" }]} />
        {c.params.lsub === "full" ? <LineageTab ln={ln} links={d.links} deep={d.deep} /> : <LineageOverview ln={ln} links={d.links} deep={d.deep} />}</>}
      {show === "activity" && <ActivityTab what="object" name={o.id ?? ""} user={c.params.as} />}
      {show === "history" && <ChangeFeed subject={o.id ?? ""} />}
    </>
  );
}

/** Opens the page SQL at the object's audit timeline: one row per UTC day and activity, failures too, to run in a worksheet. */
function AuditButton() {
  const show = useContext(SqlCtx);
  if (!show) return null;
  return <button type="button" className="ae-btn" title="Read-only SQL for a worksheet: this object's timeline per day (reads, writes, DDL, loads, failures) and its newest writer's session"
    onClick={() => show("Audit timeline")}>{"</>"} Audit SQL</button>;
}

/** The first n names, then how many more of total (the names sent may be fewer). */
const some = (xs: string[], n: number, total: number) => xs.slice(0, n).join(", ") + (xs.length && total > Math.min(n, xs.length) ? ` and ${total - Math.min(n, xs.length)} more` : "");

/** Who has access in one sentence: how many, who can do more than read, who is inactive. */
function Answer({ d }: { d: WhoPage }) {
  const n = d.counts, lv = (k: (typeof ORDER)[number]) => n.levels[k] ?? 0;
  if (!n.people) return null;
  const alone = n.admin_only, drawn = n.people - alone;
  const idle = n.disabled + n.dormant;
  const names = (ls: (typeof ORDER)[number][]) => { const xs = d.people.filter((x) => (ls as string[]).includes(x.level) && !x.blocked), more = ls.reduce((t, k) => t + lv(k), 0) - 2; return xs.slice(0, 2).map((x) => `${x.name} ${x.level === "own" ? "owns" : "changes"}`).join(", ") + (xs.length > 1 && more > 0 ? ` and ${more} more` : ""); };
  return (
    <>
    <p className="ae-answer">
      {plural(drawn, "user")} {drawn === 1 ? "comes" : "come"} in to <span className="ae-mono">{d.object.name}</span>{alone > 0 && <>, {alone.toLocaleString("en-US")} more only through an admin role (not drawn)</>}
    </p>
    <Figs items={[
      { key: "all", n: drawn.toLocaleString("en-US"), text: drawn === 1 ? "user comes in" : "users come in", note: lv("admin") > alone ? `${(lv("admin") - alone).toLocaleString("en-US")} of them also through an admin role` : undefined },
      ...(alone ? [{ key: "adm", n: alone.toLocaleString("en-US"), text: "more only through an admin role", bad: true }] : []),
      { key: "change", n: (lv("own") + lv("change")).toLocaleString("en-US"), text: lv("admin") ? "can change or own it, admins aside" : "can change or own it", note: names(["own", "change"]) || (lv("admin") ? "only admins" : "nobody") },
      { key: "idle", n: idle.toLocaleString("en-US"), text: idle === 1 ? "is inactive" : "are inactive", bad: idle > 0, note: some(d.people.filter((x) => x.status === "disabled" || (off(x) && !x.service)).map((x) => x.name), 3, idle) || undefined },
    ]} />
    </>
  );
}

/** A Streamlit app runs with its owner's rights: say whose data its viewers see, and who sees more than they may. */
function AppNote({ app }: { app: NonNullable<WhoPage["app"]> }) {
  const c = useApp();
  const sens = Object.entries(app.sensitive);
  const out = Object.entries(app.exposed);
  const viewers = new Set(Object.values(app.holders).flat()).size;
  const run = app.runs;
  const obj = (n: string) => <button type="button" className="ae-link ae-mono" onClick={() => c.nav("object", { name: n })}>{n}</button>;
  return (
    <Banner tone={out.length || run?.missing.length ? "bad" : "info"} title={`Viewers see the data of its owner role ${app.owner.join(", ")}, not their own`}>
      {run && (run.pool || run.warehouse) && <p>
        {run.pool ? <>Runs on compute pool {obj(run.pool)}{run.warehouse ? <>, queries on warehouse {obj(run.warehouse)}</> : ", no query warehouse"}</>
          : <>Runs on warehouse {obj(run.warehouse!)}</>}
        {run.missing.length > 0 && <span className="ae-blocked">: its owner role can't use {run.missing.join(" or ")}, so the app fails to start or to query</span>}
      </p>}
      <button type="button" className="ae-link" onClick={() => c.set({ show: "activity" })}>Who opened it →</button>
      <details><summary>Why</summary><ul>{[
      <>{viewers === 1 ? "1 person" : `${viewers} people`} can open it by a grant on the app (its owner and admin roles can too){viewers ? ", through:" : "."}
        {viewers > 0 && <NameList items={Object.keys(app.holders)} max={5} onOpen={(r) => c.nav("role", { name: r })} />}</>,
      sens.length ? <>The owner role reads {sens.length === 1 ? "1 sensitive object" : `${sens.length} sensitive objects`}, and every viewer sees whatever the app shows of them, whatever their own grants (sensitive columns on the right):
        <NameList items={sens.map(([o, cs]) => ({ key: o, n: cs.join(", ") || undefined }))} max={5} onOpen={(o) => c.nav("object", { name: o })} /></> : "The owner reads no sensitive data.",
      ...(out.length ? [<>{out.length === 1 ? "1 person" : `${out.length} people`} can see it here but can't read it themselves:
        <NameList items={out.map(([u, os]) => ({ key: u, n: os.length === 1 ? os[0] : `${os.length} objects` }))} onOpen={(u) => c.nav("access", { user: u })} /></>] : []),
      "An app that queries with a caller's rights connection shows each viewer only their own data; the grants can't tell which one it uses.",
      ...(run ? [`Viewers need no grant on the ${run.pool ? "pool or the " : ""}warehouse: the app runs and queries as its owner role.`] : []),
      ...(run?.source || run?.main_file ? [`Source: ${[run.source, run.main_file].filter(Boolean).join(" · ")}${run.runtime ? ` (${run.runtime})` : ""}.`] : []),
      ].map((l, i) => <li key={i}>{l}</li>)}</ul></details>
    </Banner>
  );
}

/** Sensitive data below this object that some of its readers can't read themselves (rule 30), on the first tab. */
function ExposedNote({ ln }: { ln: Lineage }) {
  const c = useApp();
  const hit = ln.exposed.filter((x) => x.users > 0 || x.roles.length > 0);
  if (!hit.length) return null;
  const n = Math.max(...hit.map((x) => x.users)), r = Math.max(...hit.map((x) => x.roles.length));
  return (
    <Banner tone="bad" title={`${n ? (n === 1 ? "1 of its readers" : `${n} of its readers`) : (r === 1 ? "1 role that reads it" : `${r} roles that read it`)} can't read the sensitive data below it directly`}>
      <p>A view runs with its owner's rights, so they see what it selects from {hit.length === 1 ? hit[0].object : `${hit.length} sensitive objects`}.{" "}
        <button type="button" className="ae-link" onClick={() => c.set({ show: "lineage", part: null })}>Lineage →</button></p>
    </Banner>
  );
}


/** An object's lineage in short: how much is before and after it, the nearest five each way, its stage and pipe links;
 * the full graph with every filter is on the Table lineage page, one place for it. */
function LineageOverview({ ln, links, deep }: { ln: Lineage; links: FileLink[]; deep?: { at: string | null; ask: boolean } }) {
  const c = useApp();
  const count = lineageCount;
  const up = count(ln.up), down = count(ln.down);
  const full = () => c.nav("tablelineage", { names: ln.up.name });
  if (!up && !down) return <><BeforeDrop sql={ln.check_sql} /><EmptyState title="No lineage in this data">{ln.ok
    ? `Nothing is defined on it or built from it, and nothing was copied into or out of it in the last ${ln.days} days. Snowflake's own lineage may know more: see </> under Columns.`
    : ln.reason}</EmptyState><ColumnLineage ln={ln} /></>;
  const near = (p: LineageNode) => [...p.children].sort((x, y) => (y.copy?.queries ?? 0) - (x.copy?.queries ?? 0) || x.name.localeCompare(y.name));
  const how = (x: LineageNode) => [x.defined && "defined", x.copy && (x.copy.joined ? "joined" : "copied")].filter(Boolean).join(" + ")
    + (x.copy && !x.copy.older ? ` · ${x.copy.queries.toLocaleString("en-US")} ${x.copy.queries === 1 ? "query" : "queries"}, last ${x.copy.last.slice(0, 10)}` : "") + (x.cycle ? " · ↺ loops back" : "");
  const side = (title: string, p: LineageNode) => {
    const xs = near(p);
    return (
      <Card help={HELP["obj.lineage_near"]} title={`${title} · ${xs.length + p.more} next to it`} sub={xs.length > 5 ? `The 5 with the most copies of ${xs.length + p.more}` : undefined}>
        {xs.length ? <ul className="ae-plain">{xs.slice(0, 5).map((x) => <li key={x.name}>
          <button type="button" className="ae-link ae-mono ae-wrap" onClick={() => c.nav("object", { name: x.name, show: "lineage" })}>{x.name}</button>
          {x.sensitive && <span className="ae-otag ae-sens-tag" style={{ marginLeft: 6 }}>Sensitive</span>} <span className="ae-muted">{(x.type ?? "").toLowerCase()} · {how(x)}</span></li>)}</ul>
          : <p className="ae-muted">None.</p>}
      </Card>
    );
  };
  return (
    <>
      {!ln.ok && <Banner tone="warn" title="Copies only: view definitions not read">{ln.reason}</Banner>}
      {ln.exposed.filter((x) => x.users || x.roles.length).map((x) => (
        <Banner key={x.object} tone="bad" title={`${x.users ? plural(x.users, "reader") : plural(x.roles.length, "role")} see sensitive ${x.object} only through this object`}>
          <p>{x.columns.length ? `In clear: ${x.columns.join(", ")}.` : "Whole object tagged sensitive."} A view runs with its owner's rights.</p>
          {x.users > 0 && <NameList items={x.names} max={5} onOpen={(u) => c.nav("access", { user: u })} />}
          {x.roles.length > 0 && <NameList items={x.roles} max={5} onOpen={(r) => c.nav("role", { name: r })} />}
        </Banner>
      ))}
      <KpiRow items={[
        { label: "Upstream", value: up.toLocaleString("en-US"), caption: "objects it is built or loaded from, every level" },
        { label: "Downstream", value: down.toLocaleString("en-US"), caption: "objects built on it or copied from it, every level" },
        { label: "Lines that close a loop", value: ln.loops?.length ?? 0, tone: ln.loops?.length ? "warn" : null }]} />
      <p><button type="button" className="ae-btn" onClick={() => c.set({ lsub: "full" }, { stay: true })}>Full lineage</button> <span className="ae-muted">graph, levels, way and how filters, every hop with its roles</span>
        {" · "}<button type="button" className="ae-link" onClick={full}>with other tables, on the Table lineage page</button></p>
      <div className="ae-two">{side("Upstream", ln.up)}{side("Downstream", ln.down)}</div>
      {links.length > 0 && <Card help={HELP["obj.links"]} title={`Stage and pipe links · ${links.length}`} sub={`Pipes from ACCOUNT_USAGE.PIPES; external tables from ${deep?.at ? `the deep read of ${deep.at}` : "a deep read"}`}>
        <ul className="ae-plain">{links.map((l) => <li key={`${l.source}>${l.target}`}>{l.text[0].toUpperCase() + l.text.slice(1)}{" "}
          <button type="button" className="ae-link" onClick={() => c.nav("object", { name: l.source === ln.up.name ? l.target : l.source, show: "lineage" })}>open {(l.source === ln.up.name ? l.target : l.source).split(".").pop()}</button></li>)}</ul>
      </Card>}
      {deep?.ask && <p className="ae-muted">External tables are linked to their stage only by a deep read (SHOW EXTERNAL TABLES, minutes on a big account): <code>python run.py --deep</code>, or <code>CALL SP_ACCESS_SNAPSHOT('DEEP')</code>.</p>}
      <BeforeDrop sql={ln.check_sql} />
      <ColumnLineage ln={ln} />
    </>
  );
}

/** A lineage path kept short: first … last · n steps; a click shows every step. */
export function PathCell2({ path }: { path: string[] }) {
  const [open, setOpen] = useState(false);
  const s = own;
  if (path.length <= 2 || open) return <span className="ae-mono ae-small ae-wrap">{path.map(s).join(" → ")}</span>;
  return <button type="button" className="ae-link ae-mono ae-small" title={path.join(" → ")} onClick={() => setOpen(true)}>{s(path[0])} … {s(path[path.length - 1])} · {path.length - 1} steps</button>;
}

/** What the object is built from, down to the base tables, and what is built on it (OBJECT_DEPENDENCIES). */
type Hop = { object: string; type: string; scope: string; way: "upstream" | "downstream"; level: number; how: string; via: string;
  queries: string; last: string; roles: string; sensitive: boolean; path: string[] }; // path: this object ... the object, in data-flow order

function LineageTab({ ln, links, deep }: { ln: Lineage; links: FileLink[]; deep?: { at: string | null; ask: boolean } }) {
  const c = useApp();
  const [all, setAll] = useState(false); // every box drawn, no schema boxes
  const [view, setView] = useState(""); // graph, levels or table; "": levels when big, else graph
  const [way, setWay] = useState(""); // "", upstream, downstream
  const [db, setDb] = useState("");
  const [sc, setSc] = useState(""); // DB.SCHEMA
  const [how, setHow] = useState(""); // "", defined, copied, joined: only hops of that kind are followed
  const [levels, setLevels] = useState<number | null | undefined>(undefined); // graph: steps each way; null: all
  const [types, setTypes] = useState<string[]>([]); // object types to show (lower case), none: every type
  const [lines, setLines] = useState<LineMode>("");
  const [pat, setPat] = useState(""); // name patterns, comma-separated
  const [patMode, setPatMode] = useState<NameMode>("contains");
  const [hide, setHide] = useState(false); // filtered: hide the boxes outside the filter and bridge them, instead of fading
  const info = useMemo(() => { // object -> its type, from the trees
    const m = new Map<string, string | null>();
    const walk = (p: LineageNode) => p.children.forEach((x) => { m.set(x.name, x.type); walk(x); });
    walk(ln.up); walk(ln.down);
    return m;
  }, [ln]);
  // kept: per way, the objects that match the filters, plus those on the way to one (the chain stays whole)
  const kept = useMemo(() => {
    const hit = (n: string, ty: string | null | undefined) => (!db || n.split(".")[0] === db) && (!sc || n.split(".").slice(0, 2).join(".") === sc)
      && (!types.length || types.includes(ty ? ty.toLowerCase() : "unknown")) && nameMatch(n, pat, patMode);
    const kind = (x: LineageNode) => !how || (how === "defined" ? x.defined : how === "joined" ? !!x.copy?.joined : !!x.copy && !x.copy.joined);
    const keep = (p: LineageNode, into: Set<string>): boolean => {
      let any = false;
      for (const x of p.children) {
        if (!kind(x)) continue;
        if ((!x.cycle && !x.seen && keep(x, into)) || hit(x.name, x.type)) { into.add(x.name); any = true; }
      }
      return any;
    };
    const up = new Set<string>(), down = new Set<string>();
    if (way !== "downstream") keep(ln.up, up);
    if (way !== "upstream") keep(ln.down, down);
    // kept only to join a match to this object: drawn faded
    const path = new Set([...up, ...down].filter((n) => { const x = info.get(n); return !hit(n, x); }));
    return { up, down, hit, path };
  }, [ln, way, db, sc, how, types, info, pat, patMode]);
  const filtered = !!(way || db || sc || how || types.length || pat.trim());
  const most = levelsOf(ln.graph);
  const lv = levels === undefined ? 1 : levels; // 1 level each way unless picked
  const shownGraph = useMemo(() => {
    const g0 = ln.graph && withinLevels(ln.graph, lv);
    if (!g0 || !filtered) return g0;
    const ids = new Set([g0.selected ?? "", ...kept.up, ...kept.down]);
    for (const n of g0.nodes) if (n.run && g0.edges.some((e) => e.target === n.id && ids.has(e.source)) && g0.edges.some((e) => e.source === n.id && ids.has(e.target))) ids.add(n.id);
    const nodes = g0.nodes.filter((n) => ids.has(n.id));
    const lanes = g0.lanes.filter((l) => nodes.some((n) => n.lane === l.index));
    const at = new Map(lanes.map((l, i) => [l.index, i]));
    return { ...g0, lanes: lanes.map((l, i) => ({ ...l, index: i })), nodes: nodes.map((n) => ({ ...n, lane: at.get(n.lane) ?? 0 })),
      edges: g0.edges.filter((e) => ids.has(e.source) && ids.has(e.target)
        && (!how || e.privs.includes(how))) };
  }, [ln.graph, kept, filtered, how, lv]);
  const nodeOf = useMemo(() => new Map((ln.graph?.nodes ?? []).map((n): [string, GraphNode] => [n.id, n])), [ln.graph]);
  const runsOf = useMemo(() => new Map((ln.graph?.edges ?? []).filter((e) => e.runs?.length).map((e): [string, string[]] => [`${e.source}>${e.target}`, e.runs!])), [ln.graph]);
  const folded = useMemo(() => (shownGraph ? foldLanes(shownGraph) : null), [shownGraph]);
  const count = lineageCount;
  const up = count(ln.up), down = count(ln.down);
  if (!up && !down) return <><BeforeDrop sql={ln.check_sql} /><EmptyState title="No lineage in this data">{ln.ok
    ? `Nothing is defined on it or built from it, and nothing was copied into or out of it in the last ${ln.days} days. Snowflake's own lineage may know more: see </> under Columns.`
    : ln.reason}</EmptyState><ColumnLineage ln={ln} /></>;
  const g = all ? shownGraph : folded;
  const tab = view || (up + down > 40 ? "levels" : "graph");
  const boxes = !!folded && !!shownGraph && folded.nodes.length < shownGraph.nodes.length;
  const hops: Hop[] = []; // one row per hop: the object, its level before or after this one, and the object it links to
  const walk = (p: LineageNode, back: boolean, level: number, chain: string[] = [ln.up.name]) => p.children.forEach((x) => {
    const path = [...chain, x.name];
    hops.push({ object: x.name, type: (x.type ?? "").toLowerCase(), scope: x.name.split(".").slice(0, -1).join("."),
      way: back ? "upstream" : "downstream", level, how: [...(x.defined ? ["defined"] : []), ...(x.copy?.joined ? ["joined"] : []), ...(x.copy?.older ? [x.copy.joined ? "" : "copied"] : x.copy?.types ?? [])].filter(Boolean).join(" + ") + (x.cycle ? " · ↺ loops back" : ""),
      via: p.name, queries: x.copy && !x.copy.older ? String(x.copy.queries) : "", last: x.copy?.last ?? "", roles: x.copy?.roles.join(", ") ?? "", sensitive: x.sensitive,
      path: back ? [...path].reverse() : path });
    if (!x.cycle && !x.seen) walk(x, back, level + 1, path);
  });
  walk(ln.up, true, 1);
  walk(ln.down, false, 1);
  const names = [...new Set(hops.map((h) => h.object))];
  const dbs = [...new Set(names.map((n) => n.split(".")[0]))].sort();
  const tyN = new Map<string, number>(); // object types in the lineage, with how many
  for (const n of names) { const ty = hops.find((h) => h.object === n)?.type || "unknown"; tyN.set(ty, (tyN.get(ty) ?? 0) + 1); }
  const flip = (ty: string) => setTypes(types.includes(ty) ? types.filter((x) => x !== ty) : [...types, ty]);
  const scs = [...new Set(names.filter((n) => !db || n.split(".")[0] === db).map((n) => n.split(".").slice(0, 2).join(".")))].sort();
  const rows = filtered ? hops.filter((h) => (!way || h.way === way) && kept.hit(h.object, h.type) && (h.way === "upstream" ? kept.up : kept.down).has(h.object)
    && (!how || (how === "defined" ? h.how.includes("defined") : how === "joined" ? h.how.includes("joined")
      : !h.how.includes("joined") && h.how.replace("defined", "").replace(" + ", "") !== ""))) : hops; // the table: matches only
  const shownRows = ln.act ? rows.filter((h) => nodeOf.get(h.object)?.active?.state === ln.act) : rows;
  const hopRuns = (h: Hop) => runsOf.get(h.way === "upstream" ? `${h.object}>${h.via}` : `${h.via}>${h.object}`) ?? [];
  const name = own(ln.up.name);
  const link = (n: string) => <button type="button" className="ae-link ae-mono ae-wrap" onClick={() => c.nav("object", { name: n })}>{n}</button>;
  return (
    <>
      {!ln.ok && <Banner tone="warn" title="Copies only: view definitions not read">{ln.reason}</Banner>}
      {ln.exposed.filter((x) => x.users || x.roles.length).map((x) => (
        <Banner key={x.object} tone="bad" title={`${x.users ? plural(x.users, "reader") : plural(x.roles.length, "role")} see sensitive ${x.object} only through this object`}>
          <p>{x.columns.length ? `In clear: ${x.columns.join(", ")}.` : "Whole object tagged sensitive."} A view runs with its owner's rights.</p>
          {x.users > 0 && <NameList items={x.names} max={5} onOpen={(u) => c.nav("access", { user: u })} />}
          {x.roles.length > 0 && <NameList items={x.roles} max={5} onOpen={(r) => c.nav("role", { name: r })} />}
        </Banner>
      ))}
      <BeforeDrop sql={ln.check_sql} />
      <Tabs nav={3} active={tab} onChange={setView} tabs={[{ key: "graph", label: "Graph" }, { key: "levels", label: "Levels" }, { key: "table", label: "Table", count: shownRows.length }]} />
      <Controls>
        <Sel label="Way" value={way} onPick={setWay} options={[["", "Upstream and downstream"], ["upstream", "Upstream only"], ["downstream", "Downstream only"]]} />
        <Sel label="How" value={how} onPick={setHow} options={[["", "Defined, copied and joined"], ["defined", "Defined only (dashed)"], ["copied", "Copied only (blue)"], ["joined", "Joined or filtered only (dotted)"]]} />
        {most > 1 && <LevelPick value={lv} most={most} onPick={setLevels} />}
        <LineModePick value={lines} onPick={setLines} />
        <ReadPick value={ln.act ?? ""} onPick={(v) => c.set({ act: v || null }, { stay: true })} />
        <Tog label="Show procedures and tasks as boxes" on={!!ln.runs} onPick={(v) => c.set({ runs: v ? "1" : null }, { stay: true })}
          help="A copy a procedure or task ran goes source → procedure or task → target, in a Run by lane" />
        <Sel label="Database" value={db} onPick={(v) => { setDb(v); setSc(""); }} options={[["", "Any database"], ...dbs.map((x): [string, string] => [x, x])]} />
        <Sel label="Schema" value={sc} onPick={setSc} options={[["", "Any schema"], ...scs.map((x): [string, string] => [x, x])]} />
        <label className="ae-field"><span>Name (comma-separated)</span>
          <span className="ae-inline"><input className="ae-input" type="search" placeholder="e.g. stg_, tmp_" value={pat} onChange={(e) => setPat(e.target.value)} />
            <select className="ae-input" aria-label="How a name matches" value={patMode} onChange={(e) => setPatMode(e.target.value as NameMode)}>
              <option value="contains">contains</option><option value="starts">starts with</option><option value="ends">ends with</option><option value="regex">regex</option></select></span></label>
        {filtered && <label className="ae-field"><span>Others</span><select className="ae-input" value={hide ? "hide" : "fade"} onChange={(e) => setHide(e.target.value === "hide")}>
          <option value="fade">fade them</option><option value="hide">hide them, bridge the gaps</option></select></label>}
        {filtered && <button type="button" className="ae-chip ae-chip-plain" onClick={() => { setWay(""); setDb(""); setSc(""); setHow(""); setTypes([]); setPat(""); }}>Clear ×</button>}
      </Controls>
      <fieldset className="ae-checks"><legend>Object types (none ticked: every type)</legend>
        {[...tyN].sort((a, b) => b[1] - a[1]).map(([ty, n]) => (
          <label key={ty}><input type="checkbox" checked={types.includes(ty)} onChange={() => flip(ty)} />{ty} <span className="ae-muted">{n}</span></label>
        ))}
        {types.length > 0 && <button type="button" className="ae-link" onClick={() => setTypes([])}>untick all</button>}
      </fieldset>
      {filtered && tab === "graph" && <p className="ae-muted">{hide ? "Boxes outside the filter are hidden: a dotted line goes through them." : "Faded boxes are outside the filter: they stay only to join a match to this object."}</p>}
      {tab === "levels" && <Levels rows={rows} fresh={(n) => shownGraph?.nodes.find((x) => x.id === n)?.fresh ?? null} me={ln.up.name} />}
      {tab === "graph" && g && <Card help={HELP["obj.lineage"]} title="Lineage" sub={`${plural(up, "object")} before it · ${plural(down, "object")} after it${filtered ? ` · ${(shownGraph?.nodes.length ?? 1) - 1} shown by the filter` : ""}${boxes && !all ? " · crowded levels in schema boxes" : ""}`} sql={ln.sql}
        right={(boxes || all) ? <button type="button" className="ae-btn" aria-pressed={all} onClick={() => setAll(!all)}>{all ? "Schema boxes" : "Open all"}</button> : undefined}>
        {ln.act && <p className="ae-muted ae-small">Faded: {ln.act === "active" ? "not read" : "read"} in the last 6 months. They stay so the chains stay whole.</p>}
        <Graph graph={paint(hide && filtered ? bridge(g, new Set(g.nodes.filter((n) => !kept.path.has(n.id)).map((n) => n.id))) : g, lines)} theme={c.theme} legend={false} fade={filtered && !hide ? kept.path : undefined} onNodeClick={(n) => n.action?.kind === "page" && c.nav("object", n.action.params)} />
        <LevelNote value={lv} most={most} onAll={() => setLevels(null)} />
        <LoopNote loops={ln.loops ?? []} />
        <LineModeLegend mode={lines} theme={c.theme} />
        <LineageLegend graph={g} theme={c.theme} />
        <details className="ae-muted"><summary>Where this comes from</summary>
          <p>Defined: OBJECT_DEPENDENCIES, up to 3 hours behind. Copied: writes in ACCESS_HISTORY, last {ln.days} days (statement type and roles for the last {ln.act_days}){ln.copies ? "" : " (not read in this data)"}. Not linked: objects reached only through a function, or through a procedure's separate queries.</p>
        </details>
        <UsedOnly days={ln.days} />
      </Card>}
      {tab === "graph" && g && <Loops loops={ln.loops ?? []} />}
      {tab === "graph" && links.length > 0 && <Card help={HELP["obj.links"]} title={`Stage and pipe links · ${links.length}`} sub={`Pipes from ACCOUNT_USAGE.PIPES; external tables from ${deep?.at ? `the deep read of ${deep.at}` : "a deep read"}: drawn as defined lines`}>
        <ul className="ae-plain">{links.map((l) => <li key={`${l.source}>${l.target}`}>{l.text[0].toUpperCase() + l.text.slice(1)}{" "}
          <button type="button" className="ae-link" onClick={() => c.nav("object", { name: l.source === ln.up.name ? l.target : l.source, show: "lineage" })}>open {(l.source === ln.up.name ? l.target : l.source).split(".").pop()}</button></li>)}</ul>
      </Card>}
      {tab === "graph" && deep?.ask && <p className="ae-muted">External tables are linked to their stage only by a deep read (SHOW EXTERNAL TABLES, minutes on a big account): <code>python run.py --deep</code>, or <code>CALL SP_ACCESS_SNAPSHOT('DEEP')</code>.</p>}
      {tab === "table" && <Card help={HELP["obj.lineage_table"]} title="Upstream and downstream" sub="Level 1 links to this object, level 2 to a level 1 object, and so on." sql={ln.sql}>
        <DataTable csv={`${name}_lineage.csv`} rows={shownRows} limit={50} columns={[
          col("w", "Way", (r: Hop) => r.way, { wrap: "nowrap" }),
          col("n", "Level", (r: Hop) => r.level, { wrap: "nowrap" }),
          col("o", "Object", (r: Hop) => r.object, { wrap: "wrap", render: (r: Hop) => <>{link(r.object)}{r.sensitive && <span className="ae-otag ae-sens-tag" style={{ marginLeft: 6 }}>Sensitive</span>}</> }),
          col("t", "Type", (r: Hop) => r.type, { wrap: "nowrap" }),
          col("s", "Schema", (r: Hop) => r.scope, { wrap: "wrap" }),
          col("h", "How", (r: Hop) => r.how, { wrap: "nowrap" }),
          col("v", "Linked to", (r: Hop) => r.via, { wrap: "wrap", render: (r: Hop) => link(r.via) }),
          col("p", "Path", (r: Hop) => r.path.join(" > "), { wrap: "wrap", render: (r: Hop) => <PathCell2 path={r.path} /> }),
          col("q", "Queries", (r: Hop) => r.queries, { wrap: "nowrap" }),
          col("l", "Last run", (r: Hop) => r.last, { wrap: "nowrap" }),
          col("r", "Roles", (r: Hop) => r.roles, { wrap: "wrap" }),
          col("rd", "Read in 6 months", (r: Hop) => nodeOf.get(r.object)?.active?.text ?? "", { wrap: "nowrap", render: (r: Hop) => { const a = nodeOf.get(r.object)?.active; return a ? <ActiveTag a={a} /> : null; } }),
          col("pt", "Files or writes", (r: Hop) => nodeOf.get(r.object)?.pattern?.text ?? "", { wrap: "nowrap", render: (r: Hop) => { const p = nodeOf.get(r.object)?.pattern; return p ? <PatternTag p={p} /> : null; } }),
          col("rb", "Run by", (r: Hop) => hopRuns(r).join("; "), { wrap: "wrap", render: (r: Hop) => hopRuns(r).length ? <span title={hopRuns(r).join("\n")}>{runWords(hopRuns(r))}</span> : null })]} />
      </Card>}
      <ColumnLineage ln={ln} />
    </>
  );
}

/** Lineage as bands, one per level (-3 upstream ... +2 downstream): its objects, their type and last load, and what
 * each links to. Reads better than a big graph. */
function Levels({ rows, fresh, me }: { rows: Hop[]; fresh: (n: string) => Fresh | null; me: string }) {
  const c = useApp();
  const t = TOKENS[c.theme];
  const by = new Map<number, Map<string, Hop[]>>();
  for (const r of rows) {
    const l = r.way === "upstream" ? -r.level : r.level;
    const m = by.get(l) ?? new Map<string, Hop[]>();
    m.set(r.object, [...(m.get(r.object) ?? []), r]);
    by.set(l, m);
  }
  const levels = [...by.keys(), 0].sort((a, b) => a - b);
  const link = (n: string) => <button type="button" className="ae-link ae-mono ae-wrap" onClick={() => c.nav("object", { name: n, show: "lineage" })}>{n}</button>;
  return (
    <Card title="Levels" sub="One band per level: upstream above, this object, downstream below. Click a name to open its lineage.">
      {levels.map((l) => {
        const objs = l === 0 ? [] : [...(by.get(l) ?? new Map<string, Hop[]>()).entries()].sort((a, b) => a[0].localeCompare(b[0]));
        const side = l < 0 ? "up" : l > 0 ? "down" : "main";
        return (
          <section key={l} className={`ae-level ae-level-${side}`}>
            <div className="ae-level-n"><b>{l > 0 ? `+${l}` : l}</b><span>{l < 0 ? "upstream" : l > 0 ? "downstream" : "this object"}</span></div>
            <div className="ae-level-rows">
              {l === 0 ? <div className="ae-mono"><b>{me}</b></div> : objs.map(([n, hs]) => {
                const f = fresh(n);
                return (
                  <div key={n} className="ae-level-row">
                    {f && <span className="ae-fresh-key" title={f.last ? `Last load ${f.last}` : "No load seen"} style={{ background: f.age === "none" ? "transparent" : t[FRESH[f.age][0]] as string, borderColor: t[FRESH[f.age][0]] as string }} />}
                    {link(n)}<span className="ae-muted ae-small">{hs[0].type}</span>
                    <span className="ae-muted ae-small">{l < 0 ? "feeds" : "from"} {hs.map((h) => own(h.via)).join(", ")} · {[...new Set(hs.map((h) => h.how))].join(", ")}</span>
                  </div>);
              })}
              {l !== 0 && <div className="ae-muted ae-small">{plural(objs.length, "object")}</div>}
            </div>
          </section>);
      })}
    </Card>
  );
}

/** Before dropping or changing: Snowflake's GET_LINEAGE for the object(s), ready to copy. Always shown. */
export function BeforeDrop({ sql, many = false, log }: { sql: string; many?: boolean; log?: string }) {
  const [open, setOpen] = useState<"" | "gl" | "log">("");
  const [done, setDone] = useState(false);
  const text = open === "log" ? log ?? "" : sql;
  return (
    <div className="ae-beforedrop" role="note">
      <b>Before you drop or change {many ? "these" : "it"}:</b> this lineage only knows what ran in ACCESS_HISTORY. Check Snowflake's GET_LINEAGE too, with a role that sees every object.
      {" "}<button type="button" className="ae-link" aria-expanded={open === "gl"} onClick={() => { setDone(false); setOpen(open === "gl" ? "" : "gl"); }}>{open === "gl" ? "Hide the GET_LINEAGE SQL" : "GET_LINEAGE SQL"}</button>
      {log && <>{" · "}<button type="button" className="ae-link" aria-expanded={open === "log"} onClick={() => { setDone(false); setOpen(open === "log" ? "" : "log"); }}>{open === "log" ? "Hide the query log SQL" : "Query log SQL: who read or wrote them"}</button></>}
      {open && <><pre className="ae-sqlbox-code">{text}</pre>
        <button type="button" className="ae-btn" onClick={() => { void copyText(text).then(() => setDone(true)); }}>{done ? "Copied" : "Copy"}</button></>}
    </div>
  );
}

/** Lineage from ACCESS_HISTORY shows only what queries did in the window: missing is not proof of no dependency. */
export function UsedOnly({ days, columns = false }: { days: number; columns?: boolean }) {
  return (
    <p className="ae-note ae-small">
      {columns ? "Column lineage comes" : "Copies come"} from ACCESS_HISTORY: only what queries did in the last {days} days.
      {" "}Missing here does not mean nothing depends on it: check with Snowflake's GET_LINEAGE ({"</>"} section 5).
      {" "}If nothing used it in a year, it may not be worth keeping.
      {columns && " A view queried on its own shows the base columns read, with the last time; which view column each becomes is not recorded."}
    </p>
  );
}

type ColHop = NonNullable<Lineage["columns"]>[number];

/** A column's sensitivity chip: tagged, or maybe (copied from or into a tagged column; the title says which). */
function SensChip({ m, from }: { m: SensMark; from?: MaybeFrom }) {
  if (!m) return null;
  const tip = m === "maybe" && from ? `Not tagged, but copied ${from.way} ${from.column}, which is tagged sensitive` : undefined;
  return <span className={`ae-otag ${m === "sensitive" ? "ae-sens-tag" : "ae-maybe-tag"}`} title={tip} style={{ marginLeft: 6 }}>{m === "sensitive" ? "Sensitive" : "Maybe sensitive"}</span>;
}

const MARK_WORD = { sensitive: " (sensitive)", maybe: " (maybe sensitive)" };

/** Which column comes from which, each chain followed to both ends: copies (a write filled it) and reads through a view.
 * Always shown: its </> holds the SQL, Snowflake's own GET_LINEAGE up and down included. */
function ColumnLineage({ ln }: { ln: Lineage }) {
  const c = useApp();
  const rows = ln.columns ?? [];
  const word = (m: SensMark) => (m ? MARK_WORD[m] : "");
  const obj = (n: string, k: string | null, m: SensMark) => <><button type="button" className="ae-link ae-mono ae-wrap" onClick={() => c.nav("object", { name: n })}>{n}</button>{k && <span className="ae-mono">.{k}</span>}<SensChip m={m} from={k ? ln.origins[`${n}.${k}`] : undefined} /></>;
  const start = (r: ColHop) => r.start ?? "(read through it)";
  const here = (r: ColHop) => (r.level === 1
    ? <><span className="ae-mono">{r.column ?? "(read through it)"}</span><SensChip m={r.marks.column} from={r.column ? ln.origins[`${r.at}.${r.column}`] : undefined} /></>
    : obj(r.at, r.column, r.marks.column));
  const name = ln.up.name;
  return (
    <Card help={HELP["obj.columns"]} title="Columns" sql={ln.sql}
      right={ln.columns && rows.length > 0 ? <button type="button" className="ae-btn" onClick={() => c.nav("collineage", { name: ln.up.name })}>Open as diagram →</button> : undefined} sub={rows.length ? `${plural(rows.length, "column hop")} in the last ${ln.days} days · each column followed to its first source and its last use` : undefined}>
      <UsedOnly days={ln.days} columns />
      {ln.col_reason && <p className="ae-warn-word">Column lineage not read: {ln.col_reason}{!ln.columns
        && " Fix: Direct mode: Read Snowflake again (↻ at the bottom left). Snapshot tables: run sql/1_setup.sql, CALL SP_ACCESS_SNAPSHOT(), then Read Snowflake again."}</p>}
      {ln.columns && !ln.col_reason && !rows.length && <p className="ae-muted">No column copied into or out of it in the last {ln.days} days.</p>}
      {ln.maybe.length > 0 && <p>Maybe sensitive here, not tagged: {ln.maybe.map((m, i) => <span key={m.name}>{i > 0 && ", "}<span className="ae-mono">{m.name}</span> <span className="ae-muted">(copied {m.way} {m.column})</span></span>)}. Tag them to count them in the rules.</p>}
      {rows.length > 0 && <DataTable csv={`${own(name)}_column_lineage.csv`} rows={rows} limit={25} columns={[
        col("s", "Column here", (r: ColHop) => start(r) + word(r.marks.start), { wrap: "nowrap", render: (r: ColHop) =>
          <><span className="ae-mono">{start(r)}</span><SensChip m={r.marks.start} from={r.start ? ln.origins[`${name}.${r.start}`] : undefined} /></> }),
        col("w", "Way", (r: ColHop) => (r.way === "in" ? "source" : "use"), { wrap: "nowrap" }),
        col("n", "Step", (r: ColHop) => r.level, { wrap: "nowrap" }),
        col("c", "Column", (r: ColHop) => (r.level === 1 ? r.column ?? "" : `${r.at}.${r.column ?? ""}`) + word(r.marks.column), { wrap: "wrap", render: here }),
        col("d", "", (r: ColHop) => (r.way === "in" ? "from" : "to"), { wrap: "nowrap" }),
        col("o", "Other object and column", (r: ColHop) => `${r.other}.${r.other_column ?? ""}` + word(r.marks.other), { wrap: "wrap", render: (r: ColHop) =>
          !r.other_column ? <>{obj(r.other, null, null)} <span className="ae-muted">reads it</span></> : obj(r.other, r.other_column, r.marks.other) }),
        col("h", "How", (r: ColHop) => (r.how === "COPY" ? "copied by a write" : "read through a view"), { wrap: "nowrap" }),
        col("l", "Last", (r: ColHop) => r.last, { wrap: "nowrap" })]} />}
      <p className="ae-muted" style={{ marginTop: 8 }}><span className="ae-otag ae-sens-tag">Sensitive</span> tagged · <span className="ae-otag ae-maybe-tag">Maybe sensitive</span> not tagged, copied from or into a tagged column · <span className="ae-mono">&lt;/&gt;</span>: the SQL, with Snowflake's GET_LINEAGE up and down for each column</p>
    </Card>
  );
}

/** "Access for [person]": defaults to the signed-in user (the demo user on shared data). */
function For({ d }: { d: WhoPage }) {
  const c = useApp();
  const who = c.params.as ?? d.default_user ?? ""; // shared: empty until a person is picked
  const x = d.people.find((p) => p.name === who);
  const clear = x?.columns.filter((k) => k.state !== "masked").map((k) => k.column) ?? [];
  const masked = x?.columns.filter((k) => k.state === "masked").map((k) => k.column) ?? [];
  return (
    <section className="ae-forstrip" aria-label="Access for one person">
      <Pick label="Access for" value={who} width={200} what="users" onPick={(v) => c.set({ as: v })} />
      {!x ? <span className="ae-muted">{who ? `${who} has no access here.` : "Pick a person to see their access here."}</span> : <>
        <span className={`ae-lvl ae-lvl-${x.level}`}>{TITLE[x.level]}</span>
        {x.blocked && <span className="ae-blocked">blocked: {x.blocked}</span>}
        <span className="ae-privs">{x.privileges.join(" · ") || `through ${x.admin.join(", ")}`}</span>
        <span className="ae-muted">via</span><PathChips first={x.first} holder={x.holder} ways={x.ways} kinds={d.refs.kinds} />
        {x.columns.length > 0 && (
          <span className="ae-sens-word">
            {clear.length > 0 && `Sees ${clear.join(", ")} unmasked`}{clear.length > 0 && masked.length > 0 && " · "}{masked.length > 0 && `${masked.join(", ")} masked`}
          </span>
        )}
        <button type="button" className="ae-link" onClick={() => c.set({ show: "people", part: null, sel: x.name, by: null })}>How?</button>
      </>}
      {who && d.object.id && <UseLine name={d.object.id} user={who} />}
    </section>
  );
}

/** Used in the activity window though no grant reaches them: apart from the people and their counts. */
function UsedNoGrant({ d }: { d: WhoPage }) {
  const c = useApp();
  const u = d.used;
  if (!u?.rows.length) return null;
  const inside = d.object.type === "DATABASE" || d.object.type === "SCHEMA";
  type R = (typeof u.rows)[number];
  return (
    <Card help={HELP["obj.used_nogrant"]} title="Used it, no grant found" sub={`${plural(u.users, "user")} in ${u.days} days, not counted as having access${u.total > u.rows.length ? ` · first ${u.rows.length} of ${u.total} rows` : ""}`}>
      <DataTable csv="used_no_grant.csv" rows={u.rows} columns={[
        col("u", "User", (r: R) => r.user, { wrap: "nowrap", render: (r: R) => (
          <button type="button" className="ae-link ae-mono" title="Their use of it" onClick={() => c.set({ show: "activity", as: r.user, part: null })}>{r.user}</button>) }),
        col("h", "How", (r: R) => usedHow(r), { wrap: "wrap" }),
        col("q", "Queries", (r: R) => r.queries, { num: true }),
        ...(inside ? [col("o", "Objects", (r: R) => r.objects, { num: true })] : []),
        col("l", "Last", (r: R) => r.last, { wrap: "nowrap" })]} />
    </Card>
  );
}

/** The trace (pick a person, see the route) and the table of everyone; the tabs show the numbers between them. */
function List({ d, only }: { d: WhoPage; only: "trace" | "table" }) {
  const c = useApp();
  const o = useOpen(d.refs);
  const n = d.counts;
  const roles = c.params.by === "roles";
  const same = c.params.same ? c.params.same === "1" : d.object.type === "WAREHOUSE" || n.people > 12;
  const [q, setQ] = useState(c.params.wq ?? "");
  useEffect(() => { // the server searches every person; a moment after the last key
    const t = setTimeout(() => { if (q !== (c.params.wq ?? "")) c.set({ wq: q || null }); }, 300);
    return () => clearTimeout(t);
  }, [q]); // eslint-disable-line react-hooks/exhaustive-deps
  const hit = (name: string) => !q || name.toLowerCase().includes(q.toLowerCase());
  const rows: WhoEntry[] = roles ? d.roles : d.people;
  const sel = rows.find((x) => x.name === c.params.sel) ?? rows.find((x) => x.level !== "admin" && !x.blocked) ?? rows[0]; // first a route the graph draws
  const pick = (name: string) => c.set({ sel: name });
  const people = rows as WhoPerson[];
  const cols = d.columns.length > 0;
  const groupOf = (x: WhoEntry) => (same && !roles ? d.groups.find((g) => g.names.includes(x.name) && g.names.length > 1) : undefined);
  const list = rows.filter((x) => hit(x.name)).filter((x) => { const g = groupOf(x); return !g || g.names[0] === x.name; });
  const label = (x: WhoEntry) => { const g = groupOf(x); return g ? sameLabel(g.names, g.route) : x.name; };
  // a group's row speaks for everyone in it, not for its first person
  const login = (x: WhoPerson) => { const g = groupOf(x); return g ? (g.off ? `${g.off} of ${g.names.length} inactive` : "all active") : `${STATUS[x.status].toLowerCase()}${x.status === "never" ? "" : `, ${ago(x)}`}`; };
  const used = (x: WhoPerson) => (x.queries == null ? null : groupOf(x)?.queries ?? x.queries);
  const clear = (x: WhoPerson) => x.columns.filter((k) => k.state !== "masked").map((k) => k.column);
  const list2 = [...list.filter((x) => x.level !== "admin"), ...list.filter((x) => x.level === "admin")];
  const mates = sel && !roles ? groupOf(sel)?.names : undefined; // the picked row stands for a group: name them all
  const on = (x: WhoEntry) => sel?.name === x.name || (!!mates && mates[0] === x.name);
  if (only === "trace") return (
      <Card help={HELP["obj.pick"]} title={roles ? "Pick a role to see how it gets in" : "Pick a person to see how they get in"}
        right={<KindChips value={c.params.kinds} onPick={(v) => c.set({ kinds: v, sel: null })} />}>
        <div className="ae-who2">
          <ul className="ae-who2-list" aria-label={roles ? "Roles" : "People"}>
            {list2.slice(0, 40).map((x) => (
              <li key={x.name}><button type="button" aria-pressed={on(x)} className={on(x) ? "on" : ""} onClick={() => pick(x.name)}>
                <span className="ae-mono">{label(x)}</span><span className={`ae-lvl ae-lvl-${x.level}`}>{TITLE[x.level]}</span></button></li>
            ))}
            {list.length > 40 && <li className="ae-muted">+{(list.length - 40).toLocaleString("en-US")} more on the Who tab</li>}
          </ul>
          {sel ? <div className={mates ? "ae-who2-split" : undefined}>
            {mates && <div className="ae-who2-mates"><span className="ae-muted">{mates.length.toLocaleString("en-US")} people on this route (pick one for their path):</span>
              <NameList items={mates.map((m) => ({ key: m, label: m === sel.name ? `${m} (shown)` : m }))} max={12} onOpen={pick} /></div>}
            <How e={sel} d={d} role={roles} onOpen={o.open} /></div> : <p className="ae-muted">Nobody reaches it.</p>}
        </div>
      </Card>
  );
  return (
    <>
      <Card help={HELP["obj.side"]} title={roles ? `All ${n.roles.toLocaleString("en-US")} roles, side by side` : `All ${n.people.toLocaleString("en-US")}, side by side`}>
        <Fold label="People or roles, status, access kind, search" on={roles || !!d.st || !!q || !!c.params.same || !!c.params.kinds}>
          <div className="ae-row">
            <FilterChips label="Show" value={roles ? "roles" : "people"} onPick={(k) => c.set({ by: k === "roles" ? k : null, sel: null })}
              items={[{ key: "people", label: "People", count: n.people }, { key: "roles", label: "Roles", count: n.roles }]} />
            {!roles && n.people > 0 && <FilterChips label="People" value={d.st} onPick={(k) => c.set({ st: k || null, sel: null })}
              items={[{ key: "", label: "Everyone", count: n.people }, ...STATES.filter(([k]) => n.states[k]).map(([key, l]) => ({ key, label: l, count: n.states[key] ?? 0 }))]} />}
            <KindChips value={c.params.kinds} onPick={(v) => c.set({ kinds: v, sel: null })} />
          </div>
          <ListToolbar search={q} onSearch={setQ}>
            {!roles && <Toggle label="Group people with the same path" on={same} onPick={(v) => c.set({ same: v ? "1" : "0" })} />}
          </ListToolbar>
        </Fold>
        {n.blocked > 0 && <p className="ae-blocked" title="The privilege is there, but not USAGE on the database or schema: Snowflake refuses it">Blocked {n.blocked}: no USAGE on the database or schema</p>}
        {!rows.length ? <EmptyState title="Nobody">No user or role reaches this object (admin roles aside).</EmptyState> : roles ? (
          <DataTable rows={list as WhoRole[]} filter={false} columns={[
            col("r", "Role", (x: WhoRole) => x.name, { render: (x: WhoRole) => <button type="button" className="ae-link ae-mono" onClick={() => pick(x.name)}>{x.name}</button> }),
            col("c", "Can", (x: WhoRole) => TITLE[x.level], { render: (x: WhoRole) => <span className={`ae-lvl ae-lvl-${x.level}`} title={x.privileges.join(", ")}>{TITLE[x.level]}</span> }),
            col("k", "Kind", (x: WhoRole) => x.kind.replace("_", " ")), col("u", "Users", (x: WhoRole) => x.users, { num: true }),
            col("t", "Through", (x: WhoRole) => through(x), { wrap: "wrap" })]} />
        ) : (
          <DataTable rows={list as WhoPerson[]} filter={false} columns={[
            col("p", "Person", (x: WhoPerson) => label(x), { wrap: "wrap", render: (x: WhoPerson) => <><button type="button" className="ae-link ae-mono" title={groupOf(x)?.names.join(", ")} onClick={() => pick(x.name)}>{label(x)}</button>{x.service && <span className="ae-muted"> service</span>}</> }),
            col("c", "Can", (x: WhoPerson) => TITLE[x.level], { render: (x: WhoPerson) => <><span className={`ae-lvl ae-lvl-${x.level}`} title={x.privileges.join(", ")}>{TITLE[x.level]}</span>{x.blocked && <span className="ae-blocked"> blocked</span>}</> }),
            col("l", "Login", login, { wrap: "wrap", render: (x: WhoPerson) => <span className={(groupOf(x)?.off ?? (off(x) ? 1 : 0)) > 0 ? "ae-bad" : undefined}>{login(x)}</span> }),
            col("t", "Through", (x: WhoPerson) => through(x), { wrap: "wrap", render: (x: WhoPerson) => <span className="ae-mono">{through(x)}</span> }),
            ...(cols ? [col("s", "In clear", (x: WhoPerson) => clear(x).join(", ") || "none", { wrap: "wrap" as const, render: (x: WhoPerson) => (clear(x).length ? <Rows key={x.name} items={clear(x)} bad /> : <span className="ae-muted">none</span>) })] : []),
            col("q", `Used, ${c.meta.limits ? "60" : ""} days`, (x: WhoPerson) => used(x) ?? -1, { num: true, render: (x: WhoPerson) => (used(x) == null ? <span className="ae-muted">not read</span> : used(x) ? used(x)!.toLocaleString("en-US") : <span className="ae-muted">not recorded</span>) }),
          ]} />
        )}
        {(d.shown.people > people.length || d.shown.roles > d.roles.length) &&
          <p className="ae-muted">First {rows.length} of {roles ? d.shown.roles : d.shown.people}, the most access first: search to find the rest.</p>}
      </Card>
    </>
  );
}

/** The roles on the shortest way in, the person left out. */
const through = (x: WhoEntry) => x.path.slice(1, -1).join(" → ") || (x.level === "admin" ? "admin role" : "directly");

/** Each sensitive column: how many readers see it in the clear, and its masking policies. */
function ColumnsCard({ d }: { d: WhoPage }) {
  return (
    <Card help={HELP["obj.clear"]} title="Who sees each column in the clear">
      <ul className="ae-whocols">
        {d.columns.map((k) => (
          <li key={k.column}>
            <div><div className="ae-mono">{k.column}</div><div className="ae-muted">{k.tags.map(tagWord).filter(Boolean).join(", ") || (k.sensitive ? "sensitive" : "")}</div></div>
            <div className="ae-whocols-r">
              <MiniBar of={Math.max(1, k.clear.length + k.masked.length + k.unknown.length)} text={<span className={k.clear.length ? "ae-sens-word" : ""} title={k.clear.join(", ")}>{k.clear.length} of {k.clear.length + k.masked.length + k.unknown.length} who can read it see it</span>}
                parts={[{ key: "c", label: "See it in the clear", value: k.clear.length, cls: "high" }, { key: "m", label: "Masked", value: k.masked.length, cls: "keep" }, { key: "u", label: "Unknown", value: k.unknown.length, cls: "low" }]} />
              <div className="ae-muted">{k.policies.length ? `${k.policies.map((x) => x.split(".").pop()).join(", ")}${k.masked.length ? ` · masked for ${k.masked.length}` : ""}` : "No masking policy"}</div>
            </div>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function How({ e, d, role, onOpen }: { e: WhoEntry; d: WhoPage; role: boolean; onOpen: (id: string) => void }) {
  const c = useApp();
  const p = e as WhoPerson;
  const gone = !role && p.status === "disabled";
  const steps = stepsOf(e, d.refs.kinds, gone);
  const ch = changeOfPath(e.path, d.refs.kinds);
  const sum = gone ? "Disabled, but the grants are still there"
    : e.blocked ? `Blocked: ${e.blocked}, so Snowflake refuses the ${e.privileges.join(", ")}`
    : e.level === "admin" && !e.privileges.length ? "Through the roles granted to an admin role" : `${TITLE[e.level]}, ${plural(steps.length - 1, "step")} away`;
  return (
    <div className="ae-who2-how">
      <p><b className="ae-mono">{e.name}</b> <span className={`ae-lvl ae-lvl-${e.level}`}>{TITLE[e.level]}</span> <span className="ae-muted">{sum}</span></p>
      <div className="ae-route">
        {steps.map((s, i) => (
          <span key={i} className="ae-route-step">
            {i > 0 && <span className="ae-route-link" />}
            {(() => {
              const cls = `ae-route-node ae-route-${i === 0 ? (role ? d.refs.kinds[e.path[0]] ?? "group" : "user") : i === steps.length - 1 ? "object" : d.refs.kinds[e.path[i]] ?? "group"}`;
              const inner = <><span className="ae-mono">{s.name}</span><span className="ae-muted">{s.kind}</span></>;
              return e.path[i] === d.object.id ? <span className={cls} title={e.path[i]}>{inner}</span> // this page: no self-link
                : <button type="button" className={cls} onClick={() => onOpen(e.path[i])} title={e.path[i]}>{inner}</button>;
            })()}
          </span>
        ))}
      </div>
      {e.ways > 1 && <p className="ae-muted">{plural(e.ways, "way")} lead here, so removing one role may not remove the access.</p>}
      <div className="ae-how-links">
        {d.object.id && <button type="button" className="ae-btn ae-btn-s" onClick={() => c.nav("check", { [role ? "role" : "name"]: e.name, obj: d.object.id!, ...doOf(e.level) })}>Open in Check access</button>}
        {role && <button type="button" className="ae-link" onClick={() => c.nav("access", { role: e.name })}>Open the role</button>}
        {ch && <WhatIfButton ch={[ch]} />}
      </div>
    </div>
  );
}

/** One part of the object page (ObjectDetail) for the same object, inside this screen. */
function Detail({ id, part }: { id: string; part: string }) {
  const c = useApp();
  const { show: _s, as: _a, sel: _l, by: _b, same: _m, part: _p, ...rest } = c.params;
  return (
    <div className="ae-embed">
      <AppCtx.Provider value={{ ...c, params: { ...rest, name: id } }}><ObjectDetail part={part} /></AppCtx.Provider>
    </div>
  );
}

const unuser = (u: string) => u.replace(/ \(user\)$/, "");

/** One admin role in the banner: its users counted, the first 3 named; the paths open on demand. */
function AdminRoleLine({ g, refs }: { g: ObjectPage["admin_roles"][number]; refs: ObjectPage["refs"] }) {
  const rest = g.users - g.first.length;
  return (
    <span className="ae-adm-role">
      <span className="ae-pchip ae-pchip-admin">{g.role}</span>
      <span>{plural(g.users, "user")}</span>
      <span className="ae-adm-users">{g.first.map((u) => <NameLink key={u} id={u} refs={refs} label={unuser(u)} />)}</span>
      <details>
        <summary className="ae-link">{rest > 0 ? `+${rest} more · ` : ""}Show {plural(g.total, "path")}</summary>
        {g.paths.map((p, i) => <span key={i} className="ae-fd-path"><PathCell path={p} refs={refs} /><WhatIfButton ch={[{ op: "revoke_role_from_user", role: p[1], user: unuser(p[0]) }]} /></span>)}
        {g.total > g.paths.length && <p className="ae-muted">First {g.paths.length} of {g.total} paths.</p>}
      </details>
    </span>
  );
}

/** Admin preset: the Risks & fixes "Admin holders" table (admin roles and account privileges). */
function AdminDetail() {
  const c = useApp();
  const s = useApi<RulesPage>("rules", { view: c.view, builtin: c.params.builtin });
  return <Load s={s}>{(r) => <Card help={HELP["obj.admins"]} title="People with admin roles or account privileges" scroll><AdminTable admins={r.admins} refs={r.refs} /></Card>}</Load>;
}

type AdminRow = { admin: string[]; unknown: string[]; real: boolean; cells: Record<string, { has: boolean; admin: string | null }> };

/** Users × privileges, Admin column: the admin roles held; "all, via X" when nothing else shows what they give here. */
export const adminText = (r: AdminRow) =>
  !Object.values(r.cells).some((x) => x.has) && r.unknown.length ? `all, via ${r.unknown.join(", ")}` : r.admin.join(", ");

export const adminTitle = (r: AdminRow) =>
  adminText(r).startsWith("all") ? `${r.unknown.join(", ")}: no role link or grant of it is in the snapshot, so which privileges it gives here is not known; an admin role may hold every role`
    : Object.values(r.cells).some((x) => x.admin) ? `Admin role: cells marked "admin" come through ${r.admin.join(", ")} and the roles it holds`
    : `Holds ${r.admin.join(", ")}${r.real ? "" : "; no role it holds reaches this object"}`;

/** One part of the object page as a tab of screen 2: summary (Overview: counts, owner, graph of the paths in), who
 * (By path), users (Users × privileges), sees (By role), sens (Sensitivity). */
export function ObjectDetail({ part }: { part: string }) {
  const c = useApp();
  const name = c.params.name ?? "";
  const [tab, setTab] = useState("all");
  // no name: the server picks the first object of the type (as app.py)
  const s = useApi<ObjectPage>("object", { ...apiParams(c), name });
  const op = useOpen(s.data?.refs);
  return (
    <>
      <Head title="Object" sub="Who can reach a table, view or other object, and how." />
      {part === "users" && <Controls>
        <Tog label="Active users only" on={c.params.active === "1"} onPick={(v) => c.set({ active: v ? "1" : null })} />
        <Tog label="Users only" on={c.params.users === "1"} onPick={(v) => c.set({ users: v ? "1" : null })} />
        {s.data && <Sel label="Privilege" value={c.params.priv ?? ""} onPick={(v) => c.set({ priv: v })}
          options={[["", "Any"], ...s.data.object.privileges.map((p): [string, string] => [p, p])]} />}
      </Controls>}
      <Load s={s}>{(d) => {
        const o = d.object, k = d.kpis;
        return (
          <>
            {part === "summary" && <>  {/* the counts, owner, admin reach and paths diagram; the other parts are tables */}
              <CutBanner capped={d.capped} />
              <GraphCard help={HELP["obj.graph"]} g={d.graph} refs={d.refs} title="Every way in" />
              <Fold label="Owner, admin roles, filters" on={c.params.active === "1" || c.params.users === "1" || !!c.params.priv}>
              <Controls>
                <Tog label="Active users only" on={c.params.active === "1"} onPick={(v) => c.set({ active: v ? "1" : null })} />
                <Tog label="Users only" on={c.params.users === "1"} onPick={(v) => c.set({ users: v ? "1" : null })} />
                <Sel label="Privilege" value={c.params.priv ?? ""} onPick={(v) => c.set({ priv: v })} options={[["", "Any"], ...d.object.privileges.map((p): [string, string] => [p, p])]} />
              </Controls>
              <Card>
                <KpiRow items={[
                  { label: "Users with access", value: k.people + k.disabled + k.service + k.admin, caption: `${k.people} people · ${k.disabled} disabled · ${k.service} service · ${k.admin} only through an admin role`, tone: k.admin ? "bad" : null },
                  { label: "Read / Write / Own", value: `${k.read} / ${k.write} / ${k.own}` },
                  { label: "Roles on the way", value: k.roles, caption: `${k.direct} direct ${k.direct === 1 ? "holder" : "holders"}` },
                  { label: "Longest chain", value: k.longest },
                ]} />
                {k.owners.length > 0 && <p>Owner: <Chips items={k.owners.map((r) => ({ id: r, kind: "technical" }))} /></p>}
                {k.owner_note && <p className="ae-muted">{k.owner_note}</p>}
                {k.deployers.length > 0 && <p>Deployed by: <Chips items={k.deployers.map((r) => ({ id: r, kind: "user" }))} /></p>}
              </Card>
              {d.admin_roles.length > 0 && <Banner tone="bad" title={`Admin roles reach this object: ${d.admin_users} user(s)`} lines={d.admin_roles.slice(0, 3).map((g) => <AdminRoleLine key={g.role} g={g} refs={d.refs} />)}>
                {d.admin_roles.length > 3 && <button type="button" className="ae-link" onClick={() => c.nav("object", { preset: "admin" })}>Every path: Who holds an admin role</button>}
              </Banner>}
              </Fold>
            </>}
            {part === "sens" && d.sensitivity && (
              <Card help={HELP["obj.sensitivity"]} title="Sensitivity" sub={`${d.sensitivity.readers.people + d.sensitivity.readers.admin + d.sensitivity.readers.service} can read it: ${d.sensitivity.readers.people} people, ${d.sensitivity.readers.service} service, ${d.sensitivity.readers.admin} as admin`}>
                <Chips items={d.sensitivity.object_tags.map((t) => ({ id: t.label, title: t.origin, tone: t.sensitive ? "bad" : null }))} />
                {d.sensitivity.row_policies.map((p) => (
                  <p key={p.name}><strong>Row policy {p.name}</strong> on {p.args}: <code>{p.text}</code>{!p.from_text && <span className="ae-muted"> (condition unknown)</span>}</p>
                ))}
                {d.sensitivity.columns.length > 0 && (
                  <DataTable csv={`${o.name}_columns.csv`} rows={[...d.sensitivity.columns].sort((x: any, y: any) => x.masking.length - y.masking.length)} maxHeight={320} filter={false}
                    columns={[col("c", "Column", (r: any) => r.column),
                      col("t", "Tags", (r: any) => r.tags.map((t: any) => t.label).join(", "), { wrap: "wrap" }),
                      col("m", "Masking", (r: any) => (r.masking.length ? r.masking.join(", ") : "Not protected: no masking policy"), { wrap: "wrap",
                        render: (r: any) => (r.masking.length ? r.masking.join(", ") : <span className="ae-bad">Not protected: no masking policy</span>) }),
                      col("e", "Who sees it in clear", (r: any) => (r.unmasked_everyone ? `all ${d.sensitivity!.readers.people + d.sensitivity!.readers.admin + d.sensitivity!.readers.service}` : r.clear_known ? r.clear_for.map((x: any) => x.role).join(", ") : "unknown"), { wrap: "wrap" })]} />
                )}
                {Object.entries(d.sensitivity.policy_text).map(([n, t]) => <details key={n}><summary>{n}</summary><pre className="ae-code">{t}</pre></details>)}
              </Card>
            )}
            {part === "users" && <Card help={HELP["obj.users"]} title="Users" sub="Every user, with what they can do here" scroll
              right={c.view === "shared" && <button type="button" className="ae-btn" onClick={() => c.nav("review", { show: "grid", object: o.id, columns: "privileges" })}>Review people × privileges</button>}>
              <PagedTable path="object" at="m_offset" total={d.matrix.total} offset={d.matrix.offset} pick={(x: ObjectPage) => x.matrix.rows}
                csv={`${o.name}_users.csv`} rows={d.matrix.rows}
                columns={[
                  col("u", "User", (r: MatrixRow) => r.user, { render: (r: MatrixRow) => <NameLink id={r.user} refs={d.refs} /> }),
                  col("t", "Type", (r: MatrixRow) => r.type),
                  col("s", "Status", (r: MatrixRow) => r.status, { render: (r: MatrixRow) => (r.flags.status ? <span className="ae-bad" title={r.flags.status}>{r.status}</span> : r.status) }),
                  col("adm", "Admin", (r: MatrixRow) => adminText(r), { render: (r: MatrixRow) => (r.admin.length ? <span className="ae-bad" title={adminTitle(r)}>{adminText(r)}</span> : null), wrap: "nowrap" }),
                  ...d.matrix.privs.map((p) => col(p, p, (r: MatrixRow) => (r.cells[p]?.has ? 1 : 0),
                    { render: (r: MatrixRow) => { const x = r.cells[p], why = r.flags[p];
                      return x?.has ? <span className={why ? "ae-bad" : undefined} title={why ? `${why}. ${x.title}` : x.title}>{x.owner ? "owner" : `D${x.depth ?? ""}`}{x.admin && " admin"}</span> : null; } })),
                  ...d.matrix.sensitive_cols.map((cn) => col(`c_${cn}`, cn, (r: MatrixRow) => r.seen[cn]?.state ?? "",
                    { render: (r: MatrixRow) => (r.seen[cn] ? StateTag(r.seen[cn]) : null) })),
                  ...(d.matrix.row_policy ? [col("rows", "Rows", (r: MatrixRow) => r.rows_state?.state ?? "", { render: (r: MatrixRow) => (r.rows_state ? StateTag(r.rows_state) : null) })] : []),
                  col("d", "Depth", (r: MatrixRow) => r.depth ?? "", { num: true }), col("n", "Paths", (r: MatrixRow) => r.paths, { num: true }),
                  pathCol<MatrixRow>(d.refs, "Shortest path"),
                ]} />
            </Card>}
            {part === "sees" && d.sees && (
              <Card help={HELP["obj.roles_see"]} title="What each role sees" sub="Columns clear or masked, rows all or filtered, per role that can read the object" scroll>
                <DataTable csv={`${o.name}_role_view.csv`} rows={d.sees.rows}
                  columns={[col("r", "Role", (r: any) => r.role, { render: (r: any) => <NameLink id={r.role} refs={d.refs} /> }),
                    ...(d.sees.row_policy ? [col("rows", "Rows", (r: any) => r.rows.state, { render: (r: any) => StateTag(r.rows) })] : []),
                    ...d.sees.cols.map((cn) => col(cn, cn, (r: any) => r.columns.find((x: any) => x.column === cn)?.state ?? "",
                      { render: (r: any) => { const x = r.columns.find((y: any) => y.column === cn); return x ? StateTag(x) : null; } }))]} />
              </Card>
            )}
            {part === "who" && (
              <Card help={HELP["obj.bypath"]} title="By path" sub="Users and roles that come in through the same chain are one row" right={
                <FilterChips label="Show" value={tab} onPick={setTab} items={d.tabs.map((t) => ({ key: t.key, label: t.label, count: t.count }))} />}>
                <GroupedGrantees key={tab} params={{ ...apiParams(c), name: o.id, tab }} total={d.tabs.find((t) => t.key === tab)?.count ?? 0}
                  kinds={d.refs.kinds} onOpen={op.open} csv={`${o.name}_grantees_${tab}.csv`} />
              </Card>
            )}
          </>
        );
      }}</Load>
    </>
  );
}
