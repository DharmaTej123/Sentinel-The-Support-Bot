const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";

export type UserRole = "customer" | "human_agent" | "admin";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
}

export interface Ticket {
  id: string;
  subject: string;
  body: string;
  category: string | null;
  urgency: string | null;
  sentiment: string | null;
  status: "open" | "processing" | "pending_review" | "resolved" | "rejected";
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: string;
  sender_type: "user" | "ai_agent" | "human_agent" | "system";
  content: string;
  meta: Record<string, unknown> | null;
  created_at: string;
}

export interface TicketDetail extends Ticket {
  messages: Message[];
}

export interface Escalation {
  id: string;
  ticket_id: string;
  reason: string;
  status: string;
  draft_response: string;
  draft_confidence: number | null;
  sources: string[] | null;
  created_at: string;
  ticket_subject: string;
  ticket_body: string;
  ticket_category: string | null;
}

class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

// FastAPI returns `detail` as a string for HTTPException, but as an array of
// { loc, msg } objects for 422 validation errors (e.g. password length rules).
function formatErrorDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        const msg = typeof d?.msg === "string" ? d.msg.replace(/^Value error, /, "") : "Invalid input";
        const field = Array.isArray(d?.loc) ? d.loc[d.loc.length - 1] : null;
        return field && field !== "body" ? `${field}: ${msg}` : msg;
      })
      .join("; ");
  }
  return "";
}

function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem("access_token");
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getToken();
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...options.headers,
    },
  });

  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, formatErrorDetail(body.detail) || res.statusText);
  }
  return res.json();
}

export const api = {
  register: (email: string, password: string, full_name: string) =>
    request<{ access_token: string; user: User }>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, full_name }),
    }),

  login: (email: string, password: string) =>
    request<{ access_token: string; user: User }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),

  me: () => request<User>("/auth/me"),

  createTicket: (subject: string, body: string) =>
    request<Ticket>("/tickets", { method: "POST", body: JSON.stringify({ subject, body }) }),

  listTickets: () => request<Ticket[]>("/tickets"),

  getTicket: (id: string) => request<TicketDetail>(`/tickets/${id}`),

  listEscalationQueue: () => request<Escalation[]>("/escalations/queue"),

  reviewEscalation: (
    id: string,
    action: "approve" | "edit" | "reject",
    final_response?: string,
    notes?: string
  ) =>
    request(`/escalations/${id}/review`, {
      method: "POST",
      body: JSON.stringify({ action, final_response, notes }),
    }),
};

export { ApiError, getToken };
