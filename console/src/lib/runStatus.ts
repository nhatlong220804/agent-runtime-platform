export type StatusTone = "neutral" | "info" | "warning" | "success" | "danger" | "muted";

export interface RunStatusMeta {
  label: string;
  glyph: string;
  tone: StatusTone;
}

export const RUN_STATUSES = [
  "queued",
  "running",
  "blocked",
  "succeeded",
  "failed",
  "timed_out",
  "cancelled",
] as const;

export const RUN_STATUS_META: Record<string, RunStatusMeta> = {
  queued: { label: "Queued", glyph: "…", tone: "neutral" },
  running: { label: "Running", glyph: "▶", tone: "info" },
  blocked: { label: "Blocked", glyph: "⏸", tone: "warning" },
  succeeded: { label: "Succeeded", glyph: "✓", tone: "success" },
  failed: { label: "Failed", glyph: "✕", tone: "danger" },
  timed_out: { label: "Timed out", glyph: "⏱", tone: "danger" },
  cancelled: { label: "Cancelled", glyph: "⊘", tone: "muted" },
};

export const TRIGGER_TYPES = ["api", "chat", "cron", "webhook", "diff"] as const;

export function statusMeta(status: string): RunStatusMeta {
  return RUN_STATUS_META[status] ?? { label: status, glyph: "•", tone: "neutral" };
}
