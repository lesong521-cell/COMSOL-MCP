"""Offline regression checks for the actuator evidence and its two couplings."""

import csv
import json
from pathlib import Path
from runpy import run_path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs" / "verification"


@pytest.fixture
def actuator(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "examples"))
    return run_path(str(ROOT / "examples" / "15_thermal_actuator.py"))


def test_actuator_sweep(actuator):
    with (EVIDENCE / "actuator.csv").open(encoding="utf8", newline="") as stream:
        rows = [{k: float(v) for k, v in row.items()} for row in csv.DictReader(stream)]
    validate = actuator["validate"]
    with pytest.raises(ValueError, match="Incomplete"):
        actuator["validate"](rows[:1])
    validate(rows)
    for key, value in (
        ("temperature_K", 300),
        ("potential_V", 1),
        ("stress_MPa", float("nan")),
        ("displacement_um", 0.1),
    ):
        with pytest.raises(ValueError):
            validate([{**rows[0], key: value}, *rows[1:]])
    with pytest.raises(ValueError):
        validate([rows[0], rows[1], {**rows[2], "joule_W_m3": rows[1]["joule_W_m3"]}])


@pytest.mark.parametrize("index", [0, 1])
def test_actuator_bindings(actuator, index):
    tree = json.loads((EVIDENCE / "actuator-tree.json").read_text(encoding="utf8"))
    check = actuator["check_model"]
    check(tree)
    node = tree["multiphysics"][index]
    node["active"] = False
    with pytest.raises(ValueError):
        check(tree)
    node["active"] = True
    node["options"]["Heat_physics"] = "ht2"
    with pytest.raises(ValueError):
        check(tree)
