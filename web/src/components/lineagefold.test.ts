import { describe, expect, it } from "vitest";
import type { Graph } from "../api/types";
import { expand, foldLanes, makeNode } from "./graphs";

// A table with 30 views on it in two schemas and one in a third: the crowded level folds per schema, a click opens one.
const obj = (id: string, lane: number) => {
  const [db, schema] = id.split(".");
  return makeNode(id, "object", lane, { db, schema, type: "VIEW" });
};
const views = [...Array.from({ length: 20 }, (_, i) => `DB.A.V${i}`), ...Array.from({ length: 10 }, (_, i) => `DB.B.V${i}`), "DB.C.ONE"];
const g: Graph = {
  title: "Lineage", header: "", level: "lineage", note: null, full: true, selected: "DB.S.T",
  lanes: [{ index: 0, label: "This object", depth: null }, { index: 1, label: "1 step after", depth: null }],
  nodes: [obj("DB.S.T", 0), ...views.map((v) => obj(v, 1))],
  edges: views.map((v) => ({ id: `DB.S.T>${v}`, source: "DB.S.T", target: v, cls: "use", privs: ["defined"], count: null, back: false, rules: [], has: null, lacks: null })),
  groups: {}, legend: { kinds: [], edges: [], marks: [], rules: false },
} as unknown as Graph;

describe("foldLanes", () => {
  it("folds a crowded level per schema and opens a box on demand", () => {
    const f = foldLanes(g);
    expect(f.nodes.map((n) => n.id).sort()).toEqual(["DB.C.ONE", "DB.S.T", "lane1:DB.A", "lane1:DB.B"]);
    expect(f.nodes.find((n) => n.id === "lane1:DB.A")?.sub).toBe("20 objects");
    expect(f.edges.map((e) => e.target).sort()).toEqual(["DB.C.ONE", "lane1:DB.A", "lane1:DB.B"]);
    expect(expand(f, new Set(["lane1:DB.B"])).nodes.length).toBe(4 - 1 + 10);
    expect(foldLanes({ ...g, nodes: g.nodes.slice(0, 6) }).nodes.length).toBe(6); // 12 or fewer: drawn one by one
  });
  it("fades a box whose objects are all faded, and counts the matches of one partly faded", () => {
    const f = foldLanes({ ...g, nodes: g.nodes.map((n) => ({ ...n, off: n.id.startsWith("DB.A.") || n.id === "DB.B.V0" })) });
    expect(f.nodes.find((n) => n.id === "lane1:DB.A")?.off).toBe(true);
    const b = f.nodes.find((n) => n.id === "lane1:DB.B");
    expect([b?.off, b?.sub]).toEqual([false, "10 objects · 9 match"]);
  });
});
