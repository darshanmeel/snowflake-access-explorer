// Small building blocks: Card, Tabs, Chips, Banner, KpiRow. Colours only through --ae-* variables (themeVars).
import { createContext, useContext, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { copyText } from "./kit";
import { themeVars } from "./theme";

/** Opens the "SQL behind this page" panel with a hint (the card's title); set by the app, absent in tests. */
export const SqlCtx = createContext<((hint: string) => void) | null>(null);

/** The </> mark in a card's top-right corner: its own SQL (sql) inline, else the page's SQL panel led by this card. */
function SqlMark({ sql, open, setOpen }: { sql?: string; open: boolean; setOpen: (v: boolean) => void }) {
  const show = useContext(SqlCtx);
  if (!show) return null;
  const click = (e: MouseEvent<HTMLButtonElement>) => sql ? setOpen(!open)
    : show(e.currentTarget.closest(".ae-card")?.querySelector("h3")?.textContent ?? "");
  return <button type="button" className={`ae-card-sql${open ? " on" : ""}`} onClick={click} aria-pressed={sql ? open : undefined}
    title="The SQL behind this, to run yourself in Snowflake" aria-label="Show the SQL behind this">{"</>"}</button>;
}

/** A card's own SQL, shown in the card. */
function SqlInline({ sql }: { sql: string }) {
  const [done, setDone] = useState("");
  return (
    <div className="ae-sqlbox">
      <div className="ae-sqlbox-h"><b>SQL behind this</b><span className="ae-muted">read-only · change the SET lines · run it with your own role</span>
        <button type="button" className="ae-btn" onClick={() => copyText(sql).then((ok) => { setDone(ok ? "Copied" : "Select and copy"); setTimeout(() => setDone(""), 1500); })}>{done || "Copy SQL"}</button></div>
      <pre tabIndex={0}>{sql}</pre>
    </div>
  );
}

/** A card's tip: what it shows and what to do with it, a few short bullets each. */
export type CardHelp = { shows: string[]; use: string[]; how?: string[]; reads?: string[] }; // how: how it is worked out; reads: the views and their lag

/** The (i) popover: one short list, what it shows then what to do with it (→); Esc or a click outside closes it. */
function Tip({ help, onClose }: { help: CardHelp; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const out = (e: globalThis.MouseEvent) => { if (!box.current?.parentElement?.contains(e.target as Node)) onClose(); };
    const esc = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("mousedown", out);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", out); document.removeEventListener("keydown", esc); };
  }, [onClose]);
  return (
    <div ref={box} className="ae-card-tip" role="dialog" aria-label="About this card">
      <ul>{help.shows.map((x) => <li key={x}>{x}</li>)}{help.use.map((x) => <li key={x} className="ae-tip-use">{x}</li>)}</ul>
      {(help.how || help.reads) && <div className="ae-tip-how"><b>How it is worked out</b>
        <ul>{help.how?.map((x) => <li key={x}>{x}</li>)}{help.reads && <li>Reads {help.reads.join(", ")}: newer events are not in yet</li>}</ul></div>}
    </div>
  );
}

export function Card({ title, sub, right, children, scroll = false, sql, help }: {
  title?: ReactNode; sub?: ReactNode; right?: ReactNode; children?: ReactNode; scroll?: boolean; sql?: string; help?: CardHelp;
}) {
  const [open, setOpen] = useState(false);
  const [tip, setTip] = useState(false);
  return (
    <section className="ae-card">
      <SqlMark sql={sql} open={open} setOpen={setOpen} />
      {(title || right) && (
        <header className="ae-card-head">
          <div>
            {title && !help && <h3>{title}</h3>}
            {title && help && <div className="ae-card-titlerow"><h3>{title}</h3><span className="ae-tipwrap">
              <button type="button" className={`ae-card-info${tip ? " on" : ""}`} aria-expanded={tip}
                aria-label="What this shows and what to use it for" title="What this shows and what to use it for" onClick={() => setTip(!tip)}>i</button>
              {tip && <Tip help={help} onClose={() => setTip(false)} />}</span></div>}
            {sub && <p className="ae-muted">{sub}</p>}
          </div>
          {right && <div className="ae-card-right">{right}</div>}
        </header>
      )}
      <div className={scroll ? "ae-card-body ae-scroll" : "ae-card-body"}>{open && sql && <SqlInline sql={sql} />}{children}</div>
    </section>
  );
}

export interface TabItem { key: string; label: string; count?: number | null; tone?: "bad" | "warn" | null }

/** Where a page's main tabs go: under its entry in the left menu (the audit app's layout), null when the menu is
 * folded or narrow (the tabs then stay on the page). */
export const SideSlot = createContext<HTMLElement | null>(null);

/** `nav`: the page's own tabs (1 or true the main ones, 2 the tabs inside the open one, drawn as chips). With the left
 * menu open, the main ones are listed under the page's menu entry and the inner ones are the page's folder tabs. */
