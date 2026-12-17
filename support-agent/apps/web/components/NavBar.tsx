"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAuth } from "@/lib/auth-context";

export function NavBar() {
  const { user, logout } = useAuth();
  const pathname = usePathname();

  if (pathname === "/login") return null;

  const isStaff = user?.role === "human_agent" || user?.role === "admin";

  return (
    <header
      className="sticky top-0 z-10 border-b px-6 py-3.5 backdrop-blur-sm"
      style={{ borderColor: "var(--border)", background: "rgba(20,23,28,0.85)" }}
    >
      <div className="mx-auto flex max-w-6xl items-center justify-between">
        <Link href="/" className="flex items-center gap-2.5">
          <span
            aria-hidden
            className="grid h-6 w-6 place-items-center rounded-md text-xs font-bold"
            style={{ background: "var(--accent-teal)", color: "var(--bg)" }}
          >
            S
          </span>
          <span
            className="text-[15px] font-semibold tracking-tight"
            style={{ fontFamily: "var(--font-display)" }}
          >
            Sentinel
          </span>
        </Link>

        {user && (
          <nav className="flex items-center gap-6 text-sm">
            <Link
              href="/submit"
              className="transition-colors"
              style={{ color: pathname === "/submit" ? "var(--text-primary)" : "var(--text-muted)" }}
            >
              Submit ticket
            </Link>
            <Link
              href="/"
              className="transition-colors"
              style={{ color: pathname === "/" ? "var(--text-primary)" : "var(--text-muted)" }}
            >
              My tickets
            </Link>
            {isStaff && (
              <Link
                href="/queue"
                className="transition-colors"
                style={{ color: pathname === "/queue" ? "var(--text-primary)" : "var(--text-muted)" }}
              >
                Review queue
              </Link>
            )}
            <div className="flex items-center gap-3 pl-3" style={{ borderLeft: "1px solid var(--border)" }}>
              <span className="text-xs" style={{ color: "var(--text-faint)" }}>
                {user.full_name}
              </span>
              <button
                onClick={logout}
                className="text-xs transition-colors hover:text-[var(--text-primary)]"
                style={{ color: "var(--text-muted)" }}
              >
                Sign out
              </button>
            </div>
          </nav>
        )}
      </div>
    </header>
  );
}
