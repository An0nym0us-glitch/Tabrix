"""The TABRIX AI assistant service (UI-independent).

Responsibilities: decide whether inference is possible right now, keep the
session's message history, assemble prompts (task instructions + worksheet
context + history) and call the loaded model. It never fabricates a reply: if
no usable model and runtime are available, :meth:`AssistantService.send`
raises :class:`AssistantUnavailable` with an explanation for the user.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

from tabrix import APP_NAME

from .actions import ACTION_SCHEMA_DOC
from .model_manager import NO_MODEL_MESSAGE, InstalledModel, ModelManager, ModelStatus
from .runtime.base import (CancelToken, ChatMessage, GenerationRequest, GenerationResult, LoadedModel, LoadOptions,
                           RuntimeError_)
from .runtime.registry import get_backend

log = logging.getLogger(__name__)


class Task(str, Enum):
    CHAT = "chat"
    GENERATE_FORMULA = "generate_formula"
    EXPLAIN_FORMULA = "explain_formula"
    DEBUG_FORMULA = "debug_formula"
    PERFORM_ACTION = "perform_action"


TASK_INSTRUCTIONS = {
    Task.CHAT: "Answer the user's spreadsheet question clearly and concisely.",
    Task.GENERATE_FORMULA: ("Write a single TABRIX/Excel-compatible formula that does what the user asks. "
                            "Reply with the formula on its own line starting with '=', then one short sentence "
                            "explaining it. Use only functions from the supported list."),
    Task.EXPLAIN_FORMULA: "Explain step by step what the given formula does, in plain language.",
    Task.DEBUG_FORMULA: ("The given formula returns an error or an unexpected result. Identify the cause and "
                         "propose a corrected formula on its own line starting with '='."),
    Task.PERFORM_ACTION: ("Carry out the user's request by proposing spreadsheet actions. Explain briefly what you "
                          "will change, then include the actions in a ```tabrix-actions block.\n" + ACTION_SCHEMA_DOC),
}


class AssistantState(str, Enum):
    NO_MODEL = "no_model"
    INVALID_MODEL = "invalid_model"
    RUNTIME_UNAVAILABLE = "runtime_unavailable"
    NOT_LOADED = "not_loaded"
    LOADING = "loading"
    READY = "ready"
    ERROR = "error"


class AssistantUnavailable(Exception):
    def __init__(self, state: AssistantState, message: str):
        super().__init__(message)
        self.state = state


@dataclass
class Turn:
    role: str            # user | assistant | error
    text: str
    task: Task = Task.CHAT
    timestamp: float = field(default_factory=time.time)
    finish_reason: str = "stop"


@dataclass
class Status:
    state: AssistantState
    message: str
    model: Optional[InstalledModel] = None

    @property
    def can_send(self) -> bool:
        return self.state in (AssistantState.READY, AssistantState.NOT_LOADED)


class AssistantService:
    def __init__(self, manager: ModelManager, active_edition: Callable[[], str],
                 selected_key: Callable[[str], Optional[str]], function_names: Callable[[], list[str]]):
        self.manager = manager
        self._active_edition = active_edition
        self._selected_key = selected_key
        self._function_names = function_names
        self.history: list[Turn] = []
        self._loaded: Optional[LoadedModel] = None
        self._loaded_for: Optional[str] = None
        self._loading = False
        self._last_error: Optional[str] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ status
    def current_model(self) -> Optional[InstalledModel]:
        edition = self._active_edition()
        return self.manager.resolve_selected(edition, self._selected_key(edition))

    def status(self) -> Status:
        edition = self._active_edition()
        model = self.current_model()
        if model is None:
            if self.manager.edition_status(edition) is ModelStatus.INVALID:
                return Status(AssistantState.INVALID_MODEL,
                              f"The TABRIX {edition.title()} model folder contains an invalid model. Open "
                              f"Settings → AI Models for details.")
            other = "standard" if edition == "lite" else "lite"
            if self.manager.resolve_selected(other, self._selected_key(other)) is not None:
                return Status(AssistantState.NO_MODEL,
                              f"No TABRIX {edition.title()} model is installed. A {other.title()} model is "
                              f"installed: switch to it in Settings → AI Models.")
            return Status(AssistantState.NO_MODEL, NO_MODEL_MESSAGE)
        comp = model.compatibility
        if comp is None or not comp.can_run:
            msg = comp.runtime_message if comp and not comp.runtime_available else \
                "; ".join(comp.notes) if comp else "The model could not be checked."
            return Status(AssistantState.RUNTIME_UNAVAILABLE,
                          f"{model.display_name} is installed, but it cannot run: {msg}", model)
        if self._loading:
            return Status(AssistantState.LOADING, f"Loading {model.display_name}…", model)
        if self._last_error and self._loaded is None:
            return Status(AssistantState.ERROR, self._last_error, model)
        if self._loaded is not None and self._loaded_for == str(model.folder):
            return Status(AssistantState.READY, f"{model.display_name} is ready.", model)
        return Status(AssistantState.NOT_LOADED, f"{model.display_name} will load when you send a message.", model)

    # ------------------------------------------------------------------ model lifecycle
    def ensure_loaded(self) -> LoadedModel:
        st = self.status()
        if st.state not in (AssistantState.NOT_LOADED, AssistantState.READY, AssistantState.ERROR):
            raise AssistantUnavailable(st.state, st.message)
        model = st.model
        assert model is not None and model.manifest is not None
        with self._lock:
            if self._loaded is not None and self._loaded_for == str(model.folder):
                return self._loaded
            self.unload()
            backend_cls = get_backend(model.manifest.runtime_id)
            if backend_cls is None:
                raise AssistantUnavailable(AssistantState.RUNTIME_UNAVAILABLE,
                                           f"Runtime '{model.manifest.runtime_id}' is not available.")
            self._loading = True
            self._last_error = None
            try:
                options = LoadOptions(context_length=model.manifest.context_length,
                                      extra=dict(model.manifest.runtime_options))
                self._loaded = backend_cls().load(model.folder, model.manifest, options)
                self._loaded_for = str(model.folder)
                log.info("Loaded model %s", model.display_name)
            except Exception as exc:
                log.exception("Model load failed")
                self._last_error = f"{model.display_name} failed to load: {exc}"
                raise AssistantUnavailable(AssistantState.ERROR, self._last_error)
            finally:
                self._loading = False
            return self._loaded

    def unload(self) -> None:
        if self._loaded is not None:
            try:
                self._loaded.unload()
            except Exception:
                log.exception("Model unload failed")
        self._loaded = None
        self._loaded_for = None

    # ------------------------------------------------------------------ conversation
    def clear(self) -> None:
        self.history.clear()

    def system_prompt(self, task: Task, sheet_context: Optional[str]) -> str:
        parts = [
            f"You are the {APP_NAME} AI assistant, built into the {APP_NAME} spreadsheet application. "
            f"You help with formulas, data analysis and spreadsheet operations. "
            f"Formulas use Excel syntax: A1 references, comma-separated arguments.",
            "Supported functions: " + ", ".join(self._function_names()),
            "Task: " + TASK_INSTRUCTIONS[task],
        ]
        if sheet_context:
            parts.append("Current worksheet:\n" + sheet_context)
        return "\n\n".join(parts)

    def build_request(self, task: Task, user_text: str, sheet_context: Optional[str],
                      max_history_turns: int = 6) -> GenerationRequest:
        msgs = [ChatMessage("system", self.system_prompt(task, sheet_context))]
        for turn in [t for t in self.history if t.role in ("user", "assistant")][-max_history_turns:]:
            msgs.append(ChatMessage(turn.role, turn.text))
        msgs.append(ChatMessage("user", user_text))
        return GenerationRequest(messages=msgs, task=task.value,
                                 temperature=0.1 if task is not Task.CHAT else 0.3)

    def send(self, task: Task, user_text: str, sheet_context: Optional[str], on_token: Callable[[str], None],
             cancel: CancelToken) -> GenerationResult:
        """Run one exchange. Call from a worker thread; streams text through ``on_token``."""
        user_text = user_text.strip()
        if not user_text:
            raise ValueError("Empty message")
        model = self.ensure_loaded()   # raises AssistantUnavailable when inference is impossible
        request = self.build_request(task, user_text, sheet_context)
        self.history.append(Turn("user", user_text, task))
        started = time.monotonic()
        try:
            result = model.generate(request, on_token, cancel)
        except RuntimeError_ as exc:
            self.history.append(Turn("error", str(exc), task))
            raise
        except Exception as exc:
            log.exception("Generation failed")
            self.history.append(Turn("error", f"Generation failed: {exc}", task))
            raise RuntimeError_(f"Generation failed: {exc}") from exc
        if result.seconds is None:
            result.seconds = time.monotonic() - started
        if cancel.cancelled and result.finish_reason == "stop":
            result.finish_reason = "cancelled"
        self.history.append(Turn("assistant", result.text, task, finish_reason=result.finish_reason))
        return result
