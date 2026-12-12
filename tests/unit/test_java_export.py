"""Exercise the native Java export boundary without starting COMSOL."""

import hashlib
from pathlib import Path
from unittest.mock import Mock

import pytest

from comsol_mcp.backends.live import LiveBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig


@pytest.fixture
def live(tmp_path: Path) -> LiveBackend:
    backend = LiveBackend(ComsolMcpConfig(workspace_dir=tmp_path))
    backend._models["bar"] = Mock()
    return backend


def test_java_export_uses_native_history_and_preserves_source(
    live: LiveBackend, tmp_path: Path
) -> None:
    source = tmp_path / "Bar.mph"
    source.write_bytes(b"source")
    target = tmp_path / "nested" / "Bar.java"
    code = b"public class Bar {}"

    def save(path: str, *, format: str) -> None:
        assert format == "Java"
        assert Path(path).name == target.name
        Path(path).write_bytes(code)

    model = live._models["bar"].pymodel
    model.save.side_effect = save
    result = live.model_export_java("bar", str(target))
    assert result["ok"], result
    assert result["data"] == {
        "model_id": "bar",
        "saved_path": str(target),
        "sha256": hashlib.sha256(code).hexdigest(),
        "class_name": "Bar",
        "format": "Java",
    }
    assert "local paths" in result["warnings"][0] and "history" in result["warnings"][0]
    assert not live.model_export_java("bar", str(target))["ok"]
    assert not live.model_export_java("bar", str(source))["ok"]
    assert source.read_bytes() == b"source"
    assert list(target.parent.iterdir()) == [target]
    assert target.read_bytes() == code
    model.save.assert_called_once()
    assert len(model.method_calls) == 1


@pytest.mark.parametrize(
    "name",
    [
        "Bar.mph",
        "Bar.JAVA",
        "A.B.java",
        "1V.java",
        "a-b.java",
        "Bar .java",
        "class.java",
        "null.java",
        "record.java",
        "_.java",
        "Model.java",
        "NUL.java",
        "Bar.java:stream.java",
    ],
)
def test_rejects_unsafe_class_names(live: LiveBackend, tmp_path: Path, name: str) -> None:
    result = live.model_export_java("bar", str(tmp_path / name))
    assert not result["ok"]
    live._models["bar"].pymodel.save.assert_not_called()


def test_workspace_and_model_checks_precede_writes(live: LiveBackend, tmp_path: Path) -> None:
    target = tmp_path / "new" / "Bar.java"
    assert not live.model_export_java("missing", str(target))["ok"]
    assert not target.parent.exists()
    outside = tmp_path / ".." / "outside" / "Bar.java"
    assert "workspace" in live.model_export_java("bar", str(outside))["errors"][0]
    live._models["bar"].pymodel.save.assert_not_called()


def test_dangling_link_cannot_redirect_export(live: LiveBackend, tmp_path: Path) -> None:
    target = tmp_path / "Bar.java"
    destination = tmp_path / "Other.java"
    try:
        target.symlink_to(destination)
    except OSError:
        pytest.skip("Creating symlinks requires additional privileges on some Windows hosts.")
    assert not live.model_export_java("bar", str(target))["ok"]
    assert target.is_symlink() and not destination.exists()
    live._models["bar"].pymodel.save.assert_not_called()


def test_no_overwrite_if_destination_appears_during_save(live: LiveBackend, tmp_path: Path) -> None:
    target = tmp_path / "Bar.java"

    def save(path: str, *, format: str) -> None:
        target.write_bytes(b"someone else's data")
        Path(path).write_bytes(b"public class Bar {}")

    live._models["bar"].pymodel.save.side_effect = save
    assert not live.model_export_java("bar", str(target))["ok"]
    assert target.read_bytes() == b"someone else's data"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("mode", ["missing", "empty", "partial"])
def test_failed_export_leaves_no_file(live: LiveBackend, tmp_path: Path, mode: str) -> None:
    def save(path: str, *, format: str) -> None:
        if mode == "empty":
            Path(path).touch()
        if mode == "partial":
            Path(path).write_bytes(b"partial")
            raise RuntimeError("interrupted")

    live._models["bar"].pymodel.save.side_effect = save
    assert not live.model_export_java("bar", str(tmp_path / "Bar.java"))["ok"]
    assert not list(tmp_path.iterdir())


def test_mock_explicitly_rejects_native_export(tmp_path: Path) -> None:
    backend = MockBackend()
    model_id = backend.model_create("Bar")["data"]["model_id"]
    result = backend.model_export_java(model_id, str(tmp_path / "Bar.java"))
    assert not result["ok"] and "live COMSOL" in result["errors"][0]
    assert not list(tmp_path.iterdir())
