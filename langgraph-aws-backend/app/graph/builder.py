from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from app.db.vector_store import HybridVectorRepository
from app.graph.nodes import GraphNodes
from app.graph.state import AgentState


def build_agent_graph(
    vector_repo: HybridVectorRepository,
    checkpointer: BaseCheckpointSaver,
    store: BaseStore,
):
    nodes = GraphNodes(vector_repo=vector_repo)

    builder = StateGraph(AgentState)
    builder.add_node("input_guardrail", nodes.input_guardrail)
    builder.add_node("load_memory", nodes.load_memory)
    builder.add_node("rewrite_and_retrieve", nodes.rewrite_and_retrieve)
    builder.add_node("clarify_with_user", nodes.clarify_with_user)
    builder.add_node("synthesize", nodes.synthesize)
    builder.add_node("output_guardrail", nodes.output_guardrail)

    builder.add_edge(START, "input_guardrail")
    builder.add_edge("load_memory", "rewrite_and_retrieve")
    builder.add_conditional_edges(
        "rewrite_and_retrieve",
        nodes.route_after_retrieval,
        {
            "clarify_with_user": "clarify_with_user",
            "synthesize": "synthesize",
        },
    )
    builder.add_edge("clarify_with_user", "synthesize")
    builder.add_edge("synthesize", "output_guardrail")
    builder.add_edge("output_guardrail", END)

    return builder.compile(checkpointer=checkpointer, store=store)
