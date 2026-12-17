const STATUS_CONFIG: Record<string, { label: string; tone: string }> = {
  open: { label: "Open", tone: "var(--text-muted)" },
  processing: { label: "Processing", tone: "var(--accent-teal)" },
  pending_review: { label: "Pending review", tone: "var(--accent-amber)" },
  resolved: { label: "Resolved", tone: "var(--accent-green)" },
  rejected: { label: "Rejected", tone: "var(--accent-red)" },
};

export function StatusBadge({ status }: { status: string }) {
  const cfg = STATUS_CONFIG[status] || { label: status, tone: "var(--text-muted)" };
  return (
    <span
      className="inline-flex items-center gap-1.5 text-[11px] font-medium font-mono uppercase tracking-wide"
      style={{ color: cfg.tone }}
    >
      <span className="h-1.5 w-1.5 rounded-full" style={{ background: cfg.tone }} />
      {cfg.label}
    </span>
  );
}
