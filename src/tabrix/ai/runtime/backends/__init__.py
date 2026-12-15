"""Bundled inference backends go here (one module per runtime).

Intentionally empty: TABRIX does not ship an inference runtime yet. A module
added here should define an ``InferenceBackend`` subclass and call
``tabrix.ai.runtime.registry.register_backend`` on it.
"""
