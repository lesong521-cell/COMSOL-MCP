"""Offline checks on evidence readers and analytical acceptance criteria."""

import csv
import gzip
from pathlib import Path
from runpy import run_path
from statistics import mean

import numpy as np
import pytest

from comsol_mcp.backends.mock import MockBackend

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs" / "verification"
MATRIX = run_path(str(ROOT / "examples" / "05_live_verification_matrix.py"))
CHIP = run_path(str(ROOT / "examples" / "07_chip_tsv_thermal.py"))
JOULE = run_path(str(ROOT / "examples" / "08_joule_heating.py"))


def test_chip_includes_every_part_of_each_end_face() -> None:
    faces = [
        {"id": 4, "labels": ["z_max"], "measure": 3.58e-9},
        {"id": 9, "labels": ["z_max"], "measure": 0.02e-9},
        {"id": 3, "labels": ["z_min"], "measure": 3.6e-9},
    ]
    backend = MockBackend()
    mid = backend.model_create("split", dim=3)["data"]["model_id"]
    backend.geom_build(mid)
    state = backend._models[mid]
    state.boundary_catalog = faces
    assert not backend.boundary_inspect(mid, position="z_max")["ok"]
    assert not backend.boundary_inspect(mid, position="z_max", expected_count=1)["ok"]
    end = backend.boundary_inspect(mid, position="z_max", expected_measure=3.6e-9)["data"]
    assert end["matched_entities"] == [4, 9]
    assert backend.physics_add(mid, "ht", "HeatTransfer")["ok"]
    args = (mid, "ht", "top", "TemperatureBoundary", 2, {}, "entities")
    token = end["inspection_id"]
    assert not backend.boundary_add(*args, entities=[4], inspection_id=token)["ok"]
    assert backend.boundary_add(*args, entities=[9, 4], inspection_id=token)["ok"]
    state.boundary_catalog = faces[:1]
    failed = backend.boundary_inspect(mid, position="z_max", expected_measure=3.6e-9)
    assert not failed["ok"] and "coverage" in failed["errors"][0]


def test_chip_reference_detects_the_partial_heat_source(tmp_path: Path) -> None:
    path = tmp_path / "nodes.csv"
    for case, failures in [("partial", 7136), ("full", 0)]:
        path.write_bytes(gzip.decompress((EVIDENCE / f"chip-{case}.csv.gz").read_bytes()))
        z, temp = np.loadtxt(path, delimiter=",", skiprows=1, usecols=(2, 3), unpack=True)
        assert len(z) == 24_673
        assert np.count_nonzero(abs(temp - 300 - 1e6 * z / 130) > 0.001) == failures
        if failures:
            with pytest.raises(ValueError, match="0.001 K"):
                CHIP["_check_profile"](path, len(z))
        else:
            assert CHIP["_check_profile"](path, len(z)) < 5.1e-6


def test_published_thermal_expansion_field_reproduces_summary() -> None:
    with (EVIDENCE / "cases.csv").open(encoding="utf-8", newline="") as stream:
        row = next(r for r in csv.DictReader(stream) if r["case"] == "coupled_100K")
    case = next(c for c in MATRIX["CASES"] if c.name == row["case"])
    nodes = int(row["nodes"])
    field = MATRIX["read_field"](
        EVIDENCE / "thermal-expansion-100k.csv",
        row["field"],
        nodes,
        {"nodes": nodes, "stats": {"finite_nodes": nodes}},
    )
    tip = [v for x, v in field if abs(x - case.length_m) <= MATRIX["COORD_TOL"]]
    measured = mean(tip)
    reference, error, limit = MATRIX["compare"](case, field, measured)
    assert len(tip) == int(row["tip_nodes"]) == 196
    assert measured == pytest.approx(float(row["tip_measured"]), abs=1e-9)
    assert reference == pytest.approx(115.0)
    assert error == pytest.approx(float(row["absolute_error"]))
    assert limit == pytest.approx(0.03 * reference)
    assert error <= limit


