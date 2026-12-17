"""Test-only end-to-end check against the running API (8001) + MCP server (8100) + Postgres.

Exercises the real HTTP flow the web UI uses. Run with the project venv:
    .venv\\Scripts\\python.exe .pgtest\\e2e_test.py
"""
from __future__ import annotations
import sys, time, uuid
from pathlib import Path

import httpx
import psycopg

API = "http://127.0.0.1:8001"
DSN = "postgresql://support:support@127.0.0.1:5432/support_agent"
OUT = Path(__file__).with_name("e2e_result.txt")

results: list[tuple[bool, str]] = []
lines: list[str] = []


def log(msg: str) -> None:
    lines.append(msg)


def check(cond: bool, label: str, detail: str = "") -> bool:
    results.append((bool(cond), label))
    log(f"[{'PASS' if cond else 'FAIL'}] {label}" + (f"  -- {detail}" if detail else ""))
    return bool(cond)


def register(c: httpx.Client, email: str, password: str):
    return c.post(f"{API}/auth/register", json={"email": email, "password": password, "full_name": "E2E User"})


def wait_settled(c: httpx.Client, ticket_id: str, timeout: float = 90.0) -> dict:
    seen = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        t = c.get(f"{API}/tickets/{ticket_id}").json()
        if not seen or seen[-1] != t["status"]:
            seen.append(t["status"])
        if t["status"] not in ("open", "processing"):
            t["_status_history"] = seen
            return t
        time.sleep(1)
    t["_status_history"] = seen
    return t


