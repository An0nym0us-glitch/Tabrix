"""The inference runtime interface.

TABRIX deliberately ships **no** inference runtime. A runtime ("backend")
knows how to load one family of model files (whatever format the TABRIX team
chooses for its Standard and Lite models) and generate text from them. Adding
one later means implementing :class:`InferenceBackend` and registering it; no
other part of the application needs to change.
"""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional


class CancelToken:
    """Cooperative cancellation shared between the UI thread and a generation thread."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


@dataclass(frozen=True)
class ChatMessage:
    role: str      # system | user | assistant
    content: str


@dataclass
class GenerationRequest:
    messages: list[ChatMessage]
    max_new_tokens: int = 512
    temperature: float = 0.2
    top_p: float = 0.95
    stop: list[str] = field(default_factory=list)
    task: str = "chat"   # see tabrix.ai.assistant.Task


@dataclass
class GenerationResult:
    text: str
    finish_reason: str = "stop"   # stop | length | cancelled | error
    tokens_generated: Optional[int] = None
    seconds: Optional[float] = None


@dataclass(frozen=True)
class LoadOptions:
    threads: Optional[int] = None          # None = runtime default
    use_gpu: bool = False
    context_length: Optional[int] = None
    extra: dict[str, Any] = field(default_factory=dict)  # manifest "runtime_options"


class RuntimeError_(Exception):
    """An inference runtime failed; the message is safe to show to the user."""


class LoadedModel(ABC):
    @abstractmethod
    def generate(self, request: GenerationRequest, on_token: Callable[[str], None],
                 cancel: CancelToken) -> GenerationResult:
        """Generate a reply, streaming text pieces to ``on_token``. Must honour ``cancel``."""

    @abstractmethod
    def unload(self) -> None:
        """Release memory held by the model."""

    def memory_usage_mb(self) -> Optional[int]:
        return None


class InferenceBackend(ABC):
    #: identifier referenced by model manifests (``runtime.id``)
    id: str = ""
    display_name: str = ""
    version: str = "0"

    @classmethod
    def availability(cls) -> tuple[bool, str]:
        """(available, reason). Check for optional native libraries here, without loading models."""
        return True, ""

    @abstractmethod
    def load(self, model_dir: Path, manifest: Any, options: LoadOptions) -> LoadedModel:
        """Load the model in ``model_dir`` described by ``manifest`` (a tabrix.ai.manifest.Manifest)."""
