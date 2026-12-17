"""RAGAS-based faithfulness / context precision / context recall scoring.

Runs in its own isolated venv (eval/.venv-ragas), NOT the main app's environment:
ragas requires langchain-core<1.0, while the main agent stack (LangGraph 1.x)
requires langchain-core>=1.4 -- these cannot coexist in one environment.
Run via: eval/.venv-ragas/bin/python3 eval/ragas_eval.py
"""
from __future__ import annotations
import os, time, uuid

import psycopg
from langchain_anthropic import ChatAnthropic
from ragas import SingleTurnSample
from ragas.dataset_schema import EvaluationDataset
from ragas.metrics import Faithfulness, LLMContextPrecisionWithReference, LLMContextRecall
from ragas.evaluation import evaluate as ragas_evaluate
from ragas.llms import LangchainLLMWrapper

DATABASE_URL = os.environ.get("DATABASE_URL_PSYCOPG", "postgresql://support:support@localhost:5432/support_agent")


def fetch_resolved_tickets_with_context(conn, limit: int = 20) -> list[dict]:
    rows = conn.execute("""
        SELECT t.id, t.subject, t.body,
            (SELECT output_data FROM agent_runs WHERE ticket_id = t.id AND node_name = 'retriever' ORDER BY created_at ASC LIMIT 1) AS retriever_output,
            (SELECT content FROM messages WHERE ticket_id = t.id AND sender_type = 'ai_agent' ORDER BY created_at DESC LIMIT 1) AS ai_response
        FROM tickets t WHERE t.status IN ('resolved', 'pending_review') ORDER BY t.created_at DESC LIMIT %s
    """, (limit,)).fetchall()
    cases = []
    for ticket_id, subject, body, retriever_output, ai_response in rows:
        if not retriever_output or not ai_response:
            continue
        chunks = retriever_output.get("retrieved_chunks", [])
        if not chunks:
            continue
        cases.append({"ticket_id": str(ticket_id), "question": f"{subject}\n\n{body}",
                       "contexts": [c["content"] for c in chunks], "answer": ai_response})
    return cases


def write_eval_results(conn, run_label: str, ticket_id: str, scores: dict) -> None:
    for metric_name, value in scores.items():
        if value is None:
            continue
        conn.execute("""
            INSERT INTO eval_results (id, run_label, ticket_id, metric_name, metric_value, created_at)
            VALUES (%s, %s, %s, %s, %s, now())
        """, (str(uuid.uuid4()), run_label, ticket_id, f"ragas_{metric_name}", float(value)))


def run() -> None:
    run_label = f"ragas_eval_{int(time.time())}"
    with psycopg.connect(DATABASE_URL) as conn:
        cases = fetch_resolved_tickets_with_context(conn)
        print(f"Found {len(cases)} resolved/pending tickets with retrieved context and a final AI response.")
        if not cases:
            print("Nothing to score -- run tickets through the graph first.")
            return

        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            print("\nANTHROPIC_API_KEY is not set. RAGAS needs a real LLM judge -- there's no honest "
                  "heuristic substitute. Listing what WOULD be scored once a key is set:\n")
            for c in cases:
                print(f"  ticket {c['ticket_id']}: {len(c['contexts'])} context chunk(s), {len(c['answer'])} char response")
            return

        llm = LangchainLLMWrapper(ChatAnthropic(model="claude-sonnet-4-6", api_key=api_key))
        samples = [
            SingleTurnSample(user_input=c["question"], response=c["answer"], retrieved_contexts=c["contexts"],
                              # CAVEAT: using the AI's own answer as `reference` is circular for context_recall --
                              # a proper setup needs an independently-authored gold answer.
                              reference=c["answer"])
            for c in cases
        ]
        dataset = EvaluationDataset(samples=samples)
        metrics = [Faithfulness(llm=llm), LLMContextPrecisionWithReference(llm=llm), LLMContextRecall(llm=llm)]
        result = ragas_evaluate(dataset=dataset, metrics=metrics)
        df = result.to_pandas()

        for i, c in enumerate(cases):
            row = df.iloc[i]
            scores = {"faithfulness": row.get("faithfulness"),
                      "context_precision": row.get("llm_context_precision_with_reference"),
                      "context_recall": row.get("context_recall")}
            write_eval_results(conn, run_label, c["ticket_id"], scores)
        conn.commit()

        print(f"\nrun_label: {run_label}")
        print(f"mean faithfulness: {df['faithfulness'].mean():.3f}")


if __name__ == "__main__":
    run()
