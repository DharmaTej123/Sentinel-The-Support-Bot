"use client";

import { useEffect, useState, use } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { api, TicketDetail } from "@/lib/api";
import { StatusBadge } from "@/components/StatusBadge";
import { EscalationReasonChips } from "@/components/EscalationReasonChips";

const SENDER_LABEL: Record<string, string> = {
  user: "You",
  ai_agent: "AI Agent",
  human_agent: "Support Agent",
  system: "System",
};

export default function TicketDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { user, loading } = useAuth();
  const router = useRouter();
  const [ticket, setTicket] = useState<TicketDetail | null>(null);

  useEffect(() => {
    if (!loading && !user) router.push("/login");
  }, [loading, user, router]);

  useEffect(() => {
    if (user) api.getTicket(id).then(setTicket).catch(() => {});
  }, [user, id]);

  // The backend processes tickets in the background (open -> processing ->
  // resolved / pending_review), so keep refreshing until the ticket settles.
  const inFlight = ticket?.status === "open" || ticket?.status === "processing";
  useEffect(() => {
    if (!user || !inFlight) return;
    const timer = setInterval(() => {
      api.getTicket(id).then(setTicket).catch(() => {});
    }, 2000);
    return () => clearInterval(timer);
  }, [user, id, inFlight]);

  if (loading || !user || !ticket) return null;

  return (
    <div className="mx-auto max-w-2xl px-6 py-10">
      <div className="mb-6">
        <div className="flex items-start justify-between gap-4">
          <h1 className="text-xl font-semibold tracking-tight" style={{ fontFamily: "var(--font-display)" }}>
            {ticket.subject}
          </h1>
          <StatusBadge status={ticket.status} />
        </div>
        {inFlight && (
          <p className="mt-2 text-xs" style={{ color: "var(--text-muted)" }} role="status">
            The agent pipeline is working on this ticket. This page updates automatically.
          </p>
        )}
        <div className="mt-2 flex items-center gap-3 text-[11px] font-mono" style={{ color: "var(--text-faint)" }}>
          {ticket.category && <span>{ticket.category}</span>}
          {ticket.urgency && <span>urgency: {ticket.urgency}</span>}
          {ticket.sentiment && <span>sentiment: {ticket.sentiment}</span>}
        </div>
      </div>

      <div className="space-y-3">
        {ticket.messages.map((m) => {
          const meta = m.meta as Record<string, any> | null;
          const isCustomer = m.sender_type === "user";
          return (
            <div
              key={m.id}
              className="rounded-lg border p-4"
              style={{
                background: isCustomer ? "var(--panel)" : "var(--panel-raised)",
                borderColor: "var(--border)",
              }}
            >
              <div className="mb-1.5 flex items-center justify-between">
                <span className="text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                  {SENDER_LABEL[m.sender_type] || m.sender_type}
                </span>
                <span className="text-[11px] font-mono" style={{ color: "var(--text-faint)" }}>
                  {new Date(m.created_at).toLocaleString()}
                </span>
              </div>
              <p className="text-sm leading-relaxed whitespace-pre-wrap">{m.content}</p>

              {meta && m.sender_type === "ai_agent" && (
                <div className="mt-3 space-y-2 border-t pt-2.5" style={{ borderColor: "var(--border)" }}>
                  <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono" style={{ color: "var(--text-faint)" }}>
                    {typeof meta.confidence === "number" && (
                      <span>confidence: {Math.round(meta.confidence * 100)}%</span>
                    )}
                    {typeof meta.revision_count === "number" && meta.revision_count > 0 && (
                      <span>revised {meta.revision_count}x</span>
                    )}
                    {Array.isArray(meta.sources_cited) && meta.sources_cited.length > 0 && (
                      <span>sources: {meta.sources_cited.length}</span>
                    )}
                  </div>
                  {meta.escalation_reason && (
                    <EscalationReasonChips reason={meta.escalation_reason as string} />
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