@pytest.mark.parametrize(
    "field",
    [
        [],
        [(0.1, 350)],
        [(0, 300), (0.1, 350)],
        [(0, 300), (float("nan"), 10), (0.05, 325), (0.1, 350)],
        [(0, 300), (0.05, float("nan")), (0.1, 350)],
        [(0, 300), (0.05, 325), (0.1, 350), (0.2, 400)],
    ],
)
def test_matrix_rejects_incomplete_or_invalid_profiles(field: list) -> None:
    with pytest.raises(ValueError):
        MATRIX["compare"](MATRIX["CASES"][0], field, 350)


def test_matrix_checks_interior_residual_even_with_exact_tip() -> None:
    case = MATRIX["CASES"][0]
    field = [(0, 300), (0.05, 325.002), (0.1, 350)]
    _, error, limit = MATRIX["compare"](case, field, 350)
    assert error > limit == 0.001


def test_readers_reject_mislabeled_columns_and_truncated_data(tmp_path: Path) -> None:
    path = tmp_path / "temperature.csv"
    rows = "0,0,0,300\n0.05,0.01,0.01,325\n0.1,0.02,0.02,350\n"
    stats = {"nodes": 3, "stats": {"finite_nodes": 3}}
    for header, count in [("x,y,z,V", 3), ("x,y,z,T", 4)]:
        path.write_text(header + "\n" + rows, encoding="utf-8")
        with pytest.raises(ValueError):
            MATRIX["read_field"](path, "T", count, stats)
        with pytest.raises(ValueError):
            JOULE["read_field"](path, "T", count)
    stats["nodes"] = 4
    with pytest.raises(ValueError, match="node counts"):
        MATRIX["read_field"](path, "T", 3, stats)
    path.write_text("x,y,z,T\n" + rows.replace("0.01", "nan"), encoding="utf-8")
    with pytest.raises(ValueError, match="cross-section"):
        MATRIX["read_field"](path, "T", 3, stats | {"nodes": 3})
    with pytest.raises(ValueError):
        JOULE["read_field"](path, "T", 3)


def test_joule_checks_each_field_and_detects_disabled_heating() -> None:
    coords = [[0, 0, 0], [0.05, 0.01, 0.01], [0.1, 0.02, 0.02]]
    fields = {
        "V": np.column_stack((coords, [0, 1, 2])),
        "T": np.column_stack((coords, [300, 350, 300])),
        "ec.Qh": np.column_stack((coords, [400_000] * 3)),
    }
    assert JOULE["compare"](fields, 2)["status"] == "PASS"
    with pytest.raises(ValueError, match="ec.Qh"):
        JOULE["compare"](fields | {"ec.Qh": fields["ec.Qh"][::2]}, 2)
    fields["T"][1, 3] = 300
    assert JOULE["compare"](fields, 2)["status"] == "FAIL"


def test_fsi_requires_two_way_motion_and_the_expected_times(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "examples"))
    case = run_path(str(ROOT / "examples" / "12_fsi.py"))
    with (EVIDENCE / "fsi.csv").open(encoding="utf-8", newline="") as stream:
        rows = [{k: float(v) for k, v in row.items()} for row in csv.DictReader(stream)]
    case["validate"](rows)
    for key, wrong in (("time_s", 0.5), ("speed_m_s", float("nan")),
                       ("mesh_x_um", 0.0), ("solid_x_um", 50.0)):
        with pytest.raises(ValueError):
            case["validate"]([rows[0], {**rows[1], key: wrong}, rows[2]])
    node = {
        "coupling": "FluidStructureInteractionBC", "active": True, "selected_entities": 4,
        "options": {"CouplingType": "FullyCoupled", "Fluid_physics": "flow",
                    "Structure_physics": "wall"},
    }
    tree = {"dim": 2, "multiphysics": [node],
            "physics": [{"tag": "flow", "interface": "LaminarFlow"},
                        {"tag": "wall", "interface": "SolidMechanics"}]}
    assert case["check_model"](tree) == node
    node["options"]["CouplingType"] = "FluidLoading"
    with pytest.raises(ValueError, match="MEMS coupling"):
        case["check_model"](tree)
