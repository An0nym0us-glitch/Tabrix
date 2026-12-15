"""Registry of available inference runtimes.

Runtimes are discovered from two places:

1. Modules inside the ``tabrix.ai.runtime.backends`` package that call
   :func:`register_backend` at import time (for runtimes bundled with a
   future TABRIX build).
2. Python entry points in the ``tabrix.inference_backends`` group (for
   runtimes installed as separate packages).

A runtime whose native library is missing still registers but reports itself
unavailable through ``availability()``; the assistant then says inference is
unavailable. Nothing is simulated.
"""
from __future__ import annotations

import importlib
import logging
import pkgutil
from typing import Optional

from .base import InferenceBackend

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "tabrix.inference_backends"

_BACKENDS: dict[str, type[InferenceBackend]] = {}
_discovered = False
_discovery_errors: list[str] = []


def register_backend(cls: type[InferenceBackend]) -> type[InferenceBackend]:
    if not cls.id:
        raise ValueError("An inference backend must define a non-empty 'id'.")
    if cls.id in _BACKENDS and _BACKENDS[cls.id] is not cls:
        log.warning("Inference backend '%s' registered twice; keeping the first one", cls.id)
        return cls
    _BACKENDS[cls.id] = cls
    log.info("Registered inference backend '%s' (%s)", cls.id, cls.display_name or cls.__name__)
    return cls


def unregister_backend(backend_id: str) -> None:
    _BACKENDS.pop(backend_id, None)


def discover() -> None:
    global _discovered
    if _discovered:
        return
    _discovered = True
    try:
        from . import backends as pkg
        # Listed names as well as a package scan: frozen builds cannot always list package contents.
        names = [f"{pkg.__name__}.{n}" for n in getattr(pkg, "BUNDLED", ())]
        names += [m.name for m in pkgutil.iter_modules(pkg.__path__, pkg.__name__ + ".") if m.name not in names]
        for name in names:
            try:
                importlib.import_module(name)
            except Exception as exc:  # a broken optional backend must not break the app
                _discovery_errors.append(f"{name}: {exc}")
                log.exception("Failed to import inference backend module %s", name)
    except ImportError:
        pass
    try:
        from importlib.metadata import entry_points
        for ep in entry_points(group=ENTRY_POINT_GROUP):
            try:
                cls = ep.load()
                register_backend(cls)
            except Exception as exc:
                _discovery_errors.append(f"{ep.name}: {exc}")
                log.exception("Failed to load inference backend entry point %s", ep.name)
    except Exception:
        log.exception("Entry point discovery failed")


def get_backend(backend_id: str) -> Optional[type[InferenceBackend]]:
    discover()
    return _BACKENDS.get(backend_id)


def available_backends() -> list[type[InferenceBackend]]:
    discover()
    return list(_BACKENDS.values())


def discovery_errors() -> list[str]:
    return list(_discovery_errors)
