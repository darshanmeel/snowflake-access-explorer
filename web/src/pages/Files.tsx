// An object's files and runs, in its Activity log: who changed it (procedure, task or direct, from ACCESS_HISTORY's
// OBJECTS_MODIFIED), its files per day against their usual pattern (TBL_ACCESS_FILES: registrations, loads, directory
// writes, Snowpipe; counts only, no file names), file commands on a stage (REMOVE deletes real files), and for a
// procedure or task the tables it reads and writes. A page signal, not a rule.
import { useState } from "react";
import type { ActivityPage, ChangedBy, FileCmd, FileRow, FilesCard, RunObject, StripDay } from "../api/types";
import { Banner, Card, DataTable, DayStrip, Fold, PatternTag, StripKey } from "../components";
import { col, SqlBox } from "./common";
import { HELP } from "./help";

type Open = (k: "object" | "user" | "role", v: string) => void;
const fmt = (n: number) => n.toLocaleString("en-US");
const plural = (n: number, w: string) => `${fmt(n)} ${w}${n === 1 ? "" : "s"}`;
const tail2 = (v: string) => v.split(".").slice(-2).join(".");
const hh = (h: number) => `${String(h).padStart(2, "0")}:00`;

/** 1.2 GB, 36 MB, 512 B. */
export function size(b: number): string {
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0, v = b;
  while (v >= 1000 && i < u.length - 1) { v /= 1000; i++; }
  return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)} ${u[i]}`;
}

export const SOURCE_WORD: Record<string, string> = { REGISTRATION: "external table refresh", COPY: "COPY / Snowpipe load",
  DIRECTORY: "written to the stage", PIPE: "Snowpipe" };
const KIND_WORD = { procedure: "Procedure", task: "Task", direct: "Direct" } as const;

/** Every section the object's Activity adds for files and runs; nothing when it has none. */
export function FileSections({ d, open }: { d: ActivityPage; open: Open }) {
  return (
    <>
      {(d.changed_by?.length ?? 0) > 0 && <ChangedByCard list={d.changed_by!} open={open} />}
      {d.files && <FilesCardView f={d.files} name={d.name} />}
      {(d.file_cmds?.length ?? 0) > 0 && <FileCmdsCard cmds={d.file_cmds!} days={d.days ?? 60} name={d.name} />}
      {d.runs && <RunsCard runs={d.runs} name={d.name} open={open} />}
    </>
  );
}

/** Who changed it: one block per procedure, task or direct writer, most queries first; the session SQL of its newest run. */
export function ChangedByCard({ list, open }: { list: ChangedBy[]; open: Open }) {
  const [all, setAll] = useState(false);
  const shown = all ? list : list.slice(0, 3);
  return (
    <Card help={HELP["activity.changed_by"]} title={`Changed by · ${list.length}`}
      sub="Writes and DDL per procedure, task or direct statement, from what Snowflake recorded as modified (never from query text); times in UTC">
      <div className="ae-runby">
        {shown.map((b) => <RunBy key={`${b.kind}|${b.name}`} b={b} open={open} />)}
      </div>
      {list.length > 3 && <button type="button" className="ae-link" onClick={() => setAll(!all)}>{all ? "Show fewer" : `+${list.length - 3} more`}</button>}
    </Card>
  );
}

function RunBy({ b, open }: { b: ChangedBy; open: Open }) {
  const r = b.rows, runs = b.queries;
  return (
    <section aria-label={`${KIND_WORD[b.kind]} ${b.name ?? ""}`}>
      <div className="ae-row">
        <span className="ae-otag">{KIND_WORD[b.kind]}</span>
        {b.name ? <button type="button" className="ae-link ae-mono ae-wrap" title={b.name} onClick={() => open("object", b.name!)}>{b.name}</button>
          : <span className="ae-muted">statements run straight from a client</span>}
        {b.task && b.task !== b.name && <span className="ae-muted">run by task <button type="button" className="ae-link ae-mono" onClick={() => open("object", b.task!)}>{tail2(b.task)}</button></span>}
      </div>
      <dl>
        <dt>Statements</dt><dd>{b.types.map(([t, n]) => `${t.toLowerCase().replace(/_/g, " ")} ${fmt(n)}`).join(" · ")}</dd>
        {b.ops.length > 0 && <><dt>DDL</dt><dd>{b.ops.map(([t, n]) => `${t} ${fmt(n)}`).join(" · ")}</dd></>}
        <dt>How often</dt><dd>{fmt(b.per_day)} a day on {plural(b.days, "day")} ({plural(runs, "statement")}){b.hours.length > 0 && <>, usually at {b.hours.map(hh).join(", ")} UTC</>}</dd>
        <dt>Rows</dt><dd>{fmt(r.inserted)} inserted · {fmt(r.updated)} updated · {r.deleted ? <b className="ae-bad">{fmt(r.deleted)} deleted</b> : "0 deleted"}</dd>
        <dt>Time</dt><dd>{fmt(b.seconds)} s in all{runs ? `, ${(b.seconds / runs).toFixed(1)} s a statement` : ""}</dd>
        <dt>Role</dt><dd className="ae-mono">{b.roles.join(", ")}</dd>
        <dt>Warehouse</dt><dd className="ae-mono">{b.warehouses.join(", ") || "–"}</dd>
        <dt>Called by</dt><dd>{b.users.map((u, i) => <span key={u}>{i > 0 && ", "}<button type="button" className="ae-link ae-mono" onClick={() => open("user", u)}>{u}</button></span>)}</dd>
        <dt>Last</dt><dd>{b.last} UTC</dd>
      </dl>
      {b.session_sql && <Fold label="Steps of its newest run: session SQL to run yourself">
        <p className="ae-muted ae-small">The snapshot keeps only the newest session id, not the steps of a run. Run this read-only query in a worksheet; it returns statement types, status and query ids, and only the name a CALL ran, never the query text.</p>
        <SqlBox sql={b.session_sql} />
      </Fold>}
    </section>
  );
}

/** An object's files: each usual pattern with a day strip, totals per source and action, then day by day. */
export function FilesCardView({ f, name }: { f: FilesCard; name: string }) {
  type T = FilesCard["totals"][number];
  const states = [...new Set(f.patterns.flatMap((p) => p.strip.map((x) => x.state)))] as StripDay["state"][];
  return (
    <Card help={HELP["activity.files"]} title={<>Files {f.pill && <PatternTag p={f.pill} />}</>}
      sub={`Files per UTC day over the last ${f.days} days, counts only (no file names): external table refreshes, COPY and Snowpipe loads, writes to a stage with a directory table`}>
      {f.note && <Banner tone="warn" title="Files partly read" lines={[f.note]} />}
      {f.patterns.length > 0 ? <div className="ae-pats">
        {f.patterns.map((p) => (
          <div key={p.label} className="ae-pat">
            <div><b>{p.label[0].toUpperCase() + p.label.slice(1)}</b> <PatternTag p={{ state: p.state, label: p.label, text: p.text }} /></div>
            <div><DayStrip strip={p.strip} label={p.label} /><div className="ae-muted ae-small">{p.text}{p.rows ? ` · ${fmt(p.rows)} rows/day` : ""}</div></div>
          </div>))}
        <StripKey states={states} />
      </div> : <p className="ae-muted">Under 3 days of files: no usual pattern yet.</p>}
      {f.totals.length > 0 && <DataTable csv={`${name}_files.csv`} rows={f.totals} filter={false} rowTone={(t) => (t.danger ? "bad" : null)} columns={[
        col<T>("source", "Source", (t) => SOURCE_WORD[t.source] ?? t.source, { wrap: "nowrap" }),
        col<T>("action", "Action", (t) => t.action, { wrap: "nowrap", render: (t) => t.danger ? <span className="ae-danger">{t.action.toLowerCase().replace(/_/g, " ")}</span> : t.action.toLowerCase().replace(/_/g, " ") }),
        col<T>("target", "Into", (t) => t.target ?? "", { wrap: "wrap", render: (t) => t.target ? <span className="ae-mono" title={t.target}>{tail2(t.target)}</span> : "" }),
        col<T>("via", "Pipe", (t) => t.via ?? "", { wrap: "wrap", render: (t) => t.via ? <span className="ae-mono" title={t.via}>{tail2(t.via)}</span> : "" }),
        col<T>("files", "Files", (t) => t.files, { num: true }),
        col<T>("bytes", "Size", (t) => t.bytes, { num: true, render: (t) => size(t.bytes) }),
        col<T>("rows", "Rows", (t) => t.rows, { num: true }),
        col<T>("days", "Days", (t) => t.days, { num: true }),
        col<T>("last", "Last", (t) => t.last, { wrap: "nowrap" }),
      ]} />}
      {f.rows.length > 0 && <Fold label={`Day by day · ${f.total > f.rows.length ? `the newest ${fmt(f.rows.length)} of ${fmt(f.total)}` : fmt(f.rows.length)} rows`}>
        <DataTable csv={`${name}_files_by_day.csv`} rows={f.rows} limit={25} rowTone={(r) => (r.danger ? "bad" : null)} columns={[
          col<FileRow>("day", "Day", (r) => r.day, { wrap: "nowrap" }),
          col<FileRow>("source", "Source", (r) => SOURCE_WORD[r.source] ?? r.source, { wrap: "nowrap" }),
          col<FileRow>("action", "Action", (r) => r.action.toLowerCase().replace(/_/g, " "), { wrap: "nowrap" }),
          col<FileRow>("object", "Object", (r) => r.object, { wrap: "wrap", render: (r) => <span className="ae-mono" title={r.object}>{tail2(r.object)}</span> }),
          col<FileRow>("target", "Into", (r) => r.target ?? "", { wrap: "wrap", render: (r) => r.target ? <span className="ae-mono" title={r.target}>{tail2(r.target)}</span> : "" }),
          col<FileRow>("files", "Files", (r) => r.files, { num: true }),
          col<FileRow>("bytes", "Size", (r) => r.bytes, { num: true, render: (r) => size(r.bytes) }),
          col<FileRow>("rows", "Rows", (r) => r.rows ?? "", { num: true }),
          col<FileRow>("hours", "Hours (UTC)", (r) => Object.keys(r.hours).map((h) => hh(+h)).join(" "), { wrap: "wrap" }),
          col<FileRow>("last", "Last", (r) => r.last ?? "", { wrap: "nowrap" }),
        ]} />
      </Fold>}
    </Card>
  );
}

/** LIST, REMOVE, PUT, GET and unloads on a stage, per command, with a square per day it ran. */
export function FileCmdsCard({ cmds, days, name }: { cmds: FileCmd[]; days: number; name: string }) {
  const strip = (c: FileCmd): StripDay[] => c.daily.map((n, i) => ({ day: `day ${i + 1} of ${days}`, state: n ? (c.danger ? "failed" : "ok") : "off", n, bad: 0, rows: null, first: null }));
  return (
    <Card help={HELP["activity.file_commands"]} title="File commands on this stage"
      sub={`Successful LIST, REMOVE, PUT, GET and unloads naming the stage, last ${days} days (QUERY_HISTORY, the stage name cut out inside Snowflake). REMOVE deletes real files.`}>
      <DataTable csv={`${name}_file_commands.csv`} rows={cmds} filter={false} rowTone={(c) => (c.danger ? "bad" : null)} columns={[
        col<FileCmd>("command", "Command", (c) => c.command, { wrap: "nowrap", render: (c) => c.danger ? <span className="ae-danger" title="Deletes files from the stage">{c.command} · deletes files</span> : c.command }),
        col<FileCmd>("queries", "Runs", (c) => c.queries, { num: true }),
        col<FileCmd>("days", "Days", (c) => c.days, { num: true }),
        col<FileCmd>("daily", "Per day", (c) => c.daily.join(" "), { render: (c) => <DayStrip strip={strip(c)} label={c.command} /> }),
        col<FileCmd>("users", "Users", (c) => c.users.join(", "), { wrap: "wrap" }),
        col<FileCmd>("roles", "Roles", (c) => c.roles.join(", "), { wrap: "wrap" }),
        col<FileCmd>("last", "Last", (c) => c.last, { wrap: "nowrap" }),
      ]} />
    </Card>
  );
}

/** A procedure or task: the tables it wrote and read (its own statements, and the sources of its copies). */
export function RunsCard({ runs, name, open }: { runs: RunObject[]; name: string; open: Open }) {
  return (
    <Card help={HELP["activity.runs"]} title={`What it reads and writes · ${runs.length}`}
      sub="Statements this procedure or task ran, from ACCESS_HISTORY's root query: writes first, then the tables its copies read">
      {runs.length ? <DataTable csv={`${name}_runs_on.csv`} rows={runs} filter={runs.length > 10} columns={[
        col<RunObject>("object", "Object", (r) => r.object, { wrap: "wrap", render: (r) => <button type="button" className="ae-link ae-mono ae-wrap" onClick={() => open("object", r.object)}>{r.object}</button> }),
        col<RunObject>("action", "Action", (r) => r.action.toLowerCase(), { wrap: "nowrap" }),
        col<RunObject>("types", "Statements", (r) => r.types.join(", ").toLowerCase().replace(/_/g, " "), { wrap: "wrap" }),
        col<RunObject>("queries", "Queries", (r) => r.queries, { num: true }),
        col<RunObject>("days", "Days", (r) => r.days, { num: true }),
        col<RunObject>("last", "Last", (r) => r.last, { wrap: "nowrap" }),
      ]} /> : <p className="ae-muted">No statement it ran touched a table in the activity window.</p>}
    </Card>
  );
}
