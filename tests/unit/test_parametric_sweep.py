"""Exercise the sweep CLI, input staging and replay without a COMSOL installation."""

import csv
import sys
from pathlib import Path
from runpy import run_path

import pytest

from comsol_mcp.backends import MockBackend

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "06_parametric_sweep.py"
SWEEP = run_path(str(EXAMPLE))


def test_external_model_copy_is_persistent_unique_and_used_for_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "input.mph"
    source.write_bytes(b"mock input")
    output = tmp_path / "out"
    output.mkdir()
    existing = output / "input.mph"
    existing.write_bytes(b"unrelated model")
    opened = []
    model_open = MockBackend.model_open

    def record_open(self, path):
        assert self.config.workspace_dir == output.resolve()
        opened.append(Path(path))
        return model_open(self, path)

    monkeypatch.setattr(MockBackend, "model_open", record_open)
    value = 0.123456789123456
    for _ in range(2):
        assert SWEEP["run_sweep"]("mock", source, "L", [value], "m", "T", output) == 0
        script = (output / "reproduce_sweep.py").read_text(encoding="utf-8")
        compile(script, "reproduce_sweep.py", "exec")
        assert f"client.load({str(opened[-1])!r})" in script
        assert f"'{value} [m]'" in script and "MOCK_ONLY" in script
    assert len(set(opened)) == 2
    assert all(p.parent == output.resolve() and p.read_bytes() == b"mock input" for p in opened)
    assert source.read_bytes() == b"mock input"
    assert existing.read_bytes() == b"unrelated model"
    assert (output / "sweep_curve.png").stat().st_size > 1000
    with (output / "sweep_summary.csv").open(encoding="utf-8", newline="") as stream:
        (row,) = csv.DictReader(stream)
    assert row["backend"] == "mock" and row["status"] == "MOCK_ONLY"
    assert row["field"] == "T" and row["field_unit"] == "K"
    assert row["param_name"] == "L" and row["param_unit"] == "m"
    assert float(row["param_value"]) == value


@pytest.mark.parametrize(
    "field, unit, expected", [("T", [], "K"), ("u", [], None), ("u", ["--field-unit", "mm"], "mm")]
)
def test_cli_uses_independent_field_unit_and_actual_saved_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    unit: list[str],
    expected: str | None,
) -> None:
    fallback = tmp_path / "fallback.mph"
    model_save = MockBackend.model_save
    evaluate = MockBackend.field_evaluate
    units = []

    def save_elsewhere(self, model_id, path):
        return model_save(self, model_id, str(fallback))

    def record_evaluation(self, model_id, expr, **kwargs):
        units.append(kwargs["unit"])
        return evaluate(self, model_id, expr, **kwargs)

    monkeypatch.setattr(MockBackend, "model_save", save_elsewhere)
    monkeypatch.setattr(MockBackend, "field_evaluate", record_evaluation)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(EXAMPLE),
            "--param",
            "L",
            "--values",
            "0.08,0.1",
            "--unit",
            "m",
            "--field",
            field,
            *unit,
            "--output-dir",
            str(tmp_path),
        ],
    )
    assert SWEEP["main"]() == 0
    assert units == [expected, expected]
    script = (tmp_path / "reproduce_sweep.py").read_text(encoding="utf-8")
    assert f"client.load({str(fallback.resolve())!r})" in script
    with (tmp_path / "sweep_summary.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["field_unit"] for row in rows] == [expected or "native"] * 2


@pytest.mark.parametrize("raw", ["", "1,,2", "1,", "nan", "1,inf", "1e999"])
def test_reject_invalid_values_before_creating_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    output = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", [str(EXAMPLE), "--values", raw, "--output-dir", str(output)])
    with pytest.raises(SystemExit) as exc:
        SWEEP["main"]()
    assert exc.value.code == 2 and not output.exists()


def test_failed_boundary_stops_baseline_and_closes_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = MockBackend()

    def reject_boundary(*args, **kwargs):
        return {"ok": False, "errors": ["invalid temperature"]}

    monkeypatch.setattr(backend, "boundary_add", reject_boundary)
    with pytest.raises(RuntimeError, match="invalid temperature"):
        SWEEP["_build_and_save_baseline"](backend, tmp_path / "baseline.mph")
    assert backend.model_list()["data"]["count"] == 0
    assert not list(tmp_path.iterdir())


def test_only_regular_mph_inputs_can_be_staged(tmp_path: Path) -> None:
    outside = tmp_path / "other.py"
    outside.write_text("placeholder", encoding="utf-8")
    output = tmp_path / "out"
    output.mkdir()
    with pytest.raises(ValueError, match="regular .mph"):
        SWEEP["_stage_model"](outside, output)
    inside = output / "existing.mph"
    inside.write_bytes(b"example")
    assert SWEEP["_stage_model"](inside, output.resolve()) == inside.resolve()
    assert list(output.iterdir()) == [inside]


def test_output_link_cannot_overwrite_input_model(tmp_path: Path) -> None:
    source = tmp_path / "input.mph"
    source.write_bytes(b"keep model intact")
    output = tmp_path / "out"
    output.mkdir()
    (output / "sweep_summary.csv").hardlink_to(source)
    assert SWEEP["run_sweep"]("mock", source, "L", [0.1], "m", "T", output) == 1
    assert source.read_bytes() == b"keep model intact"
