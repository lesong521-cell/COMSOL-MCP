"""Version selection at the CLI, mock and MPh boundaries, without a JVM."""

import json
from unittest.mock import Mock

import pytest

from comsol_mcp.backends.live import LiveBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.cli import _build_parser, main
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.versions import COMSOL_VERSIONS


@pytest.fixture
def mph(monkeypatch: pytest.MonkeyPatch) -> Mock:
    fake = Mock(__version__="test")
    fake.discovery.find_backends.return_value = [{"name": v} for v in COMSOL_VERSIONS]
    fake.discovery.backend.side_effect = lambda version=None: {"name": version or "6.4"}
    client = fake.start.return_value
    client.version = "6.4"
    client.java.getComsolVersion.return_value = "COMSOL Multiphysics 6.4.0.293"
    client.host = "localhost"
    client.port = 2036
    client.modules.return_value = ["COMSOL Multiphysics"]
    fake.Client.return_value = client
    monkeypatch.setattr(LiveBackend, "_import_comsol", staticmethod(lambda: (fake, object())))
    return fake


@pytest.mark.parametrize("version", COMSOL_VERSIONS)
def test_serve_and_mock_version_guard(version: str) -> None:
    args = _build_parser().parse_args(["serve", "--comsol-version", version])
    assert args.comsol_version == version
    config = ComsolMcpConfig(backend="mock", comsol_version=version, session="stand-alone")
    mock = MockBackend(config)
    doc = mock.doctor(check_live=True)
    assert doc["data"]["comsol_version"] == f"{version} (mocked)"
    assert doc["data"]["live_connected"] is False
    assert doc["data"]["licensed_modules_count"] is None
    assert bool(doc["warnings"]) == (version == "6.4")
    model_id = mock.model_create("test")["data"]["model_id"]
    result = mock.physics_add(model_id, "ht", "HeatTransfer")
    assert result["ok"] is True
    warnings = " ".join(result["warnings"])
    assert ("stand-alone" in warnings) == (version == "6.4")
    if version != "6.4":
        assert version in warnings and "local verification" in warnings


def test_cli_overrides_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("COMSOL_MCP_COMSOL_VERSION", "6.2")
    for extra, expected in [
        ([], "6.2"),
        (["--comsol-version", "auto"], "auto"),
        (["--comsol-version", "6.3"], "6.3"),
    ]:
        assert main(["doctor", "--backend", "mock", *extra]) == 0
        data = json.loads(capsys.readouterr().out)["data"]
        assert data["requested_version"] == expected
    monkeypatch.setenv("COMSOL_MCP_COMSOL_VERSION", "6.10")
    with pytest.raises(SystemExit, match="2"):
        main(["doctor", "--backend", "mock"])
    assert "Invalid COMSOL version" in capsys.readouterr().err


@pytest.mark.parametrize("version", COMSOL_VERSIONS)
def test_local_version_discovery_and_start(mph: Mock, version: str) -> None:
    mph.start.return_value.version = version
    mph.start.return_value.java.getComsolVersion.return_value = f"{version}.0.100"
    backend = LiveBackend(ComsolMcpConfig(comsol_version=version, cores=2))
    discovery = backend.doctor()
    assert discovery["ok"] is True
    assert discovery["data"]["installed_versions"] == list(COMSOL_VERSIONS)
    assert discovery["data"]["selected_version"] == version
    assert discovery["data"]["live_connected"] is False
    mph.discovery.backend.assert_called_once_with(version)
    mph.start.assert_not_called()
    live = backend.doctor(check_live=True)
    assert live["ok"] is True
    assert live["data"]["comsol_version"] == version
    assert live["data"]["runtime_version"] == f"{version}.0.100"
    assert backend.doctor()["data"]["live_connected"] is True
    mph.start.assert_called_once_with(cores=2, version=version)
    mph.Client.assert_not_called()


def test_auto_respects_mph_default_for_other_versions(mph: Mock) -> None:
    mph.discovery.find_backends.return_value = [{"name": "6.0"}]
    mph.discovery.backend.side_effect = lambda version=None: {"name": "6.0"}
    mph.start.return_value.version = "6.0"
    mph.start.return_value.java.getComsolVersion.return_value = "6.0.0.100"
    live = LiveBackend(ComsolMcpConfig()).doctor(check_live=True)
    assert live["ok"] and live["warnings"]
    assert live["data"]["requested_version"] == "auto"
    assert live["data"]["selected_version"] == "6.0"
    mph.start.assert_called_once_with()


def test_unavailable_version_lists_installations_without_starting(mph: Mock) -> None:
    mph.discovery.find_backends.return_value = [{"name": "6.4"}]
    mph.discovery.backend.side_effect = LookupError("Could not locate COMSOL 6.1 installation.")
    doc = LiveBackend(ComsolMcpConfig(comsol_version="6.1")).doctor(check_live=True)
    assert not doc["ok"]
    assert doc["data"]["installed_versions"] == ["6.4"]
    assert doc["data"]["requested_version"] == "6.1"
    mph.start.assert_not_called()


def test_reused_wrong_client_is_never_cached_or_disconnected(mph: Mock) -> None:
    backend = LiveBackend(ComsolMcpConfig(comsol_version="6.1"))
    for method in (lambda: backend.doctor(check_live=True), lambda: backend.model_create("test")):
        result = method()
        assert not result["ok"]
        assert "version mismatch" in result["errors"][0]
    mph.start.return_value.create.assert_not_called()
    mph.start.return_value.disconnect.assert_not_called()


def test_attach_passes_version_and_checks_java_before_use(mph: Mock) -> None:
    config = ComsolMcpConfig(
        comsol_version="6.4", comsol_port=2036, comsol_host="worker", session="stand-alone"
    )
    backend = LiveBackend(config)
    client = mph.Client.return_value
    client.java.getComsolVersion.return_value = "COMSOL 6.3.0.100"
    doc = backend.doctor(check_live=True)
    assert not doc["ok"]
    assert "version mismatch" in doc["errors"][0]
    assert doc["data"]["session"] == "client-server"
    mph.option.assert_called_once_with("session", "client-server")
    mph.Client.assert_called_once_with(version="6.4", port=2036, host="worker")
    mph.start.assert_not_called()
    client.modules.assert_not_called()
    client.disconnect.assert_called_once_with()


def test_missing_installation_listing_does_not_prevent_discovery(mph: Mock) -> None:
    mph.discovery.find_backends.side_effect = AttributeError("listing unavailable")
    doc = LiveBackend(ComsolMcpConfig(comsol_version="6.4")).doctor()
    assert doc["ok"] and doc["data"]["installed_versions"] is None
    assert doc["data"]["selected_version"] == "6.4"
    assert doc["warnings"]
