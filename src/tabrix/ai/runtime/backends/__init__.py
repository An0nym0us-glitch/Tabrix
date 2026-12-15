"""Bundled inference backends go here (one module per runtime).

Included: ``llama_cpp_backend`` (runtime id ``llama-cpp``).

A module added here should define an ``InferenceBackend`` subclass and call
``tabrix.ai.runtime.registry.register_backend`` on it.
"""

#: modules imported by the registry even where the package cannot be scanned
BUNDLED = ("llama_cpp_backend",)
