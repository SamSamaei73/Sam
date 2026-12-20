import { describe, expect, it } from "vitest";
import { newStreamId } from "../session";

describe("streamed speech ids", () => {
  it("are 128-bit random lowercase hex and never repeat", () => {
    const ids = new Set(Array.from({ length: 200 }, () => newStreamId()));
    expect(ids.size).toBe(200);
    for (const id of ids) expect(id).toMatch(/^[0-9a-f]{32}$/);
  });
});
