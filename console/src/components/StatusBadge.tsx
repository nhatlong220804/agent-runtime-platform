import { statusMeta } from "../lib/runStatus";

interface StatusBadgeProps {
  status: string;
}

export function StatusBadge({ status }: StatusBadgeProps) {
  const meta = statusMeta(status);
  return (
    <span
      className={`status-badge status-badge--${meta.tone}`}
      data-status={status}
    >
      <span className="status-badge-glyph" aria-hidden="true">
        {meta.glyph}
      </span>
      <span className="status-badge-label">{meta.label}</span>
    </span>
  );
}
