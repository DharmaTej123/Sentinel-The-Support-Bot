"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { ApiError } from "@/lib/api";

export default function LoginPage() {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const { login, register } = useAuth();
  const router = useRouter();

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      if (mode === "login") {
        await login(email, password);
      } else {
        await register(email, password, fullName);
      }
      router.push("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-[calc(100vh-64px)] items-center justify-center px-4">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <div
            className="mx-auto mb-4 grid h-10 w-10 place-items-center rounded-lg text-sm font-bold"
            style={{ background: "var(--accent-teal)", color: "var(--bg)" }}
          >
            S
          </div>
          <h1
            className="text-xl font-semibold tracking-tight"
            style={{ fontFamily: "var(--font-display)" }}
          >
            Sentinel Support Console
          </h1>
          <p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>
            {mode === "login" ? "Sign in to continue" : "Create an account"}
          </p>
        </div>

        <form
          onSubmit={handleSubmit}
          className="space-y-3 rounded-xl border p-6"
          style={{ background: "var(--panel)", borderColor: "var(--border)" }}
        >
          {mode === "register" && (
            <Field label="Full name">
              <input
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="input"
              />
            </Field>
          )}
          <Field label="Email">
            <input
              required
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="input"
            />
          </Field>
          <Field label="Password">
            <input
              required
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              // Backend rule: 8+ characters, at most 72 bytes (bcrypt limit). Only enforced on sign-up.
              minLength={mode === "register" ? 8 : undefined}
              maxLength={mode === "register" ? 72 : undefined}
              className="input"
            />
          </Field>

          {error && (
            <p className="text-xs" style={{ color: "var(--accent-red)" }}>
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="mt-2 w-full rounded-md py-2 text-sm font-medium transition-opacity disabled:opacity-50"
            style={{ background: "var(--accent-teal)", color: "var(--bg)" }}
          >
            {submitting ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}
          </button>
        </form>

        <button
          onClick={() => setMode(mode === "login" ? "register" : "login")}
          className="mt-4 w-full text-center text-xs transition-colors hover:text-[var(--text-primary)]"
          style={{ color: "var(--text-muted)" }}
        >
          {mode === "login" ? "Need an account? Register" : "Already have an account? Sign in"}
        </button>

        <p className="mt-6 text-center text-[11px]" style={{ color: "var(--text-faint)" }}>
          New accounts default to the customer role. To review escalations, promote a
          user to human_agent directly in the database.
        </p>
      </div>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium" style={{ color: "var(--text-muted)" }}>
        {label}
      </span>
      {children}
    </label>
  );
}