export function Tabs({ tabs, active, onChange, nav }: { tabs: TabItem[]; active: string; onChange: (key: string) => void; nav?: boolean | number }) {
  const slot = useContext(SideSlot);
  const level = nav === true ? 1 : nav || 0;
  const move = (e: KeyboardEvent<HTMLButtonElement>, i: number) => { // arrows move along the tabs (roving focus), Home / End to the ends
    const n = ["ArrowRight", "ArrowDown"].includes(e.key) ? i + 1 : ["ArrowLeft", "ArrowUp"].includes(e.key) ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : null;
    if (n === null) return;
    e.preventDefault();
    const j = (n + tabs.length) % tabs.length;
    onChange(tabs[j].key);
    (e.currentTarget.parentElement!.children[j] as HTMLElement).focus();
  };
  if (level === 1 && slot) return createPortal(
    <div className="side-subs" role="tablist" aria-orientation="vertical">
      {tabs.map((t, i) => (
        <button key={t.key} type="button" role="tab" aria-selected={t.key === active} tabIndex={t.key === active || !tabs.some((x) => x.key === active) && !i ? 0 : -1}
          className={t.key === active ? "on" : ""} onClick={() => onChange(t.key)} onKeyDown={(e) => move(e, i)}>
          <span>{t.label}</span>{t.count != null && <span className={`side-sub-n${t.tone ? ` ae-tone-${t.tone}` : ""}`}>{t.count}</span>}
        </button>
      ))}
    </div>, slot);
  const up = level === 2 && !!slot; // the menu holds the main tabs: the inner ones take their folder look, counts and colours kept
  return (
    <div className={`ae-tabs${up ? " ae-tabs-l1 ae-tabs-up" : level ? ` ae-tabs-l${level}` : ""}`} role="tablist">
      {tabs.map((t, i) => (
        <button key={t.key} type="button" role="tab" aria-selected={t.key === active} tabIndex={t.key === active || !tabs.some((x) => x.key === active) && !i ? 0 : -1}
          className={`ae-tab${t.key === active ? " on" : ""}${t.tone ? ` ae-tone-${t.tone}` : ""}`} onClick={() => onChange(t.key)}
          onKeyDown={(e) => move(e, i)}>
          {t.label}
          {t.count != null && <span className="ae-tab-count">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

export interface ChipItem { id: string; label?: string; kind?: string; title?: string; tone?: "bad" | "warn" | null; onClick?: () => void }

/** Chips wrap onto new lines (never cut off); over `max` they fold into "+N more". */
export function Chips({ items, max = 12, onClick }: { items: ChipItem[]; max?: number; onClick?: (c: ChipItem) => void }) {
  const [all, setAll] = useState(false);
  const shown = all ? items : items.slice(0, max);
  return (
    <div className="ae-chips">
      {shown.map((c) => {
        const click = c.onClick ?? (onClick ? () => onClick(c) : undefined);
        const cls = `ae-chip ae-chip-${c.kind ?? "plain"}${c.tone ? ` ae-tone-${c.tone}` : ""}`;
        return click
          ? <button key={c.id} className={cls} title={c.title ?? c.id} onClick={click}>{c.label ?? c.id}</button>
          : <span key={c.id} className={cls} title={c.title ?? c.id}>{c.label ?? c.id}</span>;
      })}
      {items.length > max && (
        <button className="ae-chip ae-chip-more" onClick={() => setAll(!all)}>{all ? "show less" : `+${items.length - max} more`}</button>
      )}
    </div>
  );
}

export function Banner({ tone = "info", title, lines = [], children }: {
  tone?: "info" | "warn" | "bad"; title: ReactNode; lines?: ReactNode[]; children?: ReactNode;
}) {
  return (
    <div className={`ae-banner ae-tone-${tone}`} role={tone === "info" ? "status" : "alert"}>
      <strong>{title}</strong>
      {lines.length > 0 && <ul>{lines.map((l, i) => <li key={i}>{l}</li>)}</ul>}
      {children}
    </div>
  );
}

export interface Kpi { label: string; value: ReactNode; caption?: ReactNode; tone?: "bad" | "warn" | "ok" | null; help?: string }

export function KpiRow({ items }: { items: Kpi[] }) {
  return (
    <div className="ae-kpis">
      {items.map((k) => (
        <div key={k.label} className={`ae-kpi${k.tone ? ` ae-tone-${k.tone}` : ""}`} title={k.help}>
          <div className="ae-kpi-label">{k.label}</div>
          <div className="ae-kpi-value">{k.value}</div>
          {k.caption && <div className="ae-kpi-cap">{k.caption}</div>}
        </div>
      ))}
    </div>
  );
}

/** Filters and extras, folded away under the answer. on: something is set in it, so it opens. */
export function Fold({ label, on = false, children }: { label: ReactNode; on?: boolean; children?: ReactNode }) {
  const [open, setOpen] = useState(on);
  return (
    <details className="ae-fold" open={open} onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>{label}</summary>
      <div className="ae-fold-in">{children}</div>
    </details>
  );
}

export interface Fig { key: string; n: ReactNode; text: string; note?: ReactNode; bad?: boolean; warn?: boolean; go?: () => void } // warn: amber, less than bad

/** At most three open figures under a headline: the number, what it is, a line of detail. */
export function Figs({ items }: { items: Fig[] }) {
  return (
    <div className="ae-figs">
      {items.map((f) => {
        const body = <><span className="ae-fig-n">{f.n}</span><span className="ae-fig-t">{f.text}</span>{f.note != null && <span className="ae-fig-c">{f.note}</span>}</>;
        const tone = f.bad ? " bad" : f.warn ? " warn" : "";
        return f.go ? <button type="button" key={f.key} className={`ae-fig${tone}`} onClick={f.go}>{body}</button>
          : <div key={f.key} className={`ae-fig ae-fig-still${tone}`}>{body}</div>;
      })}
    </div>
  );
}

/** Wrapper that sets the theme variables every component reads. */
export function Root({ theme, children }: { theme: "light" | "dark"; children?: ReactNode }) {
  return <div className="ae-root" style={themeVars(theme)}>{children}</div>;
}
