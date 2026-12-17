from __future__ import annotations
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text
from db.session import SessionLocal

METRIC_GROUPS = {
    "Classification & routing": ["category_accuracy", "escalation_precision", "escalation_recall"],
    "Faithfulness (RAGAS)": ["ragas_faithfulness", "ragas_context_precision", "ragas_context_recall"],
    "Operational": ["avg_latency_ms", "override_rate"],
}
COLORS = {"category_accuracy": "#4fd1c5", "escalation_precision": "#6cc290", "escalation_recall": "#e8a33d",
          "ragas_faithfulness": "#4fd1c5", "ragas_context_precision": "#6cc290", "ragas_context_recall": "#e8a33d",
          "avg_latency_ms": "#4fd1c5", "override_rate": "#e0654d"}


def fetch_metric_history(db) -> dict:
    rows = db.execute(text("""
        SELECT run_label, metric_name, avg(metric_value) as value, min(created_at) as created_at
        FROM eval_results GROUP BY run_label, metric_name ORDER BY created_at ASC
    """)).fetchall()
    history = {}
    for run_label, metric_name, value, created_at in rows:
        history.setdefault(metric_name, []).append((run_label, float(value), created_at.isoformat()))
    return history


def render_sparkline(points, color, width=280, height=60):
    if not points:
        return ""
    if len(points) == 1:
        points = points * 2
    lo, hi = min(points), max(points)
    span = (hi - lo) or 1
    step = width / (len(points) - 1)
    coords = [(i * step, height - ((v - lo) / span) * (height - 10) - 5) for i, v in enumerate(points)]
    path = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{color}" />' for x, y in coords)
    return f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}"><path d="{path}" fill="none" stroke="{color}" stroke-width="2"/>{dots}</svg>'


def render_metric_card(metric_name, history):
    if not history:
        return f'<div class="card empty"><div class="metric-name">{metric_name}</div><div class="no-data">No runs recorded yet</div></div>'
    values = [v for _, v, _ in history]
    latest = values[-1]
    color = COLORS.get(metric_name, "#4fd1c5")
    is_pct = metric_name not in ("avg_latency_ms",)
    display_value = f"{latest:.1%}" if is_pct else f"{latest:.0f}ms"
    sparkline = render_sparkline(values, color)
    runs_count = len(history)
    return f'''<div class="card"><div class="metric-name">{metric_name}</div>
        <div class="metric-value" style="color:{color}">{display_value}</div>
        <div class="sparkline">{sparkline}</div>
        <div class="runs-count">{runs_count} run{"s" if runs_count != 1 else ""}</div></div>'''


def generate_html(history):
    sections = ""
    for group_name, metric_names in METRIC_GROUPS.items():
        cards = "".join(render_metric_card(m, history.get(m, [])) for m in metric_names)
        sections += f'<h2>{group_name}</h2><div class="grid">{cards}</div>'
    return f'''<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Sentinel -- Eval Dashboard</title>
<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700&family=Inter:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
  :root {{ --bg:#14171c; --panel:#1b1f27; --border:#2b3140; --text-primary:#edeef1; --text-muted:#8b909c; --text-faint:#5a606e; }}
  * {{ box-sizing: border-box; }}
  body {{ background:var(--bg); color:var(--text-primary); font-family:'Inter',sans-serif; margin:0; padding:32px 24px; }}
  h1 {{ font-family:'Space Grotesk',sans-serif; font-size:22px; margin:0 0 4px; }}
  .subtitle {{ color:var(--text-muted); font-size:14px; }}
  h2 {{ max-width:1000px; margin:32px auto 12px; font-family:'Space Grotesk',sans-serif; font-size:14px; text-transform:uppercase; letter-spacing:.04em; color:var(--text-muted); }}
  .grid {{ max-width:1000px; margin:0 auto; display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:12px; }}
  .card {{ background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:16px; }}
  .metric-name {{ font-family:'IBM Plex Mono',monospace; font-size:11px; color:var(--text-muted); text-transform:uppercase; margin-bottom:6px; }}
  .metric-value {{ font-family:'Space Grotesk',sans-serif; font-size:28px; font-weight:600; margin-bottom:8px; }}
  .runs-count, .no-data {{ font-family:'IBM Plex Mono',monospace; font-size:11px; color:var(--text-faint); }}
  .footer {{ max-width:1000px; margin:40px auto 0; padding-top:16px; border-top:1px solid var(--border); font-family:'IBM Plex Mono',monospace; font-size:11px; color:var(--text-faint); line-height:1.6; }}
</style></head><body>
<h1>Eval Dashboard</h1><div class="subtitle">Sentinel multi-agent support system -- metrics over time, read from eval_results</div>
{sections}
<div class="footer">Classification/routing metrics run against a deterministic mock LLM. RAGAS metrics require ANTHROPIC_API_KEY. override_rate is a critic-self-consistency proxy, not a human-audited rate.</div>
</body></html>'''


def main():
    import sys as _sys
    output_path = Path(_sys.argv[1]) if len(_sys.argv) > 1 else Path("/mnt/user-data/outputs/eval_dashboard.html")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    db = SessionLocal()
    history = fetch_metric_history(db)
    db.close()
    html = generate_html(history)
    output_path.write_text(html)
    print(f"Dashboard written to {output_path}")


if __name__ == "__main__":
    main()
