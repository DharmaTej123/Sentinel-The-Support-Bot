"""Test-only: run one ticket through the graph in-process and print any traceback."""
import sys, traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT))

from db.models import Ticket, User
from db.session import SessionLocal
from agent_graph.service import run_ticket_through_graph

db = SessionLocal()
user = db.query(User).first()
t = Ticket(user_id=user.id, subject="My uploads keep failing to sync",
           body="Files I upload never finish syncing and show an error.")
db.add(t); db.commit(); db.refresh(t)
try:
    t = run_ticket_through_graph(str(t.id), db)
    print("OK status:", t.status, "category:", t.category)
except Exception:
    traceback.print_exc()
finally:
    db.close()
