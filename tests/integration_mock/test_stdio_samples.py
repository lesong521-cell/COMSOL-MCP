"""Run the sample clients against real stdio subprocesses without COMSOL."""

import csv
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("number", "name", "count"),
    [("09", "acoustic_duct", 1), ("10", "sofc_polarization", 8), ("11", "wave_optics", 1)],
)
def test_sample_mock(tmp_path: Path, number: str, name: str, count: int) -> None:
    folder = tmp_path / name
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "examples" / f"{number}_{name}.py"),
            "--output-dir",
            str(folder),
            "--comsol-version",
            "6.4",
        ],
        cwd=ROOT,
        check=True,
        timeout=120,
    )
    with (folder / "summary.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == count
    assert all(row["backend"] == "mock" and row["status"] == "MOCK_ONLY" for row in rows)
    assert not any("error" in key for key in rows[0])
    assert not list(folder.glob("*.mph"))
    script = (folder / f"{name}.py").read_text(encoding="utf-8")
    compile(script, name, "exec")
    if number == "10":
        assert script.count(".feature('er1').set('ElectrodeKinetics', 'ButlerVolmer')") == 2
        assert ".set('er1." not in script
        assert script.count("pymodel.solve(study_node)") == count
    elif number == "11":
        assert "'ElectromagneticWavesFrequencyDomain'" in script
        assert script.count(".propertyGroup().create('RefractiveIndex'") == 2
        assert "grp_dielectric.set('n', '1.5')" in script
        assert "grp_dielectric.set('ki', '0')" in script
        assert "selection().named('film')" in script
        assert "'E0i', jpype.JArray(jpype.JString" in script
        assert "R" not in rows[0] and "T" not in rows[0]
    else:
        assert "'PressureAcoustics'" in script
        assert "std.create('step1', 'Frequency')" in script
