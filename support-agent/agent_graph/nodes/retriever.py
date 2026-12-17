from __future__ import annotations
from agent_graph.mcp_client import call_mcp_tool
from agent_graph.state import GraphState, RetrievedChunkDict


def retriever_node(state: GraphState) -> dict:
    query = f"{state['subject']}\n\n{state['body']}"
    raw_results = call_mcp_tool("search_kb", {"query": query, "top_k": 4})
    # A one-element list can arrive as a bare dict, and an empty list as None.
    if raw_results is None:
        raw_results = []
    elif isinstance(raw_results, dict):
        raw_results = [raw_results]
    chunks: list[RetrievedChunkDict] = [
        {"chunk_id": r.get("chunk_id", ""), "document_title": r["document_title"], "source_path": r["source_path"],
         "category": r["category"], "content": r["content"], "rrf_score": r["relevance_score"],
         "semantic_distance": r.get("semantic_distance"), "lexical_rank": r.get("lexical_rank")}
        for r in raw_results
    ]
    return {"retrieved_chunks": chunks}
