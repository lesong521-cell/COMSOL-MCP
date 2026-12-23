"""Unit tests for COMSOL 6.4 lithium plating / dendrite analytical checks and MockBackend."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.lithium_plating import (
    analyze_lithium_plating,
    build_lithium_plating,
    solve_binary_electrolyte_sand_analytical,
    solve_faraday_lithium_plating,
)
from comsol_mcp.models import LithiumPlatingSpec


def test_faraday_and_sand_analytical() -> None:
    far = solve_faraday_lithium_plating(40.0, 1200.0)
    assert math.isclose(far["delta_h_um"], 6.4663726, rel_tol=1e-5)
    assert far["deposited_mass_kg_m2"] > 0.0

    sand = solve_binary_electrolyte_sand_analytical(80.0, 40.0, separator_height_m=100e-6)
    assert math.isclose(sand["sand_time_s"], 268.7325, rel_tol=1e-3)
    assert math.isclose(sand["c_surf_semi_mol_m3"], 614.1932, rel_tol=1e-3)
    assert 0.0 < sand["t_plus"] < 1.0


def test_lithium_spec_validation() -> None:
    with pytest.raises(ValueError, match="protrusion_height_m"):
        LithiumPlatingSpec(separator_height_m=50e-6, protrusion_height_m=25e-6)
    with pytest.raises(ValueError, match="protrusion_width_m"):
        LithiumPlatingSpec(cell_width_m=50e-6, protrusion_width_m=45e-6)


@pytest.mark.parametrize(
    ("topology", "params", "t_end", "n_steps"),
    [
        ("li_dendrite_growth_2d", {"plating_mode": "dc", "include_deformed_geometry": True}, 1200.0, 6),
        (
            "li_dendrite_growth_2d",
            {"plating_mode": "pulse_reverse", "include_deformed_geometry": True},
            1200.0,
            6,
        ),
        (
            "li_dendrite_growth_2d",
            {"plating_mode": "dc", "include_deformed_geometry": False},
            1200.0,
            4,
        ),
        ("li_dendrite_tertiary_2d", {"include_deformed_geometry": True}, 600.0, 6),
        ("li_plating_1d_onset", {"separator_height_m": 100e-6, "avg_current_density_A_m2": 80.0}, 40.0, 8),
    ],
)
def test_mock_lithium_plating_build_analyze_and_replay(
    tmp_path: Path,
    topology: str,
    params: dict[str, object],
    t_end: float,
    n_steps: int,
) -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    built = build_lithium_plating(backend, topology=topology, spec=params)
    assert built["ok"] is True, built
    mid = built["data"]["model_id"]
    analyzed = analyze_lithium_plating(
        backend,
        model_id=mid,
        plating_time_s=t_end,
        num_time_steps=n_steps,
        output_dir=str(tmp_path),
        workspace_dir=tmp_path,
    )
    assert analyzed["ok"] is True, analyzed
    checks = analyzed["data"]["verification_checks"]
    assert checks["passed"] is True, checks
    if topology == "li_dendrite_growth_2d" and not params["include_deformed_geometry"]:
        assert checks["dy_tip_um"] == 0.0
        assert "_static_summary.csv" in analyzed["data"]["artifacts"]["csv_path"]
    if params.get("plating_mode") == "pulse_reverse":
        assert checks["protrusion_amp_change_um"] < 0.0
    script = backend.get_model_script(mid)
    compile(script, f"<li_{topology}>", "exec")
    backend.model_close(mid)
