"""Recheck the published operating points and reject incorrect physical fields."""

import csv
from pathlib import Path
from runpy import run_path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]


def evidence(name: str) -> list[dict[str, str]]:
    with (ROOT / "docs" / "verification" / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_signed_pressure_and_frequency_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "examples"))
    case = run_path(str(ROOT / "examples" / "09_acoustic_duct.py"))
    rows = evidence("acoustic-duct.csv")
    assert [int(r["solution_index"]) for r in rows] == [1, 2, 3]
    for row, freq in zip(rows, case["FREQUENCIES"], strict=True):
        assert int(row["frequency_Hz"]) == freq
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["max_error_Pa"]) <= case["LIMIT"]
        field = np.array([[0, 0, 0, 1], [case["LENGTH"], 0, 0, float(row["end_pressure_Pa"])]])
        assert case["compare"](field, freq)["status"] == "PASS"
        assert case["compare"](field, freq + 100)["status"] == "FAIL"
    assert case["compare"](abs(field), 400)["status"] == "FAIL"


def test_sofc_polarization_and_temperature_control(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "examples"))
    case = run_path(str(ROOT / "examples" / "10_sofc_polarization.py"))
    rows = evidence("sofc.csv")
    control = evidence("sofc-default-reaction.csv")
    for row, default, voltage in zip(rows, control, case["VOLTAGES"], strict=True):
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["voltage_V"]) == pytest.approx(voltage)
        j = float(row["j_A_m2"])
        ref = case["current_ref"](voltage)
        assert j == pytest.approx(ref, rel=1e-6, abs=1e-6)
        assert float(row["power_W_m2"]) == pytest.approx(j * voltage)
        assert float(row["max_phi_error_V"]) <= case["PHI_LIMIT"]
        assert float(row["max_j_error_A_m2"]) <= max(1, 0.001 * ref)
        assert default["status"] == ("FAIL" if j else "PASS")
        if j:
            assert abs(float(default["j_A_m2"]) - ref) > float(default["j_limit_A_m2"])
    # At open circuit either an incorrect current or a potential offset must fail.
    zero = np.zeros((2, 4))
    bad = zero.copy()
    bad[1, 3] = 2
    for fields in [(bad, zero), (zero, bad)]:
        assert case["compare"](*fields, case["OCV"])["status"] == "FAIL"
