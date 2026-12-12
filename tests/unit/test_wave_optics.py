"""Check optical material routing and the public lossless slab benchmark."""

import csv
from pathlib import Path
from runpy import run_path

import numpy as np
import pytest

from comsol_mcp.codegen import ScriptRecorder
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import validate_boundary_tag, validate_physics_tag

ROOT = Path(__file__).resolve().parents[2]
EWFD = "ElectromagneticWavesFrequencyDomain"


def test_optics_tags_and_missing_extinction_coefficient() -> None:
    assert validate_physics_tag("ewfd")[0] == EWFD
    assert validate_boundary_tag(EWFD, "ScatteringBoundaryCondition")[0] == "Scattering"
    assert validate_boundary_tag(EWFD, "pmc")[0] == "PerfectMagneticConductor"
    props = {"RefractiveIndex.n": "1.5", "density": "2000[kg/m^3]"}
    tree = {"physics": [{"tag": "ewfd", "interface": EWFD}], "materials": [{"properties": props}]}
    assert "refractiveindex.ki" in str(run_preflight(tree)[1])
    props["RefractiveIndex.ki"] = "0"
    assert "typically requires" not in str(run_preflight(tree)[1])
    recorder = ScriptRecorder(model_name="mixed")
    recorder.record_material("film", "Film", props, "all")
    script = recorder.render()
    assert script.count(".propertyGroup().create('RefractiveIndex'") == 1
    assert "propertyGroup('def')\ngrp_film.set('density'" in script
    assert (
        "propertyGroup('RefractiveIndex')\ngrp_film.set('n', '1.5')\ngrp_film.set('ki', '0')"
        in script
    )


@pytest.fixture()
def case(monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.syspath_prepend(str(ROOT / "examples"))
    return run_path(str(ROOT / "examples" / "11_wave_optics.py"))


def test_slab_evidence(case: dict) -> None:
    assert case["reference"](600) == pytest.approx(0, abs=1e-12)
    assert case["reference"](400) == pytest.approx((5 / 13) ** 2)
    with (ROOT / "docs/verification/wave-optics.csv").open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 9
    for i, (row, wavelength) in enumerate(zip(rows, case["WAVELENGTHS"], strict=True), 1):
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert int(row["solution_index"]) == i and int(row["wavelength_nm"]) == wavelength
        r, t = float(row["R"]), float(row["T"])
        ref = case["reference"](wavelength)
        assert float(row["R_ref"]) == pytest.approx(ref)
        assert float(row["T_ref"]) == pytest.approx(1 - ref)
        error = max(abs(r - ref), abs(t - (1 - ref)))
        assert float(row["max_error"]) == pytest.approx(error)
        assert float(row["balance_error"]) == pytest.approx(abs(r + t - 1))
        assert max(error, abs(r + t - 1)) <= case["LIMIT"]


def test_complex_amplitudes_and_independent_balance(case: dict) -> None:
    r = case["reference"](400)
    real = np.array([[0, 0, 0, 1], [5e-7, 0, 0, 0]])
    imag = real.copy()
    imag[:, 3] = np.sqrt([r, 1 - r])
    compare = case["compare"]
    assert compare(real, imag, 400)["status"] == "PASS"
    assert compare(real, imag, 600)["status"] == "FAIL"
    imag[:, 3] = np.sqrt(np.array([r, 1 - r]) + 0.0015)
    check = compare(real, imag, 400)
    assert check["max_error"] < case["LIMIT"] and check["status"] == "FAIL"
    with pytest.raises(ValueError, match="coordinates"):
        compare(real, imag[::-1], 400)
    with pytest.raises(ValueError, match="plane"):
        compare(real[:1], imag[:1], 400)
