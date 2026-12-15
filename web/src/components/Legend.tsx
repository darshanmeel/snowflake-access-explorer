// Legend for a lane graph: box kinds, line styles, marks. Always drawn next to a graph.
import type { Graph } from "../api/types";
import { FRESH, EDGE, KIND_LABEL, OTYPE, PCLASS, TOKENS, edgeColor, kindStyle, type ThemeName } from "./theme";
import { GROUP_KINDS } from "./graphs";
import { ActiveTag, PatternTag } from "./visuals";

const MARK_LABEL: Record<string, string> = { sensitive: "Sensitive", disabled: "Disabled user", bad: "Admin / finding", stack: "Stacked: same path" };
export const SEVERITY_ORDER = ["Critical", "High", "Medium", "Low"] as const;

/** Only what this drawing has: its box kinds, line styles, marks and the severities of its rule badges. */
export function Legend({ legend, theme = "light", severities }: { legend: Graph["legend"]; theme?: ThemeName; severities?: readonly string[] }) {
  const t = TOKENS[theme];
  const kinds = [...new Set(legend.kinds)];
  const edges = [...new Set(legend.edges)];
  const sevs = severities ?? (legend.rules ? SEVERITY_ORDER : []);
  return (
    <div className="ae-legend" style={{ color: t.muted }}>
      {kinds.map((k) => {
        const s = kindStyle(t, k);
        const group = GROUP_KINDS.has(k);
        return (
          <span key={k} className="ae-legend-item">
            {k === "database_role" ? (
              <svg width="22" height="14" viewBox="0 0 22 14" aria-hidden>
                <path d="M1 1 H16 L21 6 V13 H1 Z" fill={s.bg} stroke={s.border} strokeWidth="1.3" />
                <path d="M16 1 V6 H21" fill="none" stroke={s.border} strokeWidth="1" />
              </svg>
            ) : (
              <span className="ae-swatch" style={{
                background: s.bg, borderColor: s.border, borderStyle: s.dash, borderWidth: 1.5,
                borderRadius: k === "user" ? 999 : k === "object" ? "6px / 5px" : 3,
                boxShadow: group ? `2px 2px 0 -1px ${s.bg}, 2px 2px 0 0 ${s.border}, 4px 4px 0 -1px ${s.bg}, 4px 4px 0 0 ${s.border}` : undefined,
                width: group ? 18 : undefined, height: group ? 10 : undefined, marginRight: group ? 4 : undefined,
              }} />
            )}
            {KIND_LABEL[k] ?? k}
          </span>
        );
      })}
      {edges.map((c) => <EdgeSample key={c} cls={c} label={PCLASS[c] ?? c} theme={theme} />)}
      {legend.back && <EdgeSample cls="back" label={PCLASS.back} theme={theme} />}
      {legend.marks.map((m) => (
        <span key={m} className="ae-legend-item">
          {m === "sensitive" && <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke={t.bad_ink} strokeWidth="2.4" aria-hidden><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>}
          {m === "disabled" && <span style={{ textDecoration: "line-through", opacity: 0.6 }} aria-hidden>abc</span>}
          {MARK_LABEL[m] ?? m}
        </span>
      ))}
      {sevs.length > 0 && <span className="ae-legend-item">{sevs.map((v) => <span key={v} className={`ae-sevpill ae-sev-${v}`}>{v}</span>)} rules broken (click opens them)</span>}
    </div>
  );
}

