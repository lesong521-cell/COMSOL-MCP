"""Unit tests for COMSOL native plot export engine and backend honest rejection."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from comsol_mcp.backends.batch import BatchBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.native_plot import _choose_native_colormap, export_native_comsol_png


def test_native_colormap_heuristics() -> None:
    assert _choose_native_colormap("T") == "HeatCameraLight"
    assert _choose_native_colormap("mf.normB") == "SpectrumLight"
    assert _choose_native_colormap("c1") == "RainbowLight"
    assert _choose_native_colormap("phil") == "SpectrumLight"


def test_mock_and_batch_reject_native_png(tmp_path: Path) -> None:
    mock = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    mid = mock.model_create("M", dim=2)["data"]["model_id"]
    mock.geom_add_primitive(mid, "Rectangle", "r1", {"size": [0.1, 0.1]})
    mock.geom_build(mid)
    mock.material_define(mid, "m1", "Al", {}, preset="aluminum")
    mock.physics_add(mid, "ht", "HeatTransfer")
    mock.mesh_build(mid, preset="normal")
    mock.study_solve(mid, study_type="Stationary")
    res_m = mock.result_export(mid, "T", str(tmp_path / "x.png"), fmt="native_png")
    assert res_m["ok"] is False and "live COMSOL" in res_m["errors"][0]

    batch = BatchBackend(ComsolMcpConfig(backend="batch", workspace_dir=tmp_path))
    mid_b = batch.model_create("B", dim=2)["data"]["model_id"]
    state_b = batch._models[mid_b]
    state_b.solved = True
    state_b.dirty_since_solve = False
    res_b = batch.result_export(mid_b, "T", str(tmp_path / "b.png"), fmt="native_png")
    assert res_b["ok"] is False and "live" in res_b["errors"][0].lower()


def _make_fake_comsol_model(out_path: Path) -> tuple[Any, dict[str, list[str]], MagicMock]:
    created: dict[str, list[str]] = {"ds": [], "pg": [], "exp": []}
    removed: dict[str, list[str]] = {"ds": [], "pg": [], "exp": []}
    lg_node = MagicMock()
    pg_node = MagicMock()
    pg_node.create.return_value = lg_node
    pg_node.feature.return_value.getString.return_value = "0..10"
    rev_ds = MagicMock()
    sub_ds = MagicMock()

    ds_mgr = MagicMock()
    def _create_ds(tag: str, kind: str) -> MagicMock:
        created["ds"].append(tag)
        assert not tag.startswith("_")
        return rev_ds
    ds_mgr.create.side_effect = _create_ds
    ds_mgr.duplicate.side_effect = lambda tag, src: created["ds"].append(tag)
    ds_mgr.remove.side_effect = lambda tag: removed["ds"].append(tag)
    ds_mgr.side_effect = lambda tag: sub_ds

    exp_node = MagicMock()
    exp_node.run.side_effect = lambda: out_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    exp_mgr = MagicMock()
    exp_mgr.create.side_effect = lambda tag, kind: (created["exp"].append(tag), exp_node)[1]
    exp_mgr.remove.side_effect = lambda tag: removed["exp"].append(tag)

    res = MagicMock()
    res.tags.return_value = []
    res.dataset.return_value = ds_mgr
    res.export.return_value = exp_mgr
    res.create.side_effect = lambda tag, kind: (created["pg"].append(tag), pg_node)[1]
    res.remove.side_effect = lambda tag: removed["pg"].append(tag)

    pymodel = MagicMock()
    pymodel.java.result.return_value = res
    fake_jpype = MagicMock()
    fake_jpype.JArray.return_value = lambda x: x
    return pymodel, {"created": created, "removed": removed}, lg_node


def test_export_native_comsol_png_revolve_and_cleanup(tmp_path: Path) -> None:
    out_png = tmp_path / "rev.png"
    pymodel, log, _ = _make_fake_comsol_model(out_png)
    fake_jpype = MagicMock()
    fake_jpype.JArray.return_value = lambda x: x
    info = export_native_comsol_png(
        pymodel,
        out_png,
        expr="T",
        unit="K",
        dataset_tag="dset1",
        dim=2,
        axisymmetric=True,
        revolve_2d=True,
        domain_selection=[2],
        jpype=fake_jpype,
    )
    assert info["format"] == "native_png"
    assert info["revolve_2d"] is True
    assert info["effective_dim"] == 3
    assert set(log["created"]["ds"]) == set(log["removed"]["ds"])
    assert set(log["created"]["pg"]) == set(log["removed"]["pg"])
    assert set(log["created"]["exp"]) == set(log["removed"]["exp"])


def test_export_native_comsol_png_1d_selects_all(tmp_path: Path) -> None:
    out_png = tmp_path / "line1d.png"
    pymodel, log, lg_node = _make_fake_comsol_model(out_png)
    fake_jpype = MagicMock()
    fake_jpype.JArray.return_value = lambda x: x
    info = export_native_comsol_png(
        pymodel,
        out_png,
        expr="c1",
        unit="mol/m^3",
        dataset_tag="dset1",
        dim=1,
        jpype=fake_jpype,
    )
    assert info["effective_dim"] == 1
    lg_node.selection.return_value.all.assert_called_once()
    assert set(log["created"]["pg"]) == set(log["removed"]["pg"])
    assert set(log["created"]["exp"]) == set(log["removed"]["exp"])
