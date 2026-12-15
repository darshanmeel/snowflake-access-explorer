// Files, patterns and who ran a change: the pills' words, the day strip, the Activity cards, run boxes cut by levels.
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ChangedBy, FilesCard, Graph, GraphNode, StripDay } from "../api/types";
import { activeWords, patternWords, withinLevels } from "../components";
import { runWords } from "../components/Graph";
import { ChangedByCard, FileCmdsCard, FilesCardView, size } from "./Files";

const day = (i: number, state: StripDay["state"]): StripDay => ({ day: `2026-11-${String(i).padStart(2, "0")}`, state, n: 24, bad: state === "failed" ? 2 : 0, rows: null, first: 22 });

describe("pill words", () => {
  it("say the cadence when all is well, else the worst flag and how many more", () => {
    expect(patternWords({ state: "ok", label: "files written", text: "files written: daily ~22:00 UTC · 24 files/day" })).toBe("daily ~22h");
    expect(patternWords({ state: "warn", label: "files written", text: "files written: daily ~22:00 UTC · 24 files/day · missed 1 day · late 1 day" })).toBe("missed +1");
    expect(patternWords({ state: "bad", label: "files loaded", text: "files loaded: daily · 24 files/day · missed 1 day · failures started 2 days" })).toBe("failing +1");
    expect(patternWords({ state: "ok", label: "writes", text: "daily ~02:00 UTC · 31 runs/day" })).toBe("daily ~02h"); // a pattern itself: no label in front
    expect(activeWords({ state: "active", last: "2026-11-02 06:15", text: "active - last read 2026-11-02" })).toBe("read 2 Nov");
    expect(activeWords({ state: "inactive", last: null, text: "not read in 6 months" })).toBe("not read 6 mo");
    expect(runWords(["via procedure SALES.CORE.SP_LOAD: 24 runs/day, last 2026-11-02 06:15", "via task S.P.T: 1 runs/day, last x"])).toBe("via SP_LOAD · 24/day +1");
    expect(runWords(["via procedure A.B.SP_X (task A.B.T): 2.5 runs/day, last y"])).toBe("via SP_X · 2.5/day");
    expect(size(36_000_000)).toBe("36.0 MB");
    expect(size(512)).toBe("512 B");
  });
});

describe("Activity cards", () => {
  const files: FilesCard = {
    rows: [{ day: "2026-11-01", object: "S.P.STG", kind: "stage", source: "COPY", action: "LOAD_FAILED", target: "S.R.T", via: "S.P.PIPE", files: 2, bytes: 3000, rows: 0, last: "2026-11-01 23:05", hours: { 23: 2 }, danger: true }],
    total: 1, days: 365, note: null, source: null, pill: { state: "bad", label: "files loaded", text: "files loaded: daily · failures started 2 days" },
    patterns: [{ label: "files loaded", unit: "files", cadence: "daily", hours: [23], first_hour: 23, per_day: 24, rows: 24000, days: 40, state: "bad",
      flags: [{ kind: "failed", n: 2, text: "failures started 2 days" }], strip: [day(1, "ok"), day(2, "missed"), day(3, "failed")], text: "daily ~23:00 UTC · 24 files/day · failures started 2 days" }],
    totals: [{ source: "COPY", action: "LOAD_FAILED", target: "S.R.T", via: "S.P.PIPE", files: 2, bytes: 3000, rows: 0, days: 1, last: "2026-11-01 23:05", danger: true }],
  };

  it("Files: a strip per pattern with its key, failed loads in red, no file names", () => {
    const { container } = render(<FilesCardView f={files} name="S.P.STG" />);
    expect(container.querySelectorAll(".ae-days i")).toHaveLength(3);
    expect(container.querySelector(".ae-days-failed")?.getAttribute("title")).toContain("failures");
    expect(screen.getByText("missed")).toBeTruthy(); // the key names only the states drawn
    expect(container.querySelector(".ae-danger")?.textContent).toBe("load failed");
    expect(screen.getAllByText("failing").length).toBeGreaterThan(0);
  });

  it("Changed by: kind, rows, warehouse, caller, and the session SQL folded", () => {
    const b: ChangedBy = { kind: "procedure", name: "S.C.SP_LOAD", task: "S.P.TSK", types: [["INSERT", 10], ["TRUNCATE_TABLE", 10]], ops: [], hours: [2, 10],
      queries: 20, days: 10, per_day: 2, last: "2026-11-02 02:00", rows: { inserted: 500, updated: 0, deleted: 7 }, seconds: 40, roles: ["F_DEPLOY"],
      warehouses: ["WH_XS"], users: ["SVC_DEPLOY"], session: 7, session_sql: "SELECT start_time FROM QUERY_HISTORY WHERE session_id = 7" };
    const open = vi.fn();
    render(<ChangedByCard list={[b]} open={open} />);
    expect(screen.getByText("insert 10 · truncate table 10")).toBeTruthy();
    expect(screen.getByText("7 deleted")).toBeTruthy();
    expect(screen.getByText("WH_XS")).toBeTruthy();
    fireEvent.click(screen.getByText("SVC_DEPLOY"));
    expect(open).toHaveBeenCalledWith("user", "SVC_DEPLOY");
    expect(screen.getByText(/session SQL/)).toBeTruthy();
  });

  it("File commands: REMOVE in red as deleting files", () => {
    const { container } = render(<FileCmdsCard days={3} name="S.P.STG" cmds={[{ command: "REMOVE", queries: 2, days: 2, last: "x", users: ["U"], roles: ["R"], daily: [1, 0, 1], danger: true }]} />);
    expect(container.querySelector(".ae-danger")?.textContent).toBe("REMOVE · deletes files");
    expect(container.querySelectorAll(".ae-days-failed")).toHaveLength(2);
  });
});

describe("run boxes", () => {
  const node = (id: string, lane: number, run = false) => ({ id, name: id, label: id, sub: null, kind: "object", raw_kind: null, type: run ? "PROCEDURE" : "TABLE",
    db: null, schema: null, lane, depth: null, badge: "", tip: id, marks: [], rules: [], action: null, group: null, run }) as GraphNode;
  const edge = (s: string, t: string) => ({ id: `${s}>${t}`, source: s, target: t, cls: "write", privs: ["copied"], count: null, back: false, rules: [], has: null, lacks: null }) as Graph["edges"][number];
  const g = { title: "", header: "", level: "lineage", note: null, full: true, selected: "B", groups: {}, legend: { kinds: [], edges: [], marks: [], back: false, rules: false },
    lanes: [{ index: 0, label: "2 steps before", depth: null }, { index: 1, label: "Run by", depth: null }, { index: 2, label: "1 step before", depth: null }, { index: 3, label: "Picked", depth: null }],
    nodes: [node("A", 0), node("SP", 1, true), node("X", 2), node("B", 3)], edges: [edge("A", "SP"), edge("SP", "X"), edge("X", "B")] } as unknown as Graph;

  it("a procedure box whose copies leave the levels shown goes, with its Run by lane", () => {
    const one = withinLevels(g, 1);
    expect(one.nodes.map((n) => n.id)).toEqual(["X", "B"]);
    expect(one.lanes.map((l) => l.label)).toEqual(["1 step before", "Picked"]);
    expect(withinLevels(g, 2).nodes.map((n) => n.id)).toContain("SP");
  });
});
