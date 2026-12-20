import { act, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CONFUSED_MS, HAPPY_MS, SamPresence, expressionFor, isClarifying } from "../home/SamPresence";

const presence = () => document.querySelector(".presence") as HTMLElement;

afterEach(() => vi.useRealTimers());

describe("Sam avatar", () => {
  it("maps every real state to one expression", () => {
    expect(expressionFor("idle", false, null)).toBe("neutral");
    expect(expressionFor("idle", true, null)).toBe("alert");
    expect(expressionFor("listening", false, null)).toBe("listen");
    expect(expressionFor("attending", false, null)).toBe("listen");
    expect(expressionFor("thinking", false, null)).toBe("think");
    expect(expressionFor("verifying", false, null)).toBe("think");
    expect(expressionFor("speaking", false, null)).toBe("talk");
    expect(expressionFor("greeting", false, null)).toBe("talk");
    expect(expressionFor("permission", false, "happy")).toBe("permission");
    expect(expressionFor("error", false, "happy")).toBe("error");
    expect(expressionFor("sleeping", false, null)).toBe("sleep");
    expect(expressionFor("offline", true, "happy")).toBe("offline");
    expect(expressionFor("idle", false, "confused")).toBe("confused");
  });

  it("treats only a short question as clarifying", () => {
    expect(isClarifying("Which file do you mean?")).toBe(true);
    expect(isClarifying("کدام فایل؟")).toBe(true);
    expect(isClarifying("Done. The report is saved.")).toBe(false);
    expect(isClarifying(`${"A long answer. ".repeat(20)}Want more?`)).toBe(false);
    expect(isClarifying(null)).toBe(false);
  });

  it("smiles briefly after a reply, then settles", () => {
    vi.useFakeTimers();
    const { rerender } = render(<SamPresence state="speaking" reply="All set." />);
    expect(presence().dataset.expression).toBe("talk");
    rerender(<SamPresence state="idle" reply="All set." />);
    expect(presence().dataset.expression).toBe("happy");
    expect(presence().dataset.state).toBe("idle");
    act(() => vi.advanceTimersByTime(HAPPY_MS + 10));
    expect(presence().dataset.expression).toBe("neutral");
  });

  it("looks curious after a clarifying question", () => {
    vi.useFakeTimers();
    const { rerender } = render(<SamPresence state="speaking" reply="Which paper do you mean?" />);
    rerender(<SamPresence state="attending" reply="Which paper do you mean?" />);
    expect(presence().dataset.expression).toBe("confused");
    act(() => vi.advanceTimersByTime(CONFUSED_MS + 10));
    expect(presence().dataset.expression).toBe("listen");
  });

  it("is a drawn character, not a photo, and stays one accessible image", () => {
    render(<SamPresence state="idle" guest />);
    expect(presence().getAttribute("role")).toBe("img");
    expect(presence().dataset.guest).toBe("true");
    expect(presence().querySelector("image, img")).toBeNull();
    expect(presence().querySelector(".avatar .eye-open")).not.toBeNull();
  });

  it("blinks on a sparse timer, and never while asleep", () => {
    vi.useFakeTimers();
    const { rerender } = render(<SamPresence state="idle" />);
    let blinked = false;
    for (let i = 0; i < 200 && !blinked; i++) {
      act(() => vi.advanceTimersByTime(50));
      blinked = presence().dataset.blink === "true" || presence().dataset.glance !== undefined;
    }
    expect(blinked).toBe(true);
    rerender(<SamPresence state="sleeping" />);
    act(() => vi.advanceTimersByTime(20_000));
    expect(presence().dataset.blink).toBeUndefined();
  });
});
