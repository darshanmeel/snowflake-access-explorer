// Small drawings shared by the screens: the Compare overlap, a grant as two boxes and a + / - link (What changed),
// a path with the link a change cuts crossed out (What if, change plan). Plain SVG / CSS on the --ae-* variables.
import { useState, type ReactNode } from "react";
import type { Active, PatternPill, StripDay } from "../api/types";

/** Two circles: what only A has, what both have (different / the same), what only B has. */
export function Overlap({ a, b, onlyA, onlyB, different, same, onPick }: {
  a: string; b: string; onlyA: number; onlyB: number; different: number; same: number; onPick?: () => void;
}) {
  const go = onPick ? { role: "button", tabIndex: 0, onClick: onPick, onKeyDown: (e: React.KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPick(); } } } : {};
  return (
    <figure className="ae-venn">
      <svg viewBox="0 0 400 160" role="img" aria-label={`Only ${a}: ${onlyA}. Both, different: ${different}. Both, the same: ${same}. Only ${b}: ${onlyB}.`}>
        <circle cx="158" cy="80" r="74" className="ae-venn-a" />
        <circle cx="242" cy="80" r="74" className="ae-venn-b" />
        <g {...go} className={onPick ? "ae-venn-hit" : undefined}>
          <text x="116" y="80" className="ae-venn-n ae-venn-na">{onlyA}</text>
          <text x="116" y="100" className="ae-venn-l">only A</text>
          <text x="200" y="58" className="ae-venn-n ae-venn-nd">{different}</text>
          <text x="200" y="73" className="ae-venn-l ae-venn-ls">different</text>
          <text x="200" y="102" className="ae-venn-n ae-venn-ns">{same}</text>
          <text x="200" y="117" className="ae-venn-l ae-venn-ls">same</text>
          <text x="284" y="80" className="ae-venn-n ae-venn-nb">{onlyB}</text>
          <text x="284" y="100" className="ae-venn-l">only B</text>
        </g>
      </svg>
      <figcaption className="ae-venn-names">
        <span className="ae-venn-na" title={a}>A · {a}</span>
        <span className="ae-venn-nb" title={b}>B · {b}</span>
      </figcaption>
    </figure>
  );
}

/** A path left to right with the cut links (index i: path[i] -> path[i+1]) struck through in red. */
export function CutPath({ path, cuts, kinds, first, onOpen }: {
  path: string[]; cuts: Set<number>; kinds: Record<string, string>; first?: ReactNode; onOpen?: (id: string) => void;
}) {
  return (
    <span className="ae-cutpath">
      {path.map((n, i) => (
        <span key={i} className="ae-cutpath-step">
          {i > 0 && (cuts.has(i - 1)
            ? <span className="ae-cutpath-cut" title="The link this change removes"><span aria-hidden>✕</span><span className="ae-sr">cut</span></span>
            : <span className="ae-sep" aria-hidden>›</span>)}
          {i === 0 && first ? <span className="ae-pchip ae-pchip-user ae-cutpath-who" title={typeof first === "string" ? first : undefined}>{first}</span>
            : <button type="button" className={`ae-pchip ae-pchip-${kinds[n] === "object" ? "obj" : kinds[n] ?? "plain"}`} onClick={() => onOpen?.(n)} title={n}>{n.replace(/ \(user\)$/, "").replace(/^(.*)\.<([A-Z ]+)>$/, (_, where: string, t: string) => `future ${t.toLowerCase()}s in ${where}`)}</button>}
        </span>
      ))}
    </span>
  );
}

const SERIES = ["e_manage", "e_write", "warn_ink", "ok_ink", "e_read"]; // up to 5 keys, then "Other"

/** Queries per day as stacked HTML bars (fixed-size text at any width), one colour per key (most first, the rest as
 * Other), weekends marked under the bars, the average day dashed, the busiest day named, a steady (scheduled) pattern
 * said in words. Above it a readout: the hovered or pinned day (else the whole window)
 * with each key's count; click a key to show only it. Click a day to pin it (again to unpin). lanes: labelled rows under
 * the chart with a mark on the days something happened (a DDL, a person writing, ...). */
