from src.agents.nodes.example_node import analyze_node, respond_node
from src.agents.state import AgentState


class _SimpleAsyncGraph:
    async def ainvoke(self, state: dict) -> dict:
        current = dict(state)
        current.update(await analyze_node(current))
        if not current.get("error"):
            current.update(await respond_node(current))
        return current


def should_continue(state: AgentState) -> str:
    """Route based on whether an error occurred during analysis."""
    from langgraph.graph import END

    if state.get("error"):
        return END
    return "respond"


def build_graph():
    try:
        from langgraph.graph import END, StateGraph
    except ImportError:
        return _SimpleAsyncGraph()

    graph = StateGraph(AgentState)

    # Add nodes
    graph.add_node("analyze", analyze_node)
    graph.add_node("respond", respond_node)

    # Add edges
    graph.set_entry_point("analyze")
    graph.add_conditional_edges("analyze", should_continue)
    graph.add_edge("respond", END)

    return graph.compile()


agent = build_graph()
