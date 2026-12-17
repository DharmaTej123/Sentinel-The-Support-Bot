"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "@/lib/auth-context";
import { api, Ticket } from "@/lib/api";
import { StatusBadge } from "@/components/StatusBadge";

export default function TicketListPage() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const [tickets, setTickets] = useState<Ticket[] | null>(null);

  useEffect(() => {
    if (!loading && !user) router.push("/login");
  }, [loading, user, router]);

  useEffect(() => {
    if (user) api.listTickets().then(setTickets).catch(() => {});
  }, [user]);

  // Tickets are processed in the background; refresh the list while any are in flight.
  const anyInFlight = tickets?.some((t) => t.status === "open" || t.status === "processing") ?? false;
  useEffect(() => {
    if (!user || !anyInFlight) return;
    const timer = setInterval(() => {
      api.listTickets().then(setTickets).catch(() => {});
    }, 3000);
    return () => clearInterval(timer);
  }, [user, anyInFlight]);

  if (loading || !user) return null;

  return (
    <div className="mx-auto max-w-3xl px-6 py-10">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight" style={{ fontFamily: "var(--font-display)" }}>
            {user.role === "customer" ? "My tickets" : "All tickets"}
          </h1>
          <p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>
            {tickets?.length ?? 0} ticket{tickets?.length === 1 ? "" : "s"}
          </p>
        </div>
        <Link
          href="/submit"
          className="rounded-md px-3.5 py-2 text-sm font-medium"
          style={{ background: "var(--accent-teal)", color: "var(--bg)" }}
        >
          New ticket
        </Link>
      </div>

      {tickets === null ? (
        <p className="text-sm" style={{ color: "var(--text-faint)" }}>
          Loading…
        </p>
      ) : tickets.length === 0 ? (
        <EmptyState />
      ) : (
        <div className="space-y-2">
          {tickets.map((t) => (
            <Link
              key={t.id}
              href={`/tickets/${t.id}`}
              className="block rounded-lg border p-4 transition-colors hover:border-[var(--accent-teal)]/40"
              style={{ background: "var(--panel)", borderColor: "var(--border)" }}
            >
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">{t.subject}</p>
                  <p className="mt-1 truncate text-xs" style={{ color: "var(--text-muted)" }}>
                    {t.body}
                  </p>
                </div>
                <StatusBadge status={t.status} />
              </div>
              <div className="mt-3 flex items-center gap-3 text-[11px] font-mono" style={{ color: "var(--text-faint)" }}>
                {t.category && <span>{t.category}</span>}
                {t.urgency && <span>urgency: {t.urgency}</span>}
                <span>{new Date(t.created_at).toLocaleString()}</span>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

function EmptyState() {
  return (
    <div
      className="rounded-lg border border-dashed p-10 text-center"
      style={{ borderColor: "var(--border)" }}
    >
      <p className="text-sm" style={{ color: "var(--text-muted)" }}>
        No tickets yet. Submit one to see the agent pipeline in action.
      </p>
      <Link
        href="/submit"
        className="mt-3 inline-block text-sm font-medium"
        style={{ color: "var(--accent-teal)" }}
      >
        Submit a ticket →
      </Link>
    </div>
  );
}
