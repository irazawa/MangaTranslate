"""Optional native capabilities. Python remains the default for all feature code."""
from functools import lru_cache
from importlib import import_module
import os


def _disabled(key):
    return os.getenv(key, "").strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def _probe():
    try:
        module = import_module("mangatranslate_rs")
        if module.API_VERSION != 1:
            return {"state": "incompatible"}, None
        if module.health_check() is not True:
            return {"state": "unhealthy"}, None
        return {"state": "ready", "version": module.__version__}, module
    except ModuleNotFoundError as exc:
        return {"state": "missing" if exc.name == "mangatranslate_rs" else "broken"}, None
    except Exception as exc:
        return {"state": "broken", "error": type(exc).__name__}, None


def get_rust_backend_status():
    """Report extension availability, independent of which features have been ported."""
    if _disabled("MANGATRANSLATE_DISABLE_RUST"):
        return {"state": "disabled"}
    status, _ = _probe()
    return status.copy()


def rust_enabled(module_name):
    """Per-feature opt-out for callers that implement both code paths."""
    if _disabled("MANGATRANSLATE_DISABLE_RUST_" + module_name.upper()):
        return False
    return get_rust_backend_status()["state"] == "ready"


def get_rust_module(module_name):
    """Return the cached native module when enabled for module_name, else None."""
    if not rust_enabled(module_name):
        return None
    status, module = _probe()
    return module if status["state"] == "ready" else None
