import { describe, expect, it } from "vitest";

import { makeEvent } from "../fixtures/runs";
import { sortEventsBySeq } from "./events";

describe("sortEventsBySeq", () => {
  it("orders events strictly ascending by seq without mutating the input", () => {
    const input = [
      makeEvent({ id: "evt-3", seq: 3 }),
      makeEvent({ id: "evt-1", seq: 1 }),
      makeEvent({ id: "evt-2", seq: 2 }),
    ];
    const snapshot = input.map((event) => event.id);
    const sorted = sortEventsBySeq(input);
    expect(sorted.map((event) => event.seq)).toEqual([1, 2, 3]);
    expect(input.map((event) => event.id)).toEqual(snapshot);
  });

  it("drops duplicate seq rows and handles an empty list", () => {
    const sorted = sortEventsBySeq([
      makeEvent({ id: "evt-2b", seq: 2, type: "run.queued" }),
      makeEvent({ id: "evt-2a", seq: 2, type: "run.created" }),
      makeEvent({ id: "evt-1", seq: 1 }),
    ]);
    expect(sorted.map((event) => event.seq)).toEqual([1, 2]);
    expect(sorted[1].id).toBe("evt-2b");
    expect(sortEventsBySeq([])).toEqual([]);
  });
});