export function DayStack({ first, series, label, pinned = null, onPin, focus = null, onFocus, lanes = [], top: most = SERIES.length, colors }: {
  first: string; series: { key: string; values: number[] }[]; label: string; pinned?: number | null; onPin?: (i: number | null) => void;
  focus?: string | null; onFocus?: (key: string | null) => void; lanes?: { label: string; color: string; days: boolean[] }[];
  top?: number; colors?: string[]; // top: keys drawn before Other; colors: one per key instead of the palette
}) {
  const [hover, setHover] = useState<number | null>(null);
  if (Number.isNaN(Date.parse(first ?? ""))) return null; // no first day: no days to place the bars on
  const top = series.slice(0, most);
  const rest = series.slice(most);
  const parts = rest.length ? [...top, { key: `Other (${rest.length})`, values: top[0].values.map((_, i) => rest.reduce((n, s) => n + s.values[i], 0)) }] : top;
  const n = parts[0]?.values.length ?? 0;
  const tot = Array.from({ length: n }, (_, i) => parts.reduce((s, p) => s + p.values[i], 0));
  const max = Math.max(1, ...tot);
  const avg = tot.reduce((a, v) => a + v, 0) / Math.max(1, n);
  const day = (i: number) => new Date(Date.parse(first) + i * 864e5);
  const short = (i: number) => day(i).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  const weekend = (i: number) => [0, 6].includes(day(i).getUTCDay());
  const color = (k: number) => k < top.length ? (colors?.[k] ?? `var(--ae-${SERIES[k % SERIES.length]})`) : "var(--ae-line_strong)";
  const show = hover ?? pinned;
  const sum = (p: { values: number[] }) => (show == null ? p.values.reduce((a, v) => a + v, 0) : p.values[show]);
  const cols = { gridTemplateColumns: `repeat(${n}, minmax(0, 1fr))` };
  const pin = (i: number) => onPin?.(pinned === i ? null : i);
  const bg = (i: number) => (i === pinned ? "var(--ae-accent_soft)" : i === hover ? "var(--ae-sunk)" : undefined);
  const peak = tot.indexOf(max);
  // the same count on most active days: a scheduled job, not people (a steady line says more than 60 equal bars)
  const on = tot.filter(Boolean), often = new Map<number, number>();
  on.forEach((v) => often.set(v, (often.get(v) ?? 0) + 1));
  const [usual, times] = [...often].sort((a, b) => b[1] - a[1])[0] ?? [0, 0];
  const steady = on.length >= 14 && times >= 0.8 * on.length;
  return (
    <figure className="ae-ds" aria-label={`${label}: queries per day, ${n} days, most ${max} on one day, ${Math.round(avg)} on an average day`}>
      <div className="ae-ds-read">
        <b>{show == null ? `All ${n} days · ${tot.reduce((a, v) => a + v, 0)} queries` : `${day(show).toISOString().slice(0, 10)}${weekend(show) ? " (weekend)" : ""} · ${tot[show]} queries`}</b>
        <span className="ae-muted">{hover != null ? (hover === pinned ? "pinned" : onPin ? "click to pin" : "") : pinned != null ? "pinned · the table shows this day"
          : `${short(0)} – ${short(n - 1)} · average ${Math.round(avg)} a day (dashed) · busiest ${short(peak)} with ${max}`}</span>
        {pinned != null && onPin && <button type="button" className="ae-link" onClick={() => onPin(null)}>Clear day</button>}
        {focus && onFocus && <button type="button" className="ae-link" onClick={() => onFocus(null)}>Show all</button>}
      </div>
      {show == null && steady && <p className="ae-ds-note">Steady: {usual} quer{usual === 1 ? "y" : "ies"} a day on {times} of {n} days. Looks like a scheduled job rather than people.</p>}
      {parts.length > 1 && <div className="ae-ds-keys">
        {parts.map((p, k) => {
          const body = <><i style={{ background: color(k) }} /><span className="ae-mono">{p.key}</span><b>{sum(p)}</b></>;
          return onFocus && k < top.length
            ? <button type="button" key={p.key} className={focus && focus !== p.key ? "off" : ""} aria-pressed={focus === p.key} onClick={() => onFocus(focus === p.key ? null : p.key)}>{body}</button>
            : <span key={p.key}>{body}</span>;
        })}
      </div>}
      {parts.length === 1 && <p className="ae-muted ae-ds-one">All of it: <span className="ae-mono">{parts[0].key}</span></p>}
      <div className="ae-ds-plot" onMouseLeave={() => setHover(null)}>
        <div className="ae-ds-y"><span>{max}</span><span>{Math.round((max * 2) / 3)}</span><span>{Math.round(max / 3)}</span><span>0</span></div>
        <div className="ae-ds-area">
          <div className="ae-ds-grid" />
          <div className="ae-ds-avg" style={{ bottom: `${(avg / max) * 100}%` }} />
          <div className="ae-ds-cols" style={cols}>
            {tot.map((t, i) => (
              <div key={i} className="ae-ds-col" style={{ background: bg(i) }} onMouseEnter={() => setHover(i)} onClick={() => pin(i)}
                title={`${day(i).toISOString().slice(0, 10)}: ${t} quer${t === 1 ? "y" : "ies"}`}>
                {parts.map((p, k) => p.values[i] ? (
                  <div key={k} style={{ height: `${(p.values[i] / max) * 100}%`, background: color(k), opacity: focus && focus !== p.key ? 0.15 : 1 }} />
                ) : null)}
              </div>
            ))}
          </div>
        </div>
      </div>
      <div className="ae-ds-wk" style={cols} aria-hidden>{tot.map((_, i) => <i key={i} className={weekend(i) ? "on" : undefined} />)}</div>
      <div className="ae-ds-x" style={cols}>
        <span style={{ gridColumn: "1 / span 12" }}>{short(0)}</span>
        {n > 30 && <span style={{ gridColumn: `${Math.floor(n / 2) - 4} / span 10`, textAlign: "center" }}>{short(Math.floor(n / 2))}</span>}
        <span style={{ gridColumn: `${Math.max(1, n - 11)} / span 12`, textAlign: "right" }}>{short(n - 1)}</span>
      </div>
      {lanes.length > 0 && (
        <div className="ae-ds-lanes">
          {lanes.map((l) => (
            <div key={l.label}>
              <div className="ae-ds-lane-h"><i style={{ background: l.color }} />{l.label}<span className="ae-muted">{l.days.filter(Boolean).length} days</span></div>
              <div className="ae-ds-lane" style={cols}>
                {l.days.map((on, i) => (
                  <div key={i} style={{ background: bg(i) }} onMouseEnter={() => setHover(i)} onClick={() => pin(i)}>{on && <i style={{ background: l.color }} />}</div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </figure>
  );
}

/** Last use per object type (Object activity, Home): one stacked bar per type, all as wide as the largest type's
 * total, so a big type reads big and a small one still shows its parts. The real numbers are in the legend and tips. */
export const AGE: { key: string; label: string; cls: string }[] = [
  { key: "30", label: "Used in 30 days", cls: "lvl-own" }, { key: "90", label: "31–90 days ago", cls: "lvl-read" },
  { key: "180", label: "91–180 days ago", cls: "medium" }, { key: "none", label: "Never used in this data", cls: "high" },
  { key: "nodata", label: "No activity data", cls: "low" }];

export function AgeBars({ types, onPick }: { types: { type: string; buckets: Record<string, number> }[]; onPick?: (type: string) => void }) {
  if (!types.length) return <p className="ae-muted">No objects.</p>;
  const sum = (b: Record<string, number>) => AGE.reduce((n, a) => n + (b[a.key] ?? 0), 0);
  const max = Math.max(1, ...types.map((t) => sum(t.buckets)));
  const total = Object.fromEntries(AGE.map((a) => [a.key, types.reduce((n, t) => n + (t.buckets[a.key] ?? 0), 0)]));
  return (
    <div className="ae-hbars">
      {types.map((t) => {
        const n = sum(t.buckets), label = t.type.toLowerCase();
        return (
          <div key={t.type} className="ae-hbar">
            {onPick ? <button type="button" className="ae-link ae-area-name" title={`Only ${label}`} onClick={() => onPick(t.type)}>{label}</button>
              : <span className="ae-area-name" title={label}>{label}</span>}
            <span className="ae-area-track" role="img" style={{ width: `${(100 * n) / max}%` }}
              aria-label={`${label}: ${AGE.filter((a) => t.buckets[a.key]).map((a) => `${a.label} ${t.buckets[a.key]}`).join(", ")}`}>
              {AGE.map((a) => (t.buckets[a.key] ?? 0) > 0 && <span key={a.key} className={`ae-bar-${a.cls}`} style={{ flex: t.buckets[a.key] }} title={`${a.label}: ${t.buckets[a.key].toLocaleString("en-US")}`} />)}
            </span>
            <b className="ae-area-n">{n.toLocaleString("en-US")}</b>
          </div>
        );
      })}
      <div className="ae-bar-legend">
        {AGE.filter((a) => total[a.key]).map((a) => <span key={a.key}><span className={`ae-dot2 ae-bar-${a.cls}`} />{a.label} <b>{total[a.key].toLocaleString("en-US")}</b></span>)}
      </div>
    </div>
  );
}

/** "2 Nov" from "2026-11-02 06:15". */
const dayMonth = (v: string | null) => (v ? new Date(Date.parse(v.slice(0, 10) + "T00:00:00Z")).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" }) : "");
const FLAG_WORD: [string, string][] = [["failures", "failing"], ["missed", "missed"], ["late", "late"], ["earlier", "early"], ["unusual volume", "volume"]];

/** A pattern pill's few words: the cadence when all is well, else the worst flag (failures first) and how many more. */
export function patternWords(p: PatternPill): string {
  const segs = (p.label && p.text.startsWith(p.label + ": ") ? p.text.slice(p.label.length + 2) : p.text).split(" · ");
  if (p.state === "ok") return segs[0].replace(/ ~(\d\d):00 UTC$/, " ~$1h");
  const flags = segs.slice(2);
  const word = FLAG_WORD.find(([k]) => flags.some((f) => f.startsWith(k)));
  return (word?.[1] ?? segs[0]) + (flags.length > 1 ? ` +${flags.length - 1}` : "");
}

/** Read in the last 6 months, in a few words: "read 2 Nov", "not read 6 mo", "use not read". */
export const activeWords = (a: Active) => a.state === "active" ? `read ${dayMonth(a.last)}` : a.state === "inactive" ? a.text.replace(/^not read in (\d+) months$/, "not read $1 mo") : "use not read";

/** Pill: an object's usual file or write pattern and what is off (ok green, warn amber, bad red); the full text on hover. */
export function PatternTag({ p, full = false }: { p: PatternPill; full?: boolean }) {
  return <span className={`ae-ptag ae-ptag-${p.state}`} title={p.text}>{full ? p.text : patternWords(p)}</span>;
}

/** Pill: read in the last 6 months (a dot when it was), or not. */
export function ActiveTag({ a, full = false }: { a: Active; full?: boolean }) {
  return <span className={`ae-atag ae-atag-${a.state}`} title={a.text}><i aria-hidden />{full ? a.text : activeWords(a)}</span>;
}

export const STRIP_WORD: Record<StripDay["state"], string> = { ok: "as usual", off: "not expected", missed: "missed", late: "late",
  shifted: "earlier than usual", volume: "unusual volume", failed: "failures" };

/** One square per day, oldest first, coloured by how the day went against the usual pattern. */
export function DayStrip({ strip, label }: { strip: StripDay[]; label: string }) {
  const off = strip.filter((d) => d.state !== "ok" && d.state !== "off").length;
  return (
    <span className="ae-days" role="img" aria-label={`${label}: ${strip.length} days, ${off} off the usual`}>
      {strip.map((d) => <i key={d.day} className={`ae-days-${d.state}`}
        title={`${d.day}: ${STRIP_WORD[d.state]} · ${d.n.toLocaleString("en-US")}${d.bad ? `, ${d.bad} failed` : ""}${d.first != null ? ` · first ${String(d.first).padStart(2, "0")}:00 UTC` : ""}`} />)}
    </span>
  );
}

/** The day strip's key: only the states it shows. */
export function StripKey({ states }: { states: StripDay["state"][] }) {
  const has = new Set(states);
  return <span className="ae-days-key">{(Object.keys(STRIP_WORD) as StripDay["state"][]).filter((k) => has.has(k)).map((k) =>
    <span key={k}><i className={`ae-days-${k}`} />{STRIP_WORD[k]}</span>)}</span>;
}