def main() -> int:
    run = uuid.uuid4().hex[:8]
    c = httpx.Client(timeout=60)

    # --- Auth and password rules -------------------------------------------
    r = register(c, f"short-{run}@example.com", "abc")
    check(r.status_code == 422, "register rejects 3-char password (422)", f"got {r.status_code}")
    r = register(c, f"long-{run}@example.com", "x" * 73)
    check(r.status_code == 422, "register rejects 73-byte password (422)", f"got {r.status_code}")

    cust_email = f"customer-{run}@example.com"
    r = register(c, cust_email, "correct-horse-1")
    if not check(r.status_code == 201, "register valid customer (201)", f"got {r.status_code} {r.text[:200]}"):
        return finish()
    token = r.json()["access_token"]

    r = c.post(f"{API}/auth/login", json={"email": cust_email, "password": "wrong-password"})
    check(r.status_code == 401, "login with wrong password is 401", f"got {r.status_code}")
    r = c.post(f"{API}/auth/login", json={"email": cust_email, "password": "correct-horse-1"})
    check(r.status_code == 200 and "access_token" in r.json(), "login works", f"got {r.status_code}")

    c.headers["Authorization"] = f"Bearer {token}"
    check(c.get(f"{API}/auth/me").json().get("role") == "customer", "/auth/me returns customer role")
    r = c.get(f"{API}/escalations/queue")
    check(r.status_code == 403, "customer is forbidden from review queue (403)", f"got {r.status_code}")

    # --- Tickets: 202 + background processing -------------------------------
    cases = [
        ("technical", "My uploads keep failing to sync",
         "Files I upload from my laptop never finish syncing and show an error. What should I check?",
         {"resolved"}),
        ("refund", "Charged twice, I want a refund",
         "I was charged twice for my subscription this month. I want my money back for the duplicate charge.",
         {"pending_review"}),
        ("legal", "Data loss - considering legal action",
         "Your service lost my files and I am talking to my lawyer about a lawsuit.",
         {"pending_review"}),
        # Out of scope for a cloud-storage KB; must go to a human, never auto-send.
        ("out_of_scope", "Received damaged Item",
         "I ordered iphone 16 on your site on 10th of december but the mobile received is in broken condition",
         {"pending_review"}),
    ]
    created = []
    for name, subject, body, _ in cases:
        start = time.time()
        r = c.post(f"{API}/tickets", json={"subject": subject, "body": body})
        elapsed = time.time() - start
        ok = r.status_code == 202
        check(ok, f"[{name}] POST /tickets returns 202", f"got {r.status_code} in {elapsed:.2f}s")
        if ok:
            check(elapsed < 3.0, f"[{name}] POST returns without waiting for the pipeline", f"{elapsed:.2f}s")
            created.append((name, r.json()["id"]))
        else:
            log(r.text[:500])

    settled = {}
    for (name, tid), (_, _, _, expected) in zip(created, cases):
        t = wait_settled(c, tid)
        settled[name] = t
        log(f"    [{name}] status history: {' -> '.join(t['_status_history'])}; category={t['category']}")
        check(t["status"] in expected, f"[{name}] settles as {'/'.join(sorted(expected))}",
              f"got {t['status']}")
        ai = [m for m in t.get("messages", []) if m["sender_type"] == "ai_agent"]
        if check(len(ai) == 1, f"[{name}] exactly one AI message posted", f"got {len(ai)}"):
            meta = ai[0].get("meta") or {}
            check(isinstance(meta.get("confidence"), (int, float)), f"[{name}] AI message meta has confidence",
                  f"meta={meta}")
            check("revision_count" in meta and "sources_cited" in meta, f"[{name}] meta has revision_count and sources_cited")
            if t["status"] == "pending_review":
                check(bool(meta.get("escalation_reason")), f"[{name}] meta has escalation_reason",
                      meta.get("escalation_reason", ""))
            log(f"    [{name}] cited: {meta.get('sources_cited')}  reason: {meta.get('escalation_reason', '-')}")

    refund = settled.get("refund")
    if refund:
        ai = [m for m in refund["messages"] if m["sender_type"] == "ai_agent"]
        text = ai[0]["content"] if ai else ""
        # The mock responder deliberately writes "$49.99 refund"; the critic/reviser must strip it.
        check(bool(text) and "$" not in text,
              "[refund] final draft exists and contains no dollar figure (critic/reviser removed it)", text[:160])

    # --- Reviewer flow --------------------------------------------------------
    rev_email = f"reviewer-{run}@example.com"
    r = register(c.__class__(timeout=30), rev_email, "reviewer-pass-1")
    with psycopg.connect(DSN) as conn:
        conn.execute("UPDATE users SET role='human_agent' WHERE email=%s", (rev_email,))
        conn.commit()
        rows = conn.execute(
            "SELECT e.reason, e.sources FROM escalations e WHERE e.ticket_id = %s",
            (settled["refund"]["id"],) if refund else (str(uuid.uuid4()),),
        ).fetchall()
    check(len(rows) == 1, "[refund] one escalation row created", f"got {len(rows)}")
    if rows:
        check(rows[0][1] is not None, "[refund] escalation.sources persisted (not NULL)", f"sources={rows[0][1]}")

    r = httpx.post(f"{API}/auth/login", json={"email": rev_email, "password": "reviewer-pass-1"})
    rev = httpx.Client(timeout=30, headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    q = rev.get(f"{API}/escalations/queue")
    check(q.status_code == 200, "reviewer can read the queue", f"got {q.status_code}")
    queue = q.json() if q.status_code == 200 else []
    mine = [e for e in queue if refund and e["ticket_id"] == refund["id"]]
    if check(len(mine) == 1, "[refund] escalation appears in queue"):
        e = mine[0]
        check(isinstance(e.get("sources"), list), "[refund] queue entry has sources list", f"sources={e.get('sources')}")
        r = rev.post(f"{API}/escalations/{e['id']}/review", json={"action": "approve", "notes": "e2e approve"})
        check(r.status_code == 200, "reviewer approves escalation", f"got {r.status_code} {r.text[:200]}")
        t = c.get(f"{API}/tickets/{refund['id']}").json()
        check(t["status"] == "resolved", "[refund] ticket resolved after approval", f"got {t['status']}")
        check(any(m["sender_type"] == "human_agent" for m in t["messages"]), "[refund] human reply posted")
        r = rev.post(f"{API}/escalations/{e['id']}/review", json={"action": "approve"})
        check(r.status_code == 400, "second review of same escalation is rejected (400)", f"got {r.status_code}")

    # --- Audit trail ---------------------------------------------------------
    with psycopg.connect(DSN) as conn:
        for name, t in settled.items():
            nodes = [r[0] for r in conn.execute(
                "SELECT node_name FROM agent_runs WHERE ticket_id=%s ORDER BY created_at", (t["id"],)).fetchall()]
            log(f"    [{name}] agent_runs: {', '.join(nodes)}")
            check(nodes[:3] == ["intake", "retriever", "responder"] and nodes[-1] == "escalation_router",
                  f"[{name}] agent_runs logged the full pipeline")

    # --- Known bug probe (informational) --------------------------------------
    r = rev.get(f"{API}/tickets/queue/pending")
    log(f"[INFO] GET /tickets/queue/pending -> {r.status_code} (route-order bug if 422)")

    return finish()


def finish() -> int:
    passed = sum(ok for ok, _ in results)
    lines.append(f"\n{passed}/{len(results)} checks passed")
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
