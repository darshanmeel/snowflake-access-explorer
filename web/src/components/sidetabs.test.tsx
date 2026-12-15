import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, within } from "@testing-library/react";
import { SideSlot, Tabs } from "./parts";
import { apiParams } from "../ctx";

const tabs = [{ key: "a", label: "Alpha" }, { key: "b", label: "Beta", count: 3, tone: "bad" as const }, { key: "c", label: "Gamma" }];

describe("Tabs with the left menu open", () => {
  it("lists the main tabs in the menu slot and draws the inner ones as folder tabs with their counts", () => {
    const slot = document.createElement("div");
    document.body.appendChild(slot);
    const { container } = render(<SideSlot.Provider value={slot}><Tabs nav tabs={tabs} active="a" onChange={() => {}} />
      <Tabs nav={2} tabs={tabs} active="b" onChange={() => {}} /></SideSlot.Provider>);
    expect(slot.querySelectorAll("[role=tab]")).toHaveLength(3); // the main tabs went to the menu
    const inner = container.querySelector(".ae-tabs-up")!;
    expect(inner.className).toContain("ae-tabs-l1");
    expect(inner.querySelector(".ae-tab-count")?.textContent).toBe("3");
    expect(inner.querySelector(".ae-tone-bad")).toBeTruthy();
  });

  it("keeps the tabs on the page when the menu is folded", () => {
    const { container } = render(<Tabs nav tabs={tabs} active="a" onChange={() => {}} />);
    expect(container.querySelector(".ae-tabs-l1")).toBeTruthy();
    expect(container.querySelector(".ae-tabs-up")).toBeNull();
  });

  it("moves along with the arrow keys, and one tab is reachable when the active key is unknown", () => {
    const pick = vi.fn();
    const { container } = render(<Tabs nav tabs={tabs} active="x" onChange={pick} />);
    const t = within(container).getAllByRole("tab");
    expect(t.map((x) => x.tabIndex)).toEqual([0, -1, -1]);
    fireEvent.keyDown(t[0], { key: "ArrowRight" });
    fireEvent.keyDown(t[0], { key: "ArrowLeft" });
    expect(pick.mock.calls.map((x) => x[0])).toEqual(["b", "c"]);
  });

  it("keeps the sub-tabs out of the API fetch", () => {
    const p = apiParams({ params: { name: "T", asub: "who", lsub: "full" }, view: "shared" } as unknown as Parameters<typeof apiParams>[0]);
    expect([p.asub, p.lsub, (p as Record<string, unknown>).name]).toEqual([undefined, undefined, "T"]);
  });
});
