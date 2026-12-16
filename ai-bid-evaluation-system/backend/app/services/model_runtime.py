"""Task-scoped model selection propagation via contextvars.

IMPORTANT: Python contextvars do NOT automatically cross ThreadPoolExecutor
worker threads. Callers that submit work to another thread must re-bind the
selection inside the worker (see evaluation_workflow_service._run_step_with_timeout)
or use copy_context().run(...). Persistent task context_json.model_selection
remains the source of truth.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from typing import Any, Callable, Iterator, TypeVar


_current_model_selection: ContextVar[dict[str, Any] | None] = ContextVar(
    "current_model_selection",
    default=None,
)
_current_llm_model_id: ContextVar[str | None] = ContextVar(
    "current_llm_model_id",
    default=None,
)
_current_step_key: ContextVar[str | None] = ContextVar(
    "current_step_key",
    default=None,
)
_current_evaluation_task_id: ContextVar[int | None] = ContextVar(
    "current_evaluation_task_id",
    default=None,
)
_current_project_id: ContextVar[int | None] = ContextVar(
    "current_project_id",
    default=None,
)

T = TypeVar("T")


def get_current_model_selection() -> dict[str, Any] | None:
    return _current_model_selection.get()


def resolve_llm_model_id_from_selection(selection: dict[str, Any] | None) -> str | None:
    if not selection:
        return None
    effective = selection.get("effective") or {}
    selected = selection.get("selected") or {}
    llm_id = effective.get("llm") or selected.get("llm")
    return str(llm_id) if llm_id else None


def get_current_llm_model_id() -> str | None:
    explicit = _current_llm_model_id.get()
    if explicit:
        return explicit
    return resolve_llm_model_id_from_selection(get_current_model_selection())


def get_current_step_key() -> str | None:
    return _current_step_key.get()


def get_current_evaluation_task_id() -> int | None:
    return _current_evaluation_task_id.get()


def get_current_project_id() -> int | None:
    return _current_project_id.get()


def get_llm_source() -> str | None:
    selection = get_current_model_selection() or {}
    sources = selection.get("sources") or {}
    return sources.get("llm")


@contextmanager
def use_model_selection(selection: dict[str, Any] | None) -> Iterator[None]:
    token = _current_model_selection.set(selection)
    llm_token = None
    try:
        llm_id = resolve_llm_model_id_from_selection(selection)
        if llm_id:
            llm_token = _current_llm_model_id.set(str(llm_id))
        yield
    finally:
        if llm_token is not None:
            _current_llm_model_id.reset(llm_token)
        _current_model_selection.reset(token)


@contextmanager
def use_llm_model(model_id: str | None) -> Iterator[None]:
    token = _current_llm_model_id.set(model_id)
    try:
        yield
    finally:
        _current_llm_model_id.reset(token)


@contextmanager
def use_workflow_runtime(
    *,
    selection: dict[str, Any] | None,
    step_key: str | None = None,
    evaluation_task_id: int | None = None,
    project_id: int | None = None,
) -> Iterator[None]:
    """Bind model selection + task identifiers for the current execution scope."""
    with use_model_selection(selection):
        step_token = _current_step_key.set(step_key)
        task_token = _current_evaluation_task_id.set(evaluation_task_id)
        project_token = _current_project_id.set(project_id)
        try:
            yield
        finally:
            _current_step_key.reset(step_token)
            _current_evaluation_task_id.reset(task_token)
            _current_project_id.reset(project_token)


def run_with_model_selection(selection: dict[str, Any] | None, fn: Callable[[], T]) -> T:
    """Run callable under a copied context with model selection bound.

    Prefer this (or use_workflow_runtime inside the worker) whenever work is
    dispatched to another thread.
    """

    def _runner() -> T:
        with use_model_selection(selection):
            return fn()

    return copy_context().run(_runner)
