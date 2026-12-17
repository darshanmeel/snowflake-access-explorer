import { describe, expect, it } from "vitest";
import type { LoadAlert } from "../api/types";
import { chains } from "./Loads";

const row = (object: string, kind: string, text: string): LoadAlert =>
  ({ object, kind, state: "bad", label: "files", text, flags: { failed: 2 }, last: null });

describe("Loads to look at", () => {
  it("makes one row of a pipe, its stage and the table it fills when they break the same way, the table first", () => {
    const t = "daily ~23:00 UTC · 24 files/day · failures started 2 days";
    const out = chains([row("S.P.PIPE_X", "PIPE", t), row("S.P.STG", "STAGE", t), row("S.R.TBL", "TABLE", t), row("S.C.OTHER", "TABLE", "daily · 6 runs/day · missed 2 days")]);
    expect(out.map((r) => [r.object, r.also])).toEqual([["S.R.TBL", ["S.P.PIPE_X", "S.P.STG"]], ["S.C.OTHER", []]]);
  });
});
