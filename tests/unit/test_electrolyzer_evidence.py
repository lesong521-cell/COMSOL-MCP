"""Offline consistency checks on published live exports. Never starts COMSOL."""

import csv
import gzip
import math
from pathlib import Path

import numpy as np
import pytest

DATA = Path(__file__).resolve().parents[2] / "docs/verification/electrolyzer"


def rows(name: str) -> list[dict[str, float]]:
    with (DATA / f"{name}.csv").open(encoding="utf-8") as stream:
        data = [{key: float(v) for key, v in row.items()} for row in csv.DictReader(stream)]
    assert data and all(math.isfinite(v) for row in data for v in row.values())
    return data


@pytest.mark.parametrize("name", ["pem1d", "alkaline2d", "scd_thermal"])
def test_polarization(name: str) -> None:
    sweep = rows(name)
    assert [r["cell_voltage_V"] for r in sweep] == pytest.approx([1.5, 1.6, 1.7, 1.8, 1.9, 2])
    previous = 0.0
    for r in sweep:
        j = r["current_density_A_m2"]
        assert j > previous
        previous = j
        assert r["h2_flux_mol_m2_s"] == pytest.approx(j / (2 * 96485.33212))
        if name == "alkaline2d":
            assert r["anode_A_m"] > 0 > r["cathode_A_m2"]
            assert abs(j + r["cathode_A_m2"]) / j < 0.02
            assert abs(r["anode_A_m"] / 0.02 - j) / j < 0.02
        else:
            expected = j * (0.002 if name == "scd_thermal" else 180e-6) / 10
            assert abs(r["electrolyte_dphi_V"] / expected - 1) < 0.05
            if name == "scd_thermal":
                assert r["T_max_K"] > 333.15


def test_pem_voltage_budget() -> None:
    sweep = rows("pem-losses-live")
    assert [r["E_cell"] for r in sweep] == pytest.approx([1.45 + 0.1*i for i in range(7)])
    for r in sweep:
        assert r["E_cell"] == pytest.approx(r["E_rev"] + r["dphi_ohm"] + r["eta_act"])
        assert r["dphi_ohm"] == pytest.approx(r["j_cm2"] * 1e4 * 180e-6 / 10, rel=0.05)


def test_rib3d_exports() -> None:
    summary, = rows("rib3d")
    a, c = summary["anode_A"], summary["cathode_A"]
    assert a > 0 > c
    assert abs(a + c) / a * 100 == pytest.approx(summary["imbalance_pct"])
    assert summary["imbalance_pct"] < 2
    with gzip.open(DATA / "rib3d_jnorm.csv.gz") as jf, gzip.open(DATA / "rib3d_temp.csv.gz") as tf:
        j, t = (np.loadtxt(f, delimiter=",", skiprows=1) for f in (jf, tf))
    assert j.shape == (summary["j_rows"], 4)
    assert t.shape == (summary["t_rows"], 4)
    assert np.isfinite(j).all() and np.isfinite(t).all()
    coords = np.unique(j[:, :3], axis=0)
    assert len(coords) == summary["coordinates"]
    np.testing.assert_array_equal(coords, np.unique(t[:, :3], axis=0))
    np.testing.assert_allclose(t[:, :3].max(axis=0), [0.006, 0.008, 0.0024])
    assert j[:, 3].max() == summary["J_max_A_m2"] > 0
    assert t[:, 3].min() == summary["T_min_K"]
    assert t[:, 3].max() == summary["T_max_K"] > 333.15
