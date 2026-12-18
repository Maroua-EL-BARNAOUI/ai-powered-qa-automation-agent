from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt


class GenerationState(TypedDict, total=False):
    revision_id: str
    assessment: dict
    drafts: dict | None
    error_code: str | None


def generation_flow(checkpointer, analyze: Callable, generate: Callable):
    def requirement_analysis(state: GenerationState):
        return {"assessment": analyze(state["revision_id"]), "drafts": None, "error_code": None}

    def next_node(state: GenerationState):
        return (
            "clarification"
            if any(q["blocking"] for q in state["assessment"]["questions"])
            else "test_cases"
        )

    def clarification(state: GenerationState):
        revision_id = interrupt(
            {"revision_id": state["revision_id"], "questions": state["assessment"]["questions"]}
        )
        return {"revision_id": revision_id, "assessment": {}, "drafts": None}

    def test_cases(state: GenerationState):
        return generate(state["assessment"])

    builder = StateGraph(GenerationState)
    builder.add_node("requirement_analysis", requirement_analysis)
    builder.add_node("clarification", clarification)
    builder.add_node("test_cases", test_cases)
    builder.add_edge(START, "requirement_analysis")
    builder.add_conditional_edges(
        "requirement_analysis",
        next_node,
        {"clarification": "clarification", "test_cases": "test_cases"},
    )
    builder.add_edge("clarification", "requirement_analysis")
    builder.add_edge("test_cases", END)
    return builder.compile(checkpointer=checkpointer)


def advance_generation(graph, workflow_id, revision_id):
    config = {"configurable": {"thread_id": f"generation-{workflow_id}"}}
    snapshot = graph.get_state(config)
    argument = (
        Command(resume=str(revision_id))
        if snapshot.next == ("clarification",)
        else {"revision_id": str(revision_id)}
    )
    return graph.invoke(argument, config=config)


class RunState(TypedDict, total=False):
    run_id: str
    failed_attempt_ids: list[str]
    finding_ids: list[str]
    report_id: str


def browser_execution_flow(run_claim):
    builder = StateGraph(RunState)
    builder.add_node("test_execution", lambda _state: run_claim() or {})
    builder.add_edge(START, "test_execution")
    builder.add_edge("test_execution", END)
    return builder.compile()


def execution_flow(execute, analyze, report):
    builder = StateGraph(RunState)
    builder.add_node(
        "test_execution",
        lambda state: {
            "failed_attempt_ids": execute(state["run_id"]),
        },
    )
    builder.add_node(
        "failure_analysis",
        lambda state: {
            "finding_ids": analyze(state["run_id"], state["failed_attempt_ids"]),
        },
    )
    builder.add_node(
        "reporting",
        lambda state: {
            "report_id": report(state["run_id"], state.get("finding_ids", [])),
        },
    )
    builder.add_edge(START, "test_execution")
    builder.add_conditional_edges(
        "test_execution",
        lambda state: "failed" if state["failed_attempt_ids"] else "ready",
        {"failed": "failure_analysis", "ready": "reporting"},
    )
    builder.add_edge("failure_analysis", "reporting")
    builder.add_edge("reporting", END)
    return builder.compile()
