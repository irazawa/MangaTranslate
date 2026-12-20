from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.core import rust_bridge as bridge


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST", raising=False)
    monkeypatch.delenv("MANGATRANSLATE_DISABLE_RUST_GEOMETRY", raising=False)
    bridge._probe.cache_clear()
    yield
    bridge._probe.cache_clear()


def test_disabled_skips_import(monkeypatch):
    load = Mock()
    monkeypatch.setattr(bridge, "import_module", load)
    monkeypatch.setenv("MANGATRANSLATE_DISABLE_RUST", "yes")
    assert not bridge.rust_enabled("geometry")
    load.assert_not_called()


def test_switches(monkeypatch):
    check = Mock(return_value=True)
    module = SimpleNamespace(API_VERSION=1, __version__="test", health_check=check)
    monkeypatch.setattr(bridge, "import_module", lambda name: module)
    assert bridge.rust_enabled("geometry")
    monkeypatch.setenv("MANGATRANSLATE_DISABLE_RUST_GEOMETRY", "1")
    assert not bridge.rust_enabled("geometry")
    assert bridge.rust_enabled("mask")
    check.assert_called_once_with()


@pytest.mark.parametrize("error,state", [
    (ModuleNotFoundError(name="mangatranslate_rs"), "missing"),
    (ModuleNotFoundError(name="dependency"), "broken"),
    (OSError("DLL"), "broken"),
    (RuntimeError(), "broken"),
])
def test_import_failure(monkeypatch, error, state):
    monkeypatch.setattr(bridge, "import_module", Mock(side_effect=error))
    assert bridge.get_rust_backend_status()["state"] == state
    assert not bridge.rust_enabled("geometry")


@pytest.mark.parametrize("version,health,state", [
    (2, True, "incompatible"), (1, False, "unhealthy"), (1, OSError(), "broken")
])
def test_probe_failure(monkeypatch, version, health, state):
    check = Mock(side_effect=health) if isinstance(health, Exception) else Mock(return_value=health)
    module = SimpleNamespace(API_VERSION=version, health_check=check)
    monkeypatch.setattr(bridge, "import_module", lambda name: module)
    assert bridge.get_rust_backend_status()["state"] == state
    assert not bridge.rust_enabled("geometry")
