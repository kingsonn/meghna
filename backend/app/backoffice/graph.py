"""Phase 6: the back office as a LangGraph workflow, checkpointed in Postgres.

The worker used to call a plain function per event. That is enough for one process, but a worker
restart in the middle of a supplier chase abandoned the run: the event was already published, the
workflow was half-done, and the next pass started a fresh context. Here the same step functions run
as nodes of a `StateGraph`, and every node boundary is written to the `checkpoints` tables keyed by
`thread_id = workflow:<run id>`. A restart with the same thread continues after the last node that
finished instead of redoing it.

What is deliberately unchanged:
- the workflows themselves (`app/backoffice/workflows.py`) — this module only drives them;
- `workflow_runs` is still the operator's view (status, step, attempts, last_error);
- one claim per event (`FOR UPDATE SKIP LOCKED`) still lives in the worker.

The Postgres connection is one autocommit psycopg connection, guarded by a lock, because the
worker drains events one at a time and the checkpoint writes are tiny.
"""

from __future__ import annotations

import logging
import threading
from contextvars import ContextVar
from typing import Any, TypedDict

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from psycopg.rows import dict_row
from sqlalchemy.orm import Session

from app.backoffice.workflows import WORKFLOWS, WorkflowContext
from app.config import get_settings

logger = logging.getLogger(__name__)


class WorkflowState(TypedDict):
    """The graph's memory: a pointer to the run and the step it has reached."""

    run_id: str
    workflow: str
    shop_id: int
    event_id: int | None
    step: str
    status: str


# The live SQLAlchemy session cannot be checkpointed (and must not be), so the graph reads it from
# here: set for the duration of one `invoke`, cleared afterwards.
_current: ContextVar[WorkflowContext] = ContextVar("meghna_workflow_context")

_lock = threading.RLock()
_connection: psycopg.Connection | None = None
_saver: PostgresSaver | None = None
_graph: Any = None


def _dsn() -> str:
    url = get_settings().database_url
    # SQLAlchemy dialect prefix is not a libpq connection string.
    return url.replace("postgresql+psycopg2://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    )


def _checkpointer() -> PostgresSaver:
    """One connection for the worker process. The tables come from migration 0018."""
    global _connection, _saver
    with _lock:
        if _saver is None:
            # prepare_threshold=None: a transaction pooler may hand the next statement to a different
            # backend, which does not have the statement this one prepared ("prepared statement
            # _pg3_1 does not exist"). No server-side prepares means the DSN can be either pooler port.
            _connection = psycopg.connect(
                _dsn(), autocommit=True, row_factory=dict_row, prepare_threshold=None
            )
            _saver = PostgresSaver(_connection)
        return _saver


def reset() -> None:
    """Drop the cached connection and graph (tests switch databases between cases)."""
    global _connection, _saver, _graph
    with _lock:
        if _connection is not None:
            try:
                _connection.close()
            except Exception:  # noqa: BLE001 - closing a dead connection is fine
                pass
        _connection = None
        _saver = None
        _graph = None


def _begin(state: WorkflowState) -> dict:
    return {"step": state.get("step") or "start", "status": "running"}


def _work(state: WorkflowState) -> dict:
    ctx = _current.get()
    WORKFLOWS[state["workflow"]](ctx)
    run = ctx.run
    return {"step": run.step or state.get("step", "start"), "status": "done"}


def _record(state: WorkflowState) -> dict:
    return {"status": "done"}


def _compiled():
    global _graph
    with _lock:
        if _graph is None:
            builder = StateGraph(WorkflowState)
            builder.add_node("begin", _begin)
            builder.add_node("work", _work)
            builder.add_node("record", _record)
            builder.add_edge(START, "begin")
            builder.add_edge("begin", "work")
            builder.add_edge("work", "record")
            builder.add_edge("record", END)
            _graph = builder.compile(checkpointer=_checkpointer())
        return _graph


def thread_id(run_id: str) -> str:
    """The key a run resumes on: one thread per `workflow_runs` row."""
    return f"workflow:{run_id}"


def run_workflow(
    db: Session,
    *,
    shop,
    run,
    event,
    workflow: str,
) -> str:
    """Run (or resume) one workflow. Returns the step it finished on.

    An exception from a workflow propagates exactly as before, so the worker's attempt counter and
    `last_error` behave the same; the checkpoint before the failed node stays, so the next attempt
    resumes rather than restarts.
    """
    ctx = WorkflowContext(db=db, shop=shop, run=run, event=event, state=dict(run.state or {}))
    token = _current.set(ctx)
    try:
        graph = _compiled()
        config = {"configurable": {"thread_id": thread_id(run.id)}}
        # A thread with a checkpoint is resumed (no new input); a fresh one is started. Passing the
        # input again would run the node chain from the top, which is a redo, not a resume.
        saved = graph.get_state(config)
        payload = (
            None
            if saved is not None and saved.values
            else {
                "run_id": run.id,
                "workflow": workflow,
                "shop_id": shop.id,
                "event_id": getattr(event, "id", None),
                "step": run.step or "start",
                "status": "running",
            }
        )
        result = graph.invoke(payload, config=config)
    finally:
        _current.reset(token)
    if result is None:
        return run.step or "start"
    return str(result.get("step") or run.step or "start")


def resume_paused(db: Session, *, run, shop, event, workflow: str) -> str:
    """Continue a run that was left `running` — the same call, kept separate for readability."""
    return run_workflow(db, shop=shop, run=run, event=event, workflow=workflow)
