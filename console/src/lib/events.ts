import type { RunEventOut } from "../api/types";

/**
 * Timeline rows are ordered strictly by the persisted event `seq` (the API
 * contract), deduplicated on `seq` and never trusted to arrive pre-sorted.
 */
export function sortEventsBySeq(events: RunEventOut[]): RunEventOut[] {
  const bySeq = new Map<number, RunEventOut>();
  for (const event of events) {
    if (!bySeq.has(event.seq)) {
      bySeq.set(event.seq, event);
    }
  }
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}
