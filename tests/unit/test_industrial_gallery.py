"""Check published field statistics without requiring COMSOL or MPh."""

import csv
import math
from pathlib import Path

import pytest


def test_industrial_evidence():
    evidence = Path(__file__).resolve().parents[2] / "docs/verification/industrial.csv"
    with evidence.open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 37 + 2 + 3 * 51
    for row in rows:
        assert int(row["samples"]) > 0
        assert -math.inf < float(row["minimum"]) <= float(row["maximum"]) < math.inf
    shown = [r for r in rows if r["pictured"] == "1"]
    assert [(r["region"], r["unit"], float(r["value"])) for r in shown] == [
        ("motor", "T", 200),
        ("stator", "mm", 0),
        ("disc_surface", "K", 3.4),
    ]
    assert [float(r["maximum"]) for r in shown] == pytest.approx([1.930, 2.694, 407.74], abs=0.005)
    motor = [r for r in rows if r["region"] == "motor"]
    assert [float(r["value"]) for r in motor] == list(range(0, 361, 10))
    assert float(motor[0]["maximum"]) == pytest.approx(float(motor[-1]["maximum"]), abs=1e-5)
    for region, peak in [("disc_surface", 407.74), ("pad", 460.08), ("radial_line", 405.41)]:
        transient = [r for r in rows if r["region"] == region]
        times = [float(r["value"]) for r in transient]
        assert len(set(times)) == 51 and times == sorted(times)
        assert times[0] == 0 and times[-1] == 12
        maxima = [float(r["maximum"]) for r in transient]
        assert maxima[0] == pytest.approx(300, abs=0.01)
        assert max(maxima) == pytest.approx(peak, abs=0.01)
        assert maxima[-1] < max(maxima)
