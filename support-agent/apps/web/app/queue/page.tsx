"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { api, Escalation } from "@/lib/api";
import { EscalationReasonChips } from "@/components/EscalationReasonChips";

export default function ReviewQueuePage() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const [queue, setQueue] = useState<Escalation[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState<string | null>(null);

  useEffect(() => {
    if (!loading) {
      if (!user) router.push("/login");
      else if (user.role !== "human_agent" && user.role !== "admin") router.push("/");
    }
  }, [loading, user, router]);

  const refresh = () => api.listEscalationQueue().then((q) => {
    setQueue(q);
    setSelectedId((current) => current && q.some((e) => e.id === current) ? current : q[0]?.id ?? null);
  });

  useEffect(() => {
    if (user && (user.role === "human_agent" || user.role === "admin")) refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  const selected = queue?.find((e) => e.id === selectedId) ?? null;

  useEffect(() => {
    if (selected) {
      setDraft(selected.draft_response);
      setNotes("");
    }
  }, [selected?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  async function handleReview(action: "approve" | "edit" | "reject") {
    if (!selected) return;
    setSubmitting(action);
    try {
      const finalResponse = action === "reject" ? undefined : draft;
      await api.reviewEscalation(selected.id, action, finalResponse, notes || undefined);
      await refresh();
    } finally {
      setSubmitting(null);
    }
  }

  if (loading || !user) return null;

  return (
    <div className="mx-auto max-w-6xl px-6 py-8">
      <div className="mb-6">
        <h1 className="text-xl font-semibold tracking-tight" style={{ fontFamily: "var(--font-display)" }}>
          Review queue
        </h1>
        <p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>
          {queue === null ? "Loading…" : `${queue.length} ticket${queue.length === 1 ? "" : "s"} waiting for review`}
        </p>
      </div>

      {queue !== null && queue.length === 0 ? (
        <div className="rounded-lg border border-dashed p-12 text-center" style={{ borderColor: "var(--border)" }}>
          <p className="text-sm" style={{ color: "var(--text-muted)" }}>
            Queue is empty — nothing needs human review right now.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-[280px_1fr] gap-5">
          <div className="space-y-2">
            {queue?.map((esc) => (
              <button
                key={esc.id}
                onClick={() => setSelectedId(esc.id)}
                className="block w-full rounded-lg border p-3 text-left transition-colors"
                style={{
                  background: esc.id === selectedId ? "var(--panel-raised)" : "var(--panel)",
                  borderColor: esc.id === selectedId ? "var(--accent-teal)" : "var(--border)",
                }}
              >
                <p className="truncate text-sm font-medium">{esc.ticket_subject}</p>
                <p className="mt-1 text-[11px] font-mono" style={{ color: "var(--text-faint)" }}>
                  {new Date(esc.created_at).toLocaleTimeString()}
                  {esc.draft_confidence != null && ` · ${Math.round(esc.draft_confidence * 100)}% conf.`}
                </p>
              </button>
            ))}
          </div>

          {selected && (
            <div className="rounded-xl border p-6" style={{ background: "var(--panel)", borderColor: "var(--border)" }}>
              <div className="mb-4">
                <h2 className="text-base font-semibold">{selected.ticket_subject}</h2>
                <p className="mt-1.5 text-sm" style={{ color: "var(--text-muted)" }}>
                  {selected.ticket_body}
                </p>
              </div>

              <div className="mb-5">
                <p className="mb-1.5 text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                  Why this needs a human
                </p>
                <EscalationReasonChips reason={selected.reason} />
              </div>

              {selected.sources && selected.sources.length > 0 && (
                <div className="mb-5">
                  <p className="mb-1.5 text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                    AI cited these sources
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {selected.sources.map((s, i) => (
                      <span
                        key={i}
                        className="rounded border px-2 py-0.5 text-[11px] font-mono"
                        style={{ borderColor: "var(--border)", color: "var(--text-faint)" }}
                      >
                        {s.split("/").pop()}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              <div className="mb-4">
                <div className="mb-1.5 flex items-center justify-between">
                  <p className="text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                    AI draft response — edit before sending if needed
                  </p>
                  {selected.draft_confidence != null && (
                    <span className="text-[11px] font-mono" style={{ color: "var(--text-faint)" }}>
                      {Math.round(selected.draft_confidence * 100)}% confidence
                    </span>
                  )}
                </div>
                <textarea
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  rows={6}
                  className="input resize-none"
                />
              </div>

              <div className="mb-5">
                <label className="mb-1.5 block text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                  Internal note (optional)
                </label>
                <input
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="e.g. Verified duplicate charge in billing ledger before approving"
                  className="input"
                />
              </div>

              <div className="flex gap-2">
                <button
                  onClick={() => handleReview(draft === selected.draft_response ? "approve" : "edit")}
                  disabled={submitting !== null}
                  className="flex-1 rounded-md py-2.5 text-sm font-medium transition-opacity disabled:opacity-50"
                  style={{ background: "var(--accent-green)", color: "var(--bg)" }}
                >
                  {submitting === "approve" || submitting === "edit"
                    ? "Sending…"
                    : draft === selected.draft_response
                    ? "Approve & send"
                    : "Send edited reply"}
                </button>
                <button
                  onClick={() => handleReview("reject")}
                  disabled={submitting !== null}
                  className="flex-1 rounded-md border py-2.5 text-sm font-medium transition-opacity disabled:opacity-50"
                  style={{ borderColor: "var(--accent-red)", color: "var(--accent-red)" }}
                >
                  {submitting === "reject" ? "Rejecting…" : "Reject"}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
