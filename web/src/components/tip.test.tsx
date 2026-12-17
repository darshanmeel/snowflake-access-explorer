import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Card } from "./parts";

describe("card tip", () => {
  it("opens one list (shows, then what to do), closes on Esc and on a click outside", () => {
    render(<><Card title="T" help={{ shows: ["What it shows"], use: ["What to do"] }} /><p>outside</p></>);
    fireEvent.click(screen.getByRole("button", { name: /what this shows/i }));
    const tip = screen.getByRole("dialog");
    expect(tip.querySelectorAll("ul").length).toBe(1);
    expect(tip.textContent).toBe("What it showsWhat to do");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /what this shows/i }));
    fireEvent.mouseDown(screen.getByText("outside"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
