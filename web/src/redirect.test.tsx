import { describe, expect, it } from "vitest";
import { redirect } from "./App";

describe("redirect", () => {
  it("names an unknown page on Home instead of falling back silently", () => {
    expect(redirect("nope", {})).toEqual({ page: "home", params: { lost: "nope" } });
    expect(redirect(null, {})).toEqual({ page: "home", params: {} });
  });
  it("takes the menu's words for pages", () => {
    expect(redirect("findings", { sev: "all" })).toEqual({ page: "rules", params: { sev: "all" } });
    expect(redirect("can", { user: "ANALYST_01" })).toEqual({ page: "check", params: { name: "ANALYST_01" } });
    expect(redirect("sensitive", { part: "catalog" })).toEqual({ page: "sensitive", params: { show: "catalog" } }); // it hung on Loading
  });
});