/** The lineage graph's legend: a box per object type drawn, the two kinds of hop, the sensitive mark. */
export function LineageLegend({ graph, theme = "light" }: { graph: Graph; theme?: ThemeName }) {
  const t = TOKENS[theme];
  const types = [...new Set(graph.nodes.filter((n) => n.kind === "object").map((n) => n.type ?? "OBJECT"))].sort();
  const has = (c: string) => graph.edges.some((e) => e.cls === c);
  return (
    <details className="ae-key"><summary>Key: colours, borders and lines</summary>
    <div className="ae-legend" style={{ color: t.muted }}>
      {types.map((ty) => {
        const [bg, border] = OTYPE[theme][ty] ?? [kindStyle(t, "object").bg, kindStyle(t, "object").border];
        return <span key={ty} className="ae-legend-item"><span className="ae-swatch" style={{ background: bg, borderColor: border, borderStyle: "solid", borderWidth: 1.5, borderRadius: "6px / 5px" }} />{ty.toLowerCase()}</span>;
      })}
      <span className="ae-legend-item"><span className="ae-swatch" style={{ background: "transparent", borderColor: t.ink, borderStyle: "solid", borderWidth: 3, borderRadius: "6px / 5px" }} />picked (thick border)</span>
      {graph.lanes.some((l) => /before/.test(l.label)) && <span className="ae-legend-item"><span className="ae-swatch" style={{ background: "transparent", borderColor: t.warn_ink, borderStyle: "solid", borderWidth: 2.5, borderRadius: "6px / 5px" }} />upstream</span>}
      {graph.lanes.some((l) => /after/.test(l.label)) && <span className="ae-legend-item"><span className="ae-swatch" style={{ background: "transparent", borderColor: t.accent, borderStyle: "solid", borderWidth: 2.5, borderRadius: "6px / 5px" }} />downstream</span>}
      {has("use") && <EdgeSample cls="use" label={graph.edges.some((e) => e.link) ? "defined (a view or stream on it; a stage's files read by an external table or pipe, a pipe loading a table)" : "defined (a view or stream on it)"} theme={theme} />}
      {has("write") && <EdgeSample cls="write" label="copied" theme={theme} />}
      {has("join") && <EdgeSample cls="join" label="joined or filtered on" theme={theme} />}
      {has("late") && <EdgeSample cls="late" label="late: source loaded after it" theme={theme} />}
      {graph.nodes.some((n) => n.fresh) && <span className="ae-legend-item">last load:{Object.entries(FRESH).map(([k, [tok, word]]) =>
        <span key={k} className="ae-legend-item" title={word}><span className="ae-fresh-key" style={{ background: k === "none" ? "transparent" : t[tok] as string, borderColor: t[tok] as string }} />{k === "none" ? "none seen" : k}</span>)}</span>}
      {graph.nodes.some((n) => n.active && n.active.state !== "unknown") && <span className="ae-legend-item">read in 6 months:
        <ActiveTag a={{ state: "active", last: null, text: "read <last date>" }} full />
        <ActiveTag a={{ state: "inactive", last: null, text: "not read in 6 months" }} full /></span>}
      {graph.nodes.some((n) => n.pattern) && <span className="ae-legend-item">files or writes against their usual pattern:
        <PatternTag p={{ state: "ok", label: "", text: "as usual: daily" }} full />
        <PatternTag p={{ state: "warn", label: "", text: "missed, late or unusual volume" }} full />
        <PatternTag p={{ state: "bad", label: "", text: "failures" }} full /></span>}
      {graph.nodes.some((n) => n.run) && <span className="ae-legend-item"><span className="ae-swatch" style={{ background: OTYPE[theme].PROCEDURE[0], borderColor: OTYPE[theme].PROCEDURE[1], borderStyle: "dashed", borderWidth: 1.5, borderRadius: "6px / 5px" }} />procedure or task that ran the copy (Run by)</span>}
      {graph.edges.some((e) => e.runs?.length) && <span className="ae-legend-item"><span className="ae-run-label ae-run-key">via SP · 24/day</span>copy run by a procedure or task</span>}
      {graph.nodes.some((n) => n.off) && <span className="ae-legend-item">faded: outside the Read in 6 months filter</span>}
      {graph.nodes.some((n) => n.kind === "schema_group" || n.kind === "database_group") && <span className="ae-legend-item">
        <span className="ae-swatch" style={{ background: kindStyle(t, "schema_group").bg, borderColor: kindStyle(t, "schema_group").border, borderStyle: "solid", borderWidth: 1.5, borderRadius: 4 }} />schema box: click opens it</span>}
      {graph.nodes.some((n) => n.marks.includes("sensitive")) && <span className="ae-legend-item">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke={t.bad_ink} strokeWidth="2.4" aria-hidden><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>{MARK_LABEL.sensitive ?? "sensitive"}</span>}
    </div></details>
  );
}

function EdgeSample({ cls, label, theme }: { cls: string; label: string; theme: ThemeName }) {
  const t = TOKENS[theme];
  const [, w, dash, double] = EDGE[cls] ?? EDGE.inherit;
  const color = edgeColor(t, cls);
  return (
    <span className="ae-legend-item">
      <svg width="30" height="12" viewBox="0 0 30 12" aria-hidden>
        <line x1="1" y1="6" x2="29" y2="6" stroke={color} strokeWidth={double ? w + 2 : w} strokeDasharray={dash} />
        {double && <line x1="1" y1="6" x2="29" y2="6" stroke={t.panel} strokeWidth={Math.max(1, w - 1.5)} strokeDasharray={dash} />}
      </svg>
      {label}
    </span>
  );
}
